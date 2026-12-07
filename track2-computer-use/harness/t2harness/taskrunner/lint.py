"""``t2 tasks lint``: schema + inputs + every SQL executes on the base DB + oracle sanity.

The lint applies each task's ``setup_sql`` to a temporary copy of the base snapshot, runs
every check (bound from the task's inputs) on that copy, and additionally requires that the
untouched baseline does **not** already pass the oracle (otherwise the no-op agent would score
on it).
"""

from __future__ import annotations

import sqlite3
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from t2harness import schemas
from t2harness.dbdiff import list_tables
from t2harness.taskrunner.grader import bind_sql, run_check, run_python_grader
from t2harness.taskrunner.tasks import (
    DEFAULT_INPUTS,
    DEFAULT_TASKS_DIR,
    InputError,
    Task,
    load_inputs,
    placeholders,
    render_instruction,
    task_from_dict,
)
from t2harness.util import copy_sqlite

# 30-task-spec.md section 6
EXPECTED_DISTRIBUTION: dict[str, dict[str, int]] = {
    "create": {"short": 3, "medium": 3, "long": 2},
    "update": {"short": 4, "medium": 2, "long": 0},
    "multi-entity": {"short": 0, "medium": 3, "long": 4},
    "search-and-act": {"short": 2, "medium": 3, "long": 1},
    "undo": {"short": 1, "medium": 1, "long": 1},
}


@dataclass
class LintIssue:
    task_id: str
    level: str  # error | warning
    message: str

    def __str__(self) -> str:
        return f"[{self.level}] {self.task_id}: {self.message}"


def _load_raw(path: Path) -> tuple[Task | None, list[LintIssue]]:
    issues: list[LintIssue] = []
    tid = path.stem
    try:
        with path.open("r", encoding="utf-8") as fh:
            doc = yaml.safe_load(fh)
    except yaml.YAMLError as exc:
        return None, [LintIssue(tid, "error", f"YAML parse error: {exc}")]
    if not isinstance(doc, dict):
        return None, [LintIssue(tid, "error", "task file is not a mapping")]
    errs = schemas.errors("task", doc)
    if errs:
        return None, [LintIssue(tid, "error", f"schema: {e}") for e in errs]
    task = task_from_dict(doc, path=path, validate=False)
    if task.id != tid:
        issues.append(LintIssue(tid, "error", f"id '{task.id}' does not match file name"))
    return task, issues


def lint_task(
    task: Task, base_db: Path, all_inputs: dict[str, Any], *, workdir: Path
) -> list[LintIssue]:
    issues: list[LintIssue] = []
    tid = task.id
    # inputs and instruction
    inputs: dict[str, Any] = {}
    if task.inputs_ref:
        if task.inputs_ref not in all_inputs:
            issues.append(
                LintIssue(tid, "error", f"inputs_ref '{task.inputs_ref}' missing from inputs file")
            )
        else:
            inputs = all_inputs[task.inputs_ref]
    try:
        rendered = render_instruction(task.instruction, inputs)
        if "{{" in rendered:
            issues.append(
                LintIssue(tid, "error", "instruction still contains '{{' after rendering")
            )
    except InputError as exc:
        issues.append(LintIssue(tid, "error", f"instruction placeholder: {exc}"))
    if placeholders(task.instruction) and not task.inputs_ref:
        issues.append(LintIssue(tid, "error", "instruction has placeholders but no inputs_ref"))
    # baseline copy with setup_sql applied
    baseline = copy_sqlite(base_db, workdir / f"{tid}-baseline.sqlite")
    conn = sqlite3.connect(str(baseline))
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            for stmt in task.setup_sql:
                conn.execute(stmt)
            conn.commit()
        except sqlite3.Error as exc:
            issues.append(LintIssue(tid, "error", f"setup_sql failed: {exc}"))
            conn.rollback()
    finally:
        conn.close()
    ro = sqlite3.connect(f"file:{baseline.as_posix()}?mode=ro", uri=True)
    ro.row_factory = sqlite3.Row
    try:
        tables = set(list_tables(ro))
        for t in task.touches:
            if t not in tables:
                issues.append(LintIssue(tid, "error", f"touches references unknown table '{t}'"))
        names = Counter(c.name for c in task.checks)
        for name, n in names.items():
            if n > 1:
                issues.append(LintIssue(tid, "warning", f"duplicate check name '{name}'"))
        baseline_results = []
        for c in task.checks:
            try:
                bound, params = bind_sql(c.sql, inputs)
            except InputError as exc:
                issues.append(LintIssue(tid, "error", f"check '{c.name}': {exc}"))
                continue
            try:
                cur = ro.execute(bound, params)
                row = cur.fetchone()
                if row is not None and len(row) != 1:
                    issues.append(
                        LintIssue(
                            tid,
                            "warning",
                            f"check '{c.name}' returns {len(row)} columns; only the first is compared",
                        )
                    )
            except sqlite3.Error as exc:
                issues.append(LintIssue(tid, "error", f"check '{c.name}' SQL error: {exc}"))
                continue
            baseline_results.append(run_check(c.name, c.sql, c.expect, ro, ro, inputs))
        gp = task.grader_path()
        if gp is not None:
            if not gp.exists():
                issues.append(LintIssue(tid, "error", f"python grader not found: {gp}"))
            else:
                res = run_python_grader(gp, ro, ro, inputs)
                for r in res:
                    if r.detail.startswith(("load error", "grader raised")):
                        issues.append(LintIssue(tid, "error", f"python grader: {r.detail}"))
                baseline_results.extend(res)
        if baseline_results and all(r.passed for r in baseline_results):
            issues.append(
                LintIssue(
                    tid,
                    "error",
                    "oracle passes on the untouched baseline (a no-op agent would pass)",
                )
            )
    finally:
        ro.close()
    return issues


def lint_tasks(
    tasks_dir: str | Path = DEFAULT_TASKS_DIR,
    *,
    base_db: str | Path,
    inputs_path: str | Path = DEFAULT_INPUTS,
    check_distribution: bool = True,
) -> tuple[list[LintIssue], dict[str, Any]]:
    d = Path(tasks_dir)
    files = [d] if d.is_file() else sorted(d.glob("T-*.yaml"))
    all_inputs = load_inputs(inputs_path)
    issues: list[LintIssue] = []
    tasks: list[Task] = []
    with tempfile.TemporaryDirectory(prefix="t2lint-") as tmp:
        for f in files:
            task, load_issues = _load_raw(f)
            issues.extend(load_issues)
            if task is None:
                continue
            tasks.append(task)
            issues.extend(lint_task(task, Path(base_db), all_inputs, workdir=Path(tmp)))
    ids = Counter(t.id for t in tasks)
    for tid, n in ids.items():
        if n > 1:
            issues.append(LintIssue(tid, "error", "duplicate task id"))
    dist: dict[str, dict[str, int]] = {
        c: {"short": 0, "medium": 0, "long": 0} for c in EXPECTED_DISTRIBUTION
    }
    for t in tasks:
        dist.setdefault(t.category, {"short": 0, "medium": 0, "long": 0})[t.tier] += 1
    if check_distribution and len(tasks) == 30 and not d.is_file():
        for cat, tiers in EXPECTED_DISTRIBUTION.items():
            if dist.get(cat) != tiers:
                issues.append(
                    LintIssue(
                        "-",
                        "warning",
                        f"distribution for {cat} is {dist.get(cat)}, spec says {tiers}",
                    )
                )
    summary = {
        "tasks": len(tasks),
        "files": len(files),
        "distribution": dist,
        "errors": sum(1 for i in issues if i.level == "error"),
        "warnings": sum(1 for i in issues if i.level == "warning"),
    }
    return issues, summary
