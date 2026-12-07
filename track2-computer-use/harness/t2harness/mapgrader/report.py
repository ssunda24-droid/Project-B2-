"""Top-level ``grade`` entry point: resolve, match at both granularities, score, render."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from t2harness import __version__
from t2harness.dbdiff import diff_databases, diffs_to_dict
from t2harness.mapgrader.load import (
    AnswerKey,
    Submission,
    key_from_dict,
    load_key,
    load_submission,
    submission_from_dict,
)
from t2harness.mapgrader.match import GranularityResult, match_granularity
from t2harness.mapgrader.metrics import map_score, mean_defined
from t2harness.mapgrader.resolve import NodeResolver, build_resolver, resolve_all
from t2harness.util import write_json, write_text


@dataclass
class GradeResult:
    report: dict[str, Any]
    page: GranularityResult
    state: GranularityResult

    @property
    def map_score(self) -> float:
        return self.report["map_score"]


def _fmt(v: float | None) -> str:
    return "n/a" if v is None else f"{v:.3f}"


def grade(
    key: AnswerKey | dict[str, Any] | str | Path,
    submission: Submission | dict[str, Any] | str | Path,
    *,
    granularity: str = "page",
    role: str | None = None,
    resolver: NodeResolver | None = None,
    resolver_mode: str = "auto",
    snapshot: str | Path | None = None,
    before_db: str | Path | None = None,
    after_db: str | Path | None = None,
    floor: float = 0.90,
) -> GradeResult:
    if isinstance(key, (str, Path)):
        key = load_key(key)
    elif isinstance(key, dict):
        key = key_from_dict(key)
    if isinstance(submission, (str, Path)):
        submission = load_submission(submission)
    elif isinstance(submission, dict):
        submission = submission_from_dict(submission)
    role = role or submission.role_used or (key.roles[0] if key.roles else None)
    if resolver is None:
        resolver = build_resolver(key, mode=resolver_mode, role=role, snapshot=snapshot)

    resolved = resolve_all(resolver, key, submission.nodes, role)
    ignored_urls = [
        ex.url for sn in submission.nodes for ex in sn.url_examples if key.is_ignored_url(ex.url)
    ]
    page = match_granularity(key, submission, resolved, granularity="page", role=role)
    state = match_granularity(key, submission, resolved, granularity="state", role=role)

    def score_of(g: GranularityResult) -> float:
        return map_score(
            g.node_recall,
            g.element_recall,
            g.transition_recall,
            [g.node_precision, g.element_precision, g.transition_precision],
        )

    scores = {"page": score_of(page), "state": score_of(state)}
    chosen = page if granularity == "page" else state

    side_effects: dict[str, Any] | None = None
    if before_db and after_db:
        diffs = diff_databases(before_db, after_db)
        side_effects = diffs_to_dict(diffs)

    metrics = {
        "page_recall": page.node_recall,
        "page_precision": page.node_precision,
        "state_recall": state.node_recall,
        "state_precision": state.node_precision,
        "element_recall": chosen.element_recall,
        "element_precision": chosen.element_precision,
        "transition_recall": chosen.transition_recall,
        "transition_precision": chosen.transition_precision,
        "over_split": chosen.over_split,
        "under_split": chosen.under_split,
        "purity": chosen.purity,
        "ari": chosen.ari,
        "mutation_label_accuracy": chosen.mutation_label_accuracy,
        "exploration_side_effects": None if side_effects is None else side_effects["row_changes"],
        "mean_precision": mean_defined(
            [chosen.node_precision, chosen.element_precision, chosen.transition_precision]
        ),
    }
    report: dict[str, Any] = {
        "grader_version": __version__,
        "key": {"app": key.meta.get("app"), "version": key.meta.get("version")},
        "submission": {
            "team": submission.meta.get("team"),
            "agent": submission.meta.get("agent"),
            "role_used": submission.role_used,
        },
        "role": role,
        "granularity": granularity,
        "resolver": getattr(resolver, "name", type(resolver).__name__),
        "map_score": scores[granularity],
        "map_score_page": scores["page"],
        "map_score_state": scores["state"],
        "floor": floor,
        "meets_floor": scores["page"] >= floor,
        "metrics": metrics,
        "ignored_urls": ignored_urls,
        "page": page.to_dict(),
        "state": state.to_dict(),
        "exploration_side_effects": side_effects,
    }
    return GradeResult(report=report, page=page, state=state)


def render_markdown(report: dict[str, Any]) -> str:
    m = report["metrics"]
    g = report["granularity"]
    lines = [
        f"# Map grade — {report['submission'].get('team') or 'submission'}",
        "",
        f"- App: {report['key'].get('app')} {report['key'].get('version') or ''}",
        f"- Role: `{report['role']}` · granularity: `{g}` · resolver: `{report['resolver']}`",
        f"- **map_score ({g}): {report['map_score']:.3f}** "
        f"(page {report['map_score_page']:.3f} / state {report['map_score_state']:.3f}; "
        f"floor {report['floor']:.2f} → {'MEETS' if report['meets_floor'] else 'below'})",
        "",
        "## Metrics",
        "",
        "| metric | value |",
        "|---|---|",
    ]
    for k in (
        "page_recall",
        "page_precision",
        "state_recall",
        "state_precision",
        "element_recall",
        "element_precision",
        "transition_recall",
        "transition_precision",
        "purity",
        "ari",
        "mutation_label_accuracy",
        "mean_precision",
    ):
        lines.append(f"| {k} | {_fmt(m[k])} |")
    lines.append(f"| over_split | {m['over_split']} |")
    lines.append(f"| under_split | {m['under_split']} |")
    lines.append(
        f"| exploration_side_effects | {m['exploration_side_effects'] if m['exploration_side_effects'] is not None else 'n/a (no --before/--after)'} |"
    )
    sec = report[g]
    lines += [
        "",
        f"## Nodes ({g} granularity): {sec['true_units']} true, {sec['student_nodes']} submitted",
        "",
        "| true unit | status | student node(s) | elements | missing elements |",
        "|---|---|---|---|---|",
    ]
    for u in sec["units"]:
        status = "matched" if u["matched"] else "**MISSED**"
        miss = ", ".join(u["missing_elements"]) or "—"
        lines.append(
            f"| `{u['unit']}` | {status} | {', '.join(u['student_nodes']) or '—'} | "
            f"{u['elements_matched']}/{u['elements_total']} | {miss} |"
        )
    problems = [
        a for a in sec["assignments"] if a["kind"] in ("unresolved", "over-split", "under-split")
    ]
    if problems:
        lines += [
            "",
            "## Student nodes needing attention",
            "",
            "| student node | kind | units | unresolved urls |",
            "|---|---|---|---|",
        ]
        for a in problems:
            units = ", ".join(f"{k}×{v}" for k, v in a["units"].items()) or "—"
            lines.append(
                f"| `{a['student_node']}` | {a['kind']} | {units} | {', '.join(a['unresolved_urls']) or '—'} |"
            )
    ge = sec["global_elements"]
    lines += ["", f"## Global chrome elements: {ge['matched']}/{ge['total']} matched"]
    if ge["missing"]:
        lines.append("Missing: " + ", ".join(f"`{x}`" for x in ge["missing"]))
    if sec["missing_transitions"]:
        lines += ["", f"## Missing transitions ({len(sec['missing_transitions'])})", ""]
        lines += [f"- {t}" for t in sec["missing_transitions"][:200]]
    if sec["extra_transitions"]:
        lines += [
            "",
            f"## Submitted transitions not in the key ({len(sec['extra_transitions'])})",
            "",
        ]
        lines += [f"- {t}" for t in sec["extra_transitions"][:200]]
    if report.get("ignored_urls"):
        lines += [
            "",
            f"Ignored URLs (matched `ignore_url_patterns`): {len(report['ignored_urls'])}",
        ]
    se = report.get("exploration_side_effects")
    if se:
        lines += ["", f"## Exploration side effects: {se['row_changes']} row change(s)", ""]
        for t, d in se["tables"].items():
            lines.append(
                f"- `{t}`: +{len(d['added'])} / -{len(d['deleted'])} / ~{len(d['changed'])}"
            )
    return "\n".join(lines) + "\n"


def write_reports(result: GradeResult, out_dir: str | Path) -> tuple[Path, Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / "report.json"
    md_path = out / "report.md"
    write_json(json_path, result.report)
    write_text(md_path, render_markdown(result.report))
    return json_path, md_path
