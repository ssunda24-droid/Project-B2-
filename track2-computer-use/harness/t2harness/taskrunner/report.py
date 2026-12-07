"""Results files: runs.jsonl -> runs.csv, summary.csv (Wilson CI), summary.md (verdicts)."""

from __future__ import annotations

import csv
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from t2harness.sim_profiles import profile_severity, severity_rank
from t2harness.util import wilson_interval, write_text

RUN_COLUMNS = [
    "run_id",
    "batch",
    "task_id",
    "category",
    "tier",
    "agent",
    "profile",
    "sim_seed",
    "sim_state_hash",
    "run_idx",
    "status",
    "passed",
    "duration_s",
    "started_at",
    "checks_total",
    "checks_passed",
    "failed_checks",
    "invariants_ok",
    "invariant_violations",
    "actions",
    "llm_calls",
    "llm_steps",
    "scripted_steps",
    "model",
    "cost_usd",
    "error",
]
SUMMARY_COLUMNS = [
    "task_id",
    "category",
    "tier",
    "profile",
    "severity",
    "n",
    "passes",
    "pass_rate",
    "wilson_low",
    "wilson_high",
    "mean_duration_s",
    "mean_llm_steps",
    "mean_actions",
]


def read_runs(path: str | Path) -> list[dict[str, Any]]:
    out = []
    with Path(path).open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def flatten(rec: dict[str, Any]) -> dict[str, Any]:
    rep = rec.get("agent_report") or {}
    checks = rec.get("checks") or []
    return {
        "run_id": rec["run_id"],
        "batch": rec["batch"],
        "task_id": rec["task_id"],
        "category": rec["category"],
        "tier": rec["tier"],
        "agent": rec["agent"],
        "profile": rec["profile"],
        "sim_seed": rec["sim_seed"],
        "sim_state_hash": rec.get("sim_state_hash") or "",
        "run_idx": rec["run_idx"],
        "status": rec["status"],
        "passed": 1 if rec["status"] == "pass" else 0,
        "duration_s": round(float(rec["duration_s"]), 3),
        "started_at": rec["started_at"],
        "checks_total": len(checks),
        "checks_passed": sum(1 for c in checks if c.get("passed")),
        "failed_checks": "; ".join(c["name"] for c in checks if not c.get("passed")),
        "invariants_ok": 1 if rec.get("invariants_ok") else 0,
        "invariant_violations": " || ".join(rec.get("invariant_violations") or []),
        "actions": rep.get("actions", ""),
        "llm_calls": rep.get("llm_calls", ""),
        "llm_steps": rep.get("llm_steps", ""),
        "scripted_steps": rep.get("scripted_steps", ""),
        "model": rep.get("model", ""),
        "cost_usd": rep.get("cost_usd", ""),
        "error": rec.get("error") or "",
    }


def write_runs_csv(records: list[dict[str, Any]], path: str | Path) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=RUN_COLUMNS, lineterminator="\n")
        w.writeheader()
        for rec in records:
            w.writerow(flatten(rec))


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 3) if values else None


def summarize(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    meta: dict[str, tuple[str, str]] = {}
    for r in records:
        groups[(r["task_id"], r["profile"])].append(r)
        meta[r["task_id"]] = (r["category"], r["tier"])
    rows = []
    for (task_id, profile), recs in sorted(groups.items()):
        n = len(recs)
        passes = sum(1 for r in recs if r["status"] == "pass")
        low, high = wilson_interval(passes, n)
        llm_steps = [
            r["agent_report"]["llm_steps"]
            for r in recs
            if (r.get("agent_report") or {}).get("llm_steps") is not None
        ]
        actions = [
            r["agent_report"]["actions"]
            for r in recs
            if (r.get("agent_report") or {}).get("actions") is not None
        ]
        muts = None
        try:
            sev = profile_severity(profile)
        except ValueError:
            sev = "S?"
        rows.append(
            {
                "task_id": task_id,
                "category": meta[task_id][0],
                "tier": meta[task_id][1],
                "profile": profile,
                "severity": sev if muts is None else muts,
                "n": n,
                "passes": passes,
                "pass_rate": round(passes / n, 4),
                "wilson_low": round(low, 4),
                "wilson_high": round(high, 4),
                "mean_duration_s": _mean([float(r["duration_s"]) for r in recs]),
                "mean_llm_steps": _mean([float(x) for x in llm_steps]),
                "mean_actions": _mean([float(x) for x in actions]),
            }
        )
    return rows


def write_summary_csv(rows: list[dict[str, Any]], path: str | Path) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=SUMMARY_COLUMNS, lineterminator="\n")
        w.writeheader()
        for row in rows:
            w.writerow({k: ("" if row.get(k) is None else row.get(k)) for k in SUMMARY_COLUMNS})


def verdicts(
    rows: list[dict[str, Any]], threshold: float = 0.90, max_severity: str = "S2"
) -> dict[str, dict[str, Any]]:
    """Per task: 'automate' when pass_rate >= threshold on every run profile of severity <= max."""
    per_task: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        per_task[r["task_id"]].append(r)
    out: dict[str, dict[str, Any]] = {}
    for task_id, trs in per_task.items():
        considered = [r for r in trs if severity_rank(r["severity"]) <= severity_rank(max_severity)]
        if not considered:
            out[task_id] = {
                "verdict": "not yet",
                "reason": "no profile of severity <= " + max_severity + " was run",
                "profiles": [],
            }
            continue
        failing = [r["profile"] for r in considered if r["pass_rate"] < threshold]
        out[task_id] = {
            "verdict": "automate" if not failing else "not yet",
            "reason": "" if not failing else "below threshold on " + ", ".join(failing),
            "profiles": [r["profile"] for r in considered],
        }
    return out


def _sort_profiles(profiles: set[str]) -> list[str]:
    def k(p: str):
        try:
            sev = profile_severity(p)
        except ValueError:
            sev = "S9"
        return (severity_rank(sev), p)

    return sorted(profiles, key=k)


def render_summary_md(
    records: list[dict[str, Any]],
    rows: list[dict[str, Any]],
    *,
    batch: str,
    threshold: float = 0.90,
    max_severity: str = "S2",
) -> str:
    agents = sorted({r["agent"] for r in records})
    profiles = _sort_profiles({r["profile"] for r in rows})
    categories = sorted({r["category"] for r in rows})
    lines = [
        f"# Task results — batch `{batch}`",
        "",
        f"- Agent(s): {', '.join(f'`{a}`' for a in agents) or 'n/a'}",
        f"- Runs: {len(records)} · tasks: {len({r['task_id'] for r in records})} · profiles: {', '.join(profiles)}",
        f"- Verdict rule: **automate** when pass_rate ≥ {threshold:.2f} on every run profile of severity ≤ {max_severity}; otherwise **not yet**",
        "",
        "## Category × profile (pass rate, n)",
        "",
        "| category | " + " | ".join(profiles) + " |",
        "|---|" + "---|" * len(profiles),
    ]
    cell: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0])
    for r in records:
        c = cell[(r["category"], r["profile"])]
        c[0] += 1 if r["status"] == "pass" else 0
        c[1] += 1
    for cat in categories:
        cells = []
        for p in profiles:
            passes, n = cell[(cat, p)]
            cells.append(f"{passes / n:.2f} ({n})" if n else "—")
        lines.append(f"| {cat} | " + " | ".join(cells) + " |")
    allc = []
    for p in profiles:
        passes = sum(cell[(c, p)][0] for c in categories)
        n = sum(cell[(c, p)][1] for c in categories)
        allc.append(f"{passes / n:.2f} ({n})" if n else "—")
    lines.append("| **all** | " + " | ".join(allc) + " |")

    vd = verdicts(rows, threshold, max_severity)
    lines += [
        "",
        "## Per task",
        "",
        "| task | category | tier | " + " | ".join(profiles) + " | verdict |",
        "|---|---|---|" + "---|" * len(profiles) + "---|",
    ]
    by_task: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    meta: dict[str, tuple[str, str]] = {}
    for r in rows:
        by_task[r["task_id"]][r["profile"]] = r
        meta[r["task_id"]] = (r["category"], r["tier"])
    for task_id in sorted(by_task):
        cells = []
        for p in profiles:
            r = by_task[task_id].get(p)
            if r is None:
                cells.append("—")
            else:
                cells.append(
                    f"{r['pass_rate']:.2f} [{r['wilson_low']:.2f}, {r['wilson_high']:.2f}] n={r['n']}"
                )
        v = vd[task_id]
        verdict = f"**{v['verdict']}**" + (f" ({v['reason']})" if v["reason"] else "")
        lines.append(
            f"| {task_id} | {meta[task_id][0]} | {meta[task_id][1]} | "
            + " | ".join(cells)
            + f" | {verdict} |"
        )

    statuses = defaultdict(int)
    for r in records:
        statuses[r["status"]] += 1
    lines += ["", "## Status counts", ""]
    lines += [f"- {k}: {v}" for k, v in sorted(statuses.items())]
    hybrid = [r for r in records if (r.get("agent_report") or {}).get("llm_steps") is not None]
    if hybrid:
        total_llm = sum(r["agent_report"]["llm_steps"] for r in hybrid)
        total_scripted = sum(r["agent_report"].get("scripted_steps", 0) for r in hybrid)
        lines += [
            "",
            f"Agent report: {len(hybrid)} runs reported step counters; llm_steps={total_llm}, scripted_steps={total_scripted}.",
        ]
    return "\n".join(lines) + "\n"


def write_all_reports(
    batch_dir: str | Path, *, threshold: float = 0.90, max_severity: str = "S2"
) -> dict[str, Path]:
    bd = Path(batch_dir)
    runs_path = bd / "runs.jsonl"
    if not runs_path.exists():
        raise FileNotFoundError(f"{runs_path} not found")
    records = read_runs(runs_path)
    rows = summarize(records)
    write_runs_csv(records, bd / "runs.csv")
    write_summary_csv(rows, bd / "summary.csv")
    write_text(
        bd / "summary.md",
        render_summary_md(
            records, rows, batch=bd.name, threshold=threshold, max_severity=max_severity
        ),
    )
    return {
        "runs_csv": bd / "runs.csv",
        "summary_csv": bd / "summary.csv",
        "summary_md": bd / "summary.md",
    }
