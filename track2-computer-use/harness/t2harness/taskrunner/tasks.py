"""Task files (YAML) and inputs (JSON): loading, validation, instruction rendering."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from t2harness import TASKS_DIR, schemas
from t2harness.util import read_json

PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)\s*\}\}")
DEFAULT_TASKS_DIR = TASKS_DIR / "public"
DEFAULT_INPUTS = TASKS_DIR / "inputs" / "public_inputs.json"


class InputError(KeyError):
    """A dotted path could not be resolved in the task inputs."""


@dataclass
class Check:
    name: str
    sql: str
    expect: Any


@dataclass
class Task:
    id: str
    title: str
    category: str
    tier: str
    role: str
    snapshot: str
    setup_sql: list[str]
    inputs_ref: str | None
    instruction: str
    checks: list[Check]
    python: str | None
    touches: list[str]
    timeout_s: int
    tags: list[str] = field(default_factory=list)
    notes: str | None = None
    path: Path | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def dir(self) -> Path:
        return self.path.parent if self.path else DEFAULT_TASKS_DIR

    def grader_path(self) -> Path | None:
        """Resolve ``oracle.python`` relative to the task's directory, then its parent."""
        if not self.python:
            return None
        rel = Path(self.python)
        if rel.is_absolute():
            return rel
        for base in (self.dir, self.dir.parent, TASKS_DIR):
            cand = base / rel
            if cand.exists():
                return cand
        return self.dir.parent / rel


def task_from_dict(doc: dict[str, Any], *, path: Path | None = None, validate: bool = True) -> Task:
    if validate:
        schemas.validate("task", doc, label=str(path or doc.get("id")))
    oracle = doc["oracle"]
    return Task(
        id=doc["id"],
        title=doc["title"],
        category=doc["category"],
        tier=doc["tier"],
        role=doc["role"],
        snapshot=doc.get("snapshot") or "base",
        setup_sql=list(doc.get("setup_sql") or []),
        inputs_ref=doc.get("inputs_ref"),
        instruction=doc["instruction"],
        checks=[Check(c["name"], c["sql"], c["expect"]) for c in oracle["checks"]],
        python=oracle.get("python"),
        touches=list(doc.get("touches") or []),
        timeout_s=int(doc["timeout_s"]),
        tags=list(doc.get("tags") or []),
        notes=doc.get("notes"),
        path=path,
        raw=doc,
    )


def load_task(path: str | Path, *, validate: bool = True) -> Task:
    p = Path(path)
    with p.open("r", encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    if not isinstance(doc, dict):
        raise ValueError(f"{p}: task file must be a mapping")
    return task_from_dict(doc, path=p, validate=validate)


def load_tasks(directory: str | Path = DEFAULT_TASKS_DIR, *, validate: bool = True) -> list[Task]:
    d = Path(directory)
    if d.is_file():
        return [load_task(d, validate=validate)]
    return [load_task(p, validate=validate) for p in sorted(d.glob("T-*.yaml"))]


def find_task(task_id: str, directory: str | Path = DEFAULT_TASKS_DIR) -> Task:
    for t in load_tasks(directory):
        if t.id == task_id:
            return t
    raise FileNotFoundError(f"task {task_id} not found under {directory}")


def load_inputs(path: str | Path = DEFAULT_INPUTS) -> dict[str, Any]:
    p = Path(path)
    if not p.exists():
        return {}
    doc = read_json(p)
    return doc.get("tasks", doc) if isinstance(doc, dict) else {}


def inputs_for(task: Task, all_inputs: dict[str, Any]) -> dict[str, Any]:
    if not task.inputs_ref:
        return {}
    if task.inputs_ref not in all_inputs:
        raise InputError(f"{task.id}: inputs_ref '{task.inputs_ref}' not found in inputs file")
    return all_inputs[task.inputs_ref]


def lookup(inputs: dict[str, Any], dotted: str) -> Any:
    cur: Any = inputs
    for part in dotted.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            raise InputError(f"input path '{dotted}' not found")
    return cur


def format_value(v: Any) -> str:
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, float):
        return f"{v:.2f}"
    if v is None:
        return ""
    return str(v)


def render_instruction(template: str, inputs: dict[str, Any]) -> str:
    def repl(m: re.Match[str]) -> str:
        return format_value(lookup(inputs, m.group(1)))

    return PLACEHOLDER.sub(repl, template).strip() + "\n"


def placeholders(template: str) -> list[str]:
    return sorted({m.group(1) for m in PLACEHOLDER.finditer(template)})
