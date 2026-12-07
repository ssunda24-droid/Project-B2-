"""The per-(task, run) loop of 30-task-spec.md section 3.

restore -> setup_sql -> baseline copy -> sim apply/clear -> task.json -> spawn agent ->
after copy -> grade -> agent_report.json -> runs.jsonl record (validated against
results.schema.json). Reports are regenerated after every batch (see report.py).
"""

from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from t2harness import schemas
from t2harness.control_client import ControlClient, ControlError
from t2harness.sim_profiles import resolve_profile
from t2harness.taskrunner.grader import grade_task
from t2harness.taskrunner.report import write_all_reports
from t2harness.taskrunner.tasks import (
    DEFAULT_INPUTS,
    DEFAULT_TASKS_DIR,
    Task,
    inputs_for,
    load_inputs,
    load_tasks,
    render_instruction,
)
from t2harness.util import copy_sqlite, read_json, write_json

# SPEC-practice-app.md section 2: the seeded account handed to the agent for each role.
ROLE_CREDENTIALS: dict[str, tuple[str, str]] = {
    "admin": ("admin", "admin123"),
    "sales": ("sales1", "sales123"),
    "sales_mgr": ("mgr1", "mgr123"),
    "warehouse": ("wh1", "wh123"),
    "service": ("svc1", "svc123"),
    "viewer": ("viewer", "view123"),
}

AGENT_REPORT_INT_FIELDS = ("actions", "llm_calls", "llm_steps", "scripted_steps")


@dataclass
class RunConfig:
    agent: str
    out_dir: Path
    tasks_dir: Path = DEFAULT_TASKS_DIR
    task_ids: list[str] | None = None
    inputs_path: Path = DEFAULT_INPUTS
    repeat: int = 1
    profiles: list[str] = field(default_factory=lambda: ["none"])
    sim_seed: int = 1
    sim_seed_per_run: bool = False
    app_url: str = "http://127.0.0.1:5050"
    control_url: str = "http://127.0.0.1:5051"
    live_db: Path | None = None
    agent_cwd: Path | None = None
    verdict_threshold: float = 0.90
    max_severity: str = "S2"
    timeout_override: int | None = None
    credentials: dict[str, tuple[str, str]] = field(default_factory=lambda: dict(ROLE_CREDENTIALS))
    log: Any = None  # callable(str) or None

    @property
    def batch(self) -> str:
        return self.out_dir.name


def _now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def slugify(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", s).strip("-").lower()[:40] or "agent"


def default_batch_name(agent: str) -> str:
    parts = agent.split()
    stem = Path(parts[-1]).stem if parts else agent
    return f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-{slugify(stem)}"


def read_agent_report(run_dir: Path) -> dict[str, Any] | None:
    p = run_dir / "agent_report.json"
    if not p.exists():
        return None
    try:
        doc = read_json(p)
    except (ValueError, OSError):
        return {"notes": "agent_report.json is not valid JSON"}
    if not isinstance(doc, dict):
        return {"notes": "agent_report.json is not an object"}
    out: dict[str, Any] = {}
    for k in AGENT_REPORT_INT_FIELDS:
        if k in doc:
            try:
                out[k] = int(doc[k])
            except (TypeError, ValueError):
                pass
    if doc.get("model") is not None:
        out["model"] = str(doc["model"])
    if "cost_usd" in doc:
        try:
            out["cost_usd"] = float(doc["cost_usd"])
        except (TypeError, ValueError):
            pass
    if doc.get("notes") is not None:
        out["notes"] = str(doc["notes"])[:2000]
    return out


def build_task_json(
    task: Task,
    inputs: dict[str, Any],
    cfg: RunConfig,
    *,
    run_idx: int,
    profile: str,
    sim_seed: int,
) -> dict[str, Any]:
    user, pw = cfg.credentials.get(task.role, ROLE_CREDENTIALS[task.role])
    return {
        "task_id": task.id,
        "title": task.title,
        "category": task.category,
        "tier": task.tier,
        "role": task.role,
        "instruction": render_instruction(task.instruction, inputs),
        "inputs": inputs,
        "app_url": cfg.app_url,
        "credentials": {"username": user, "password": pw},
        "timeout_s": cfg.timeout_override or task.timeout_s,
        "run_idx": run_idx,
        "profile": profile,
        "sim_seed": sim_seed,
    }


def run_one(
    cfg: RunConfig,
    client: ControlClient,
    task: Task,
    inputs: dict[str, Any],
    *,
    profile: str,
    run_idx: int,
    sim_seed: int,
) -> dict[str, Any]:
    from t2harness.taskrunner.agent_proc import run_agent

    run_dir = cfg.out_dir / "runs" / task.id / profile / f"{run_idx:02d}"
    run_dir.mkdir(parents=True, exist_ok=True)
    started_at = _now_iso()
    t0 = time.time()
    timeout_s = cfg.timeout_override or task.timeout_s
    record: dict[str, Any] = {
        "run_id": f"{task.id}-{profile}-{run_idx:02d}-{uuid.uuid4().hex[:8]}",
        "batch": cfg.batch,
        "task_id": task.id,
        "category": task.category,
        "tier": task.tier,
        "agent": cfg.agent,
        "profile": profile,
        "sim_seed": sim_seed,
        "sim_state_hash": None,
        "run_idx": run_idx,
        "status": "error",
        "duration_s": 0.0,
        "started_at": started_at,
        "checks": [],
        "invariants_ok": False,
        "invariant_violations": [],
        "agent_report": None,
        "artifacts": {"run_dir": str(run_dir)},
        "error": None,
    }
    try:
        # 1. restore + setup_sql + baseline
        client.restore(task.snapshot)
        if task.setup_sql:
            client.sql(task.setup_sql)
        live_db = Path(cfg.live_db) if cfg.live_db else Path(client.db_path())
        baseline = copy_sqlite(live_db, run_dir / "baseline.sqlite")
        record["artifacts"]["baseline_db"] = str(baseline)
        # 2. simulator
        if profile == "none":
            client.sim_clear()
        else:
            doc = resolve_profile(profile, seed=sim_seed)
            resp = client.sim_apply(doc)
            record["sim_state_hash"] = resp.get("state_hash")
        # 3. task.json
        task_doc = build_task_json(
            task, inputs, cfg, run_idx=run_idx, profile=profile, sim_seed=sim_seed
        )
        task_file = run_dir / "task.json"
        write_json(task_file, task_doc)
        record["artifacts"]["task_json"] = str(task_file)
        # 4. agent
        env = {
            "T2_TASK_FILE": str(task_file),
            "T2_APP_URL": cfg.app_url,
            "T2_USERNAME": task_doc["credentials"]["username"],
            "T2_PASSWORD": task_doc["credentials"]["password"],
            "T2_RUN_DIR": str(run_dir),
            "T2_TIMEOUT_S": str(timeout_s),
        }
        stdout_path = run_dir / "agent.stdout.log"
        stderr_path = run_dir / "agent.stderr.log"
        ar = run_agent(
            cfg.agent,
            env=env,
            cwd=cfg.agent_cwd,
            timeout_s=timeout_s,
            stdout_path=stdout_path,
            stderr_path=stderr_path,
        )
        record["artifacts"]["stdout"] = str(stdout_path)
        record["artifacts"]["stderr"] = str(stderr_path)
        if ar.spawn_error:
            raise RuntimeError(ar.spawn_error)
        # 5. after + grade
        after = copy_sqlite(live_db, run_dir / "after.sqlite")
        record["artifacts"]["after_db"] = str(after)
        outcome = grade_task(task, after, baseline, inputs)
        record["checks"] = [c.to_dict() for c in outcome.checks]
        record["invariants_ok"] = outcome.invariants_ok
        record["invariant_violations"] = outcome.invariant_violations
        write_json(run_dir / "grade.json", outcome.to_dict())
        # 6. agent report
        record["agent_report"] = read_agent_report(run_dir)
        if ar.timed_out:
            record["status"] = "timeout"
        else:
            record["status"] = "pass" if outcome.passed else "fail"
    except (ControlError, RuntimeError, OSError, ValueError) as exc:
        record["status"] = "error"
        record["error"] = f"{type(exc).__name__}: {exc}"
    record["duration_s"] = round(time.time() - t0, 3)
    schemas.validate("results", record, label=record["run_id"])
    return record


def append_record(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def select_tasks(cfg: RunConfig) -> list[Task]:
    tasks = load_tasks(cfg.tasks_dir)
    if cfg.task_ids:
        wanted = set(cfg.task_ids)
        tasks = [t for t in tasks if t.id in wanted]
        missing = wanted - {t.id for t in tasks}
        if missing:
            raise FileNotFoundError(f"tasks not found under {cfg.tasks_dir}: {sorted(missing)}")
    return tasks


def run_batch(cfg: RunConfig) -> list[dict[str, Any]]:
    log = cfg.log or (lambda s: None)
    cfg.out_dir.mkdir(parents=True, exist_ok=True)
    client = ControlClient(cfg.control_url)
    health = client.health()  # raises ControlError when the control plane is down
    log(f"control plane ok: {health}")
    tasks = select_tasks(cfg)
    all_inputs = load_inputs(cfg.inputs_path)
    runs_path = cfg.out_dir / "runs.jsonl"
    records: list[dict[str, Any]] = []
    write_json(
        cfg.out_dir / "batch.json",
        {
            "batch": cfg.batch,
            "agent": cfg.agent,
            "tasks": [t.id for t in tasks],
            "profiles": cfg.profiles,
            "repeat": cfg.repeat,
            "sim_seed": cfg.sim_seed,
            "sim_seed_per_run": cfg.sim_seed_per_run,
            "app_url": cfg.app_url,
            "control_url": cfg.control_url,
            "started_at": _now_iso(),
        },
    )
    for task in tasks:
        inputs = inputs_for(task, all_inputs)
        for profile in cfg.profiles:
            for run_idx in range(cfg.repeat):
                seed = cfg.sim_seed + run_idx if cfg.sim_seed_per_run else cfg.sim_seed
                rec = run_one(
                    cfg, client, task, inputs, profile=profile, run_idx=run_idx, sim_seed=seed
                )
                records.append(rec)
                append_record(runs_path, rec)
                suffix = f" - {rec['error']}" if rec.get("error") else ""
                log(
                    f"{task.id} {profile} #{run_idx}: {rec['status']} ({rec['duration_s']}s){suffix}"
                )
    try:
        client.sim_clear()
    except ControlError:
        pass
    write_all_reports(cfg.out_dir, threshold=cfg.verdict_threshold, max_severity=cfg.max_severity)
    return records
