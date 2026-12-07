"""``t2`` command line: map grade|verify|audit|record, tasks run|grade|report|lint, smoke, sim."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from t2harness import ANSWER_KEY_DIR, TASKS_DIR, __version__, schemas
from t2harness.control_client import ControlClient, ControlError
from t2harness.util import write_json

app = typer.Typer(
    help="Track 2 harness: application-map grader (B1) and task runner (B2).", no_args_is_help=True
)
map_app = typer.Typer(help="Application-map coverage grader.", no_args_is_help=True)
tasks_app = typer.Typer(help="Auto-graded tasks: run, grade, report, lint.", no_args_is_help=True)
sim_app = typer.Typer(
    help="Change-simulator control (apply/clear/state/list).", no_args_is_help=True
)
app.add_typer(map_app, name="map")
app.add_typer(tasks_app, name="tasks")
app.add_typer(sim_app, name="sim")

console = Console(highlight=False)
err_console = Console(stderr=True, highlight=False)

DEFAULT_KEY = ANSWER_KEY_DIR / "generated" / "meridian.map.json"


def _fail(msg: str, code: int = 1) -> None:
    err_console.print(f"[red]error:[/red] {msg}")
    raise typer.Exit(code)


def _version_callback(value: bool) -> None:
    if value:
        console.print(f"t2harness {__version__}")
        raise typer.Exit()


@app.callback()
def _root(
    version: bool = typer.Option(
        False, "--version", help="print version and exit", callback=_version_callback, is_eager=True
    ),
) -> None:
    """Track 2 harness."""


# ------------------------------------------------------------------------------------ map


@map_app.command("grade")
def map_grade(
    key: Path = typer.Option(DEFAULT_KEY, "--key", help="answer key JSON"),
    submission: Path = typer.Option(..., "--submission", help="student submission JSON"),
    granularity: str = typer.Option("page", "--granularity", help="page | state"),
    role: str | None = typer.Option(
        None, "--role", help="grade as this role (default: submission meta.role_used)"
    ),
    out: Path | None = typer.Option(
        None,
        "--out",
        help="directory for report.json / report.md (default: next to the submission)",
    ),
    resolver: str = typer.Option("auto", "--resolver", help="auto | meridian | pattern | fixture"),
    snapshot: Path | None = typer.Option(
        None, "--snapshot", help="base.sqlite for the meridian resolver"
    ),
    before: Path | None = typer.Option(
        None, "--before", help="base.sqlite (exploration side effects)"
    ),
    after: Path | None = typer.Option(
        None, "--after", help="live.sqlite after exploration (side effects)"
    ),
    floor: float = typer.Option(0.90, "--floor", help="B1 floor on the page-granularity score"),
) -> None:
    """Grade a submission against the answer key; writes report.json and report.md."""
    from t2harness.mapgrader.report import grade, write_reports

    if granularity not in ("page", "state"):
        _fail("--granularity must be page or state")
    if not key.exists():
        _fail(f"answer key not found: {key}")
    if not submission.exists():
        _fail(f"submission not found: {submission}")
    try:
        result = grade(
            key,
            submission,
            granularity=granularity,
            role=role,
            resolver_mode=resolver,
            snapshot=snapshot,
            before_db=before,
            after_db=after,
            floor=floor,
        )
    except schemas.SchemaError as exc:
        _fail(str(exc))
    out_dir = out or submission.parent / f"{submission.stem}.report"
    json_path, md_path = write_reports(result, out_dir)
    m = result.report["metrics"]
    table = Table(
        title=f"map_score ({granularity}) = {result.map_score:.3f}  (page {result.report['map_score_page']:.3f} / state {result.report['map_score_state']:.3f})"
    )
    table.add_column("metric")
    table.add_column("value", justify="right")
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
    ):
        v = m[k]
        table.add_row(k, "n/a" if v is None else f"{v:.3f}")
    table.add_row("over_split / under_split", f"{m['over_split']} / {m['under_split']}")
    table.add_row(
        "exploration_side_effects",
        "n/a" if m["exploration_side_effects"] is None else str(m["exploration_side_effects"]),
    )
    console.print(table)
    console.print(
        f"floor {floor:.2f}: {'MEETS' if result.report['meets_floor'] else 'below'}  ->  {json_path}, {md_path}"
    )


@map_app.command("verify")
def map_verify(
    key: Path = typer.Option(DEFAULT_KEY, "--key"),
    app_url: str = typer.Option("http://127.0.0.1:5050", "--app-url"),
    out: Path | None = typer.Option(None, "--out", help="verify report JSON"),
    login_path: str = typer.Option("/login", "--login-path"),
    headed: bool = typer.Option(False, "--headed"),
    credentials: list[str] = typer.Option(
        [], "--cred", help="role:user:password (repeatable; defaults to the SPEC accounts)"
    ),
) -> None:
    """Verify the key against the live app (hints must be on: MERIDIAN_MAP_HINTS=1)."""
    from t2harness.crawler.verify_answer_key import DEFAULT_CREDENTIALS, verify_key, write_report

    creds = dict(DEFAULT_CREDENTIALS)
    for c in credentials:
        parts = c.split(":", 2)
        if len(parts) != 3:
            _fail(f"--cred must be role:user:password, got {c!r}")
        creds[parts[0]] = (parts[1], parts[2])
    report = verify_key(
        key,
        app_url,
        credentials=creds,
        login_path=login_path,
        headless=not headed,
        log=lambda s: err_console.print(s),
    )
    out = out or key.parent / f"{key.stem}.verify.json"
    write_report(report, out)
    console.print(
        f"{report['fixtures_checked']} fixtures over {report['nodes_checked']} nodes; failures: {len(report['failures'])} -> {out}"
    )
    if not report["ok"]:
        raise typer.Exit(1)


@map_app.command("audit")
def map_audit(
    before: Path = typer.Option(..., "--before", help="base.sqlite"),
    after: Path = typer.Option(..., "--after", help="live.sqlite after exploration"),
    out: Path | None = typer.Option(None, "--out", help="JSON report path"),
) -> None:
    """Row-level DB diff (exploration side effects), ignoring audit_log, users.last_login_at, app_settings.session_epoch."""
    from t2harness.dbdiff import diff_databases, diffs_to_dict

    for p in (before, after):
        if not p.exists():
            _fail(f"not found: {p}")
    diffs = diff_databases(before, after)
    doc = diffs_to_dict(diffs)
    doc["exploration_side_effects"] = doc["row_changes"]
    if out:
        write_json(out, doc)
    console.print(f"exploration_side_effects = {doc['row_changes']}")
    for d in diffs:
        console.print("  " + d.summary())
    if out:
        console.print(f"-> {out}")


@map_app.command("record")
def map_record(
    app_url: str = typer.Option("http://127.0.0.1:5050", "--app-url"),
    out: Path = typer.Option(Path("draft.map.json"), "--out"),
    role: str = typer.Option("admin", "--role", help="role_used recorded in meta"),
    team: str = typer.Option("record-mode", "--team"),
) -> None:
    """Open a headed browser; browse by hand; closing it writes a draft submission."""
    from t2harness.crawler.record_mode import record

    sub = record(app_url, out, role_used=role, team=team)
    console.print(f"wrote {out}: {len(sub['nodes'])} nodes, {len(sub['edges'])} edges")


# ------------------------------------------------------------------------------------ tasks


@tasks_app.command("run")
def tasks_run(
    agent: str = typer.Option(
        ..., "--agent", help='agent command, e.g. "python agents/example_noop/run.py"'
    ),
    tasks: Path = typer.Option(
        TASKS_DIR / "public", "--tasks", help="task directory or a single task file"
    ),
    task: list[str] = typer.Option([], "--task", help="task id (repeatable)"),
    repeat: int = typer.Option(1, "--repeat", min=1),
    profile: list[str] = typer.Option(
        [], "--profile", help="sim profile name/path (repeatable; default none)"
    ),
    profile_matrix: str | None = typer.Option(None, "--profile-matrix", help="single | all"),
    mutations: str | None = typer.Option(
        None, "--mutations", help="comma-separated implemented mutation ids for the single-* matrix"
    ),
    sim_seed: int = typer.Option(1, "--sim-seed"),
    sim_seed_per_run: bool = typer.Option(False, "--sim-seed-per-run"),
    app_url: str = typer.Option("http://127.0.0.1:5050", "--app-url"),
    control_url: str = typer.Option("http://127.0.0.1:5051", "--control-url"),
    out: Path | None = typer.Option(
        None, "--out", help="results/<batch> (default results/<timestamp>-<agent>)"
    ),
    inputs: Path = typer.Option(TASKS_DIR / "inputs" / "public_inputs.json", "--inputs"),
    live_db: Path | None = typer.Option(
        None, "--live-db", help="override the live DB path reported by /control/db-path"
    ),
    agent_cwd: Path | None = typer.Option(None, "--agent-cwd"),
    timeout: int | None = typer.Option(None, "--timeout", help="override every task's timeout_s"),
    verdict_threshold: float = typer.Option(0.90, "--verdict-threshold"),
    max_severity: str = typer.Option(
        "S2", "--max-severity", help="profiles up to this severity decide the verdict"
    ),
) -> None:
    """Run an agent over tasks × profiles × repeats and write runs.jsonl / csv / summary."""
    from t2harness.sim_profiles import expand_matrix, set_implemented
    from t2harness.taskrunner.runner import RunConfig, default_batch_name, run_batch

    if mutations:
        try:
            set_implemented([m.strip() for m in mutations.split(",") if m.strip()])
        except ValueError as exc:
            _fail(str(exc))
    try:
        profiles = expand_matrix(profile_matrix, list(profile))
    except ValueError as exc:
        _fail(str(exc))
    out_dir = out or Path("results") / default_batch_name(agent)
    cfg = RunConfig(
        agent=agent,
        out_dir=out_dir,
        tasks_dir=tasks,
        task_ids=list(task) or None,
        inputs_path=inputs,
        repeat=repeat,
        profiles=profiles,
        sim_seed=sim_seed,
        sim_seed_per_run=sim_seed_per_run,
        app_url=app_url,
        control_url=control_url,
        live_db=live_db,
        agent_cwd=agent_cwd,
        verdict_threshold=verdict_threshold,
        max_severity=max_severity,
        timeout_override=timeout,
        log=lambda s: err_console.print(s),
    )
    try:
        records = run_batch(cfg)
    except ControlError as exc:
        _fail(f"control plane: {exc}")
    except FileNotFoundError as exc:
        _fail(str(exc))
    passes = sum(1 for r in records if r["status"] == "pass")
    console.print(f"{len(records)} runs, {passes} passed -> {out_dir / 'summary.md'}")


@tasks_app.command("grade")
def tasks_grade(
    task: str = typer.Option(..., "--task", help="task id, e.g. T-007"),
    after: Path = typer.Option(..., "--after", help="after.sqlite"),
    baseline: Path | None = typer.Option(
        None, "--baseline", help="baseline.sqlite (default: base DB + setup_sql)"
    ),
    db: Path | None = typer.Option(
        None, "--db", help="base snapshot used to build the baseline when --baseline is absent"
    ),
    tasks: Path = typer.Option(TASKS_DIR / "public", "--tasks"),
    inputs: Path = typer.Option(TASKS_DIR / "inputs" / "public_inputs.json", "--inputs"),
    out: Path | None = typer.Option(None, "--out", help="write grade JSON here"),
) -> None:
    """Grade an existing database for one task."""
    import sqlite3

    from t2harness.fixture_db import locate_base_db
    from t2harness.taskrunner.grader import grade_task
    from t2harness.taskrunner.tasks import find_task, inputs_for, load_inputs
    from t2harness.util import copy_sqlite

    try:
        t = find_task(task, tasks)
    except FileNotFoundError as exc:
        _fail(str(exc))
    task_inputs = inputs_for(t, load_inputs(inputs))
    tmp = None
    if baseline is None:
        base, source = locate_base_db(db)
        tmp = tempfile.mkdtemp(prefix="t2grade-")
        baseline = copy_sqlite(base, Path(tmp) / "baseline.sqlite")
        conn = sqlite3.connect(str(baseline))
        try:
            for stmt in t.setup_sql:
                conn.execute(stmt)
            conn.commit()
        finally:
            conn.close()
        err_console.print(f"baseline built from {source} snapshot {base}")
    outcome = grade_task(t, after, baseline, task_inputs)
    for c in outcome.checks:
        console.print(
            f"  [{'green' if c.passed else 'red'}]{'PASS' if c.passed else 'FAIL'}[/] {c.name}"
            + (f" - {c.detail}" if c.detail else "")
        )
    for v in outcome.invariant_violations:
        console.print(f"  [red]INVARIANT[/] {v}")
    console.print(f"{t.id}: {'PASS' if outcome.passed else 'FAIL'}")
    if out:
        write_json(out, outcome.to_dict())
    raise typer.Exit(0 if outcome.passed else 1)


@tasks_app.command("report")
def tasks_report(
    batch_dir: Path = typer.Argument(..., help="results/<batch> containing runs.jsonl"),
    verdict_threshold: float = typer.Option(0.90, "--verdict-threshold"),
    max_severity: str = typer.Option("S2", "--max-severity"),
) -> None:
    """Regenerate runs.csv, summary.csv and summary.md from runs.jsonl."""
    from t2harness.taskrunner.report import write_all_reports

    try:
        paths = write_all_reports(batch_dir, threshold=verdict_threshold, max_severity=max_severity)
    except FileNotFoundError as exc:
        _fail(str(exc))
    for k, p in paths.items():
        console.print(f"{k}: {p}")


@tasks_app.command("lint")
def tasks_lint(
    tasks: Path = typer.Argument(TASKS_DIR / "public", help="task directory or file"),
    db: Path | None = typer.Option(
        None,
        "--db",
        help="base snapshot (default: practice app snapshot, else synthetic fixture DB)",
    ),
    inputs: Path = typer.Option(TASKS_DIR / "inputs" / "public_inputs.json", "--inputs"),
    strict: bool = typer.Option(False, "--strict", help="warnings fail too"),
    json_out: Path | None = typer.Option(None, "--json", help="write issues as JSON"),
) -> None:
    """Validate every task file and execute every SQL check against the base DB."""
    from t2harness.fixture_db import locate_base_db
    from t2harness.taskrunner.lint import lint_tasks

    try:
        base, source = locate_base_db(db)
    except FileNotFoundError as exc:
        _fail(str(exc))
    issues, summary = lint_tasks(tasks, base_db=base, inputs_path=inputs)
    for i in issues:
        colour = "red" if i.level == "error" else "yellow"
        console.print(f"[{colour}]{i.level}[/{colour}] {i.task_id}: {i.message}")
    console.print(
        f"{summary['tasks']} task(s) linted against {source} snapshot ({base}); errors={summary['errors']} warnings={summary['warnings']}"
    )
    dist = summary["distribution"]
    console.print(
        "distribution: "
        + ", ".join(f"{c} {v['short']}/{v['medium']}/{v['long']}" for c, v in dist.items())
    )
    if json_out:
        write_json(json_out, {"issues": [i.__dict__ for i in issues], "summary": summary})
    if summary["errors"] or (strict and summary["warnings"]):
        raise typer.Exit(1)


# ------------------------------------------------------------------------------------ smoke / sim


@app.command("smoke")
def smoke(
    app_url: str = typer.Option("http://127.0.0.1:5050", "--app-url"),
    control_url: str = typer.Option("http://127.0.0.1:5051", "--control-url"),
    username: str = typer.Option("admin", "--username"),
    password: str = typer.Option("admin123", "--password"),
    no_browser: bool = typer.Option(False, "--no-browser", help="skip the Playwright login walk"),
) -> None:
    """Health-check the control plane, restore base, and log in through the UI."""
    import urllib.request

    client = ControlClient(control_url)
    try:
        h = client.health()
        console.print(f"control plane: ok (profile={h.get('sim_profile')}, db={h.get('db_path')})")
        r = client.reset()
        console.print(f"reset: {r}")
    except ControlError as exc:
        _fail(str(exc))
    try:
        with urllib.request.urlopen(app_url, timeout=10) as resp:  # noqa: S310 - loopback
            ctype = resp.headers.get("Content-Type", "")
            console.print(f"app: HTTP {resp.status} {ctype}")
            if "text/html" not in ctype:
                _fail("app did not answer with text/html")
    except OSError as exc:
        _fail(f"app unreachable at {app_url}: {exc}")
    if no_browser:
        return
    try:
        from playwright.sync_api import sync_playwright

        from t2harness.crawler.dom import launch_chromium
        from t2harness.crawler.naive_crawler import login

        with sync_playwright() as pw:
            browser = launch_chromium(pw, headless=True)
            page = browser.new_page()
            ok = login(page, app_url, username, password)
            title = page.title()
            browser.close()
        console.print(f"browser login as {username}: {'ok' if ok else 'FAILED'} (title: {title})")
        if not ok:
            raise typer.Exit(1)
    except ImportError:
        console.print("playwright not installed; skipped browser walk")


@sim_app.command("apply")
def sim_apply(
    profile: str = typer.Argument(
        ..., help="profile name (none, P1-cosmetic, single-<id>, ...) or a JSON path"
    ),
    seed: int = typer.Option(1, "--seed"),
    control_url: str = typer.Option("http://127.0.0.1:5051", "--control-url"),
    mutations: str | None = typer.Option(
        None, "--mutations", help="comma-separated implemented mutation ids"
    ),
) -> None:
    from t2harness.sim_profiles import resolve_profile, set_implemented

    if mutations:
        set_implemented([m.strip() for m in mutations.split(",") if m.strip()])
    client = ControlClient(control_url)
    try:
        if profile == "none":
            console.print(json.dumps(client.sim_clear()))
        else:
            console.print(json.dumps(client.sim_apply(resolve_profile(profile, seed=seed))))
    except (ControlError, ValueError, schemas.SchemaError) as exc:
        _fail(str(exc))


@sim_app.command("clear")
def sim_clear(control_url: str = typer.Option("http://127.0.0.1:5051", "--control-url")) -> None:
    try:
        console.print(json.dumps(ControlClient(control_url).sim_clear()))
    except ControlError as exc:
        _fail(str(exc))


@sim_app.command("state")
def sim_state(control_url: str = typer.Option("http://127.0.0.1:5051", "--control-url")) -> None:
    try:
        console.print(json.dumps(ControlClient(control_url).sim_state(), indent=2))
    except ControlError as exc:
        _fail(str(exc))


@sim_app.command("list")
def sim_list(
    show: bool = typer.Option(False, "--show", help="print each profile's mutations"),
) -> None:
    """List the named profiles and single-<mutation> profiles the runner knows."""
    from t2harness.sim_profiles import named_profiles, profile_severity, single_profile_names

    for name, muts in named_profiles().items():
        console.print(
            f"{name:16} {profile_severity(name, muts):3} "
            + (", ".join(muts) if show else f"{len(muts)} mutation(s)")
        )
    for name in single_profile_names():
        console.print(f"{name:40} {profile_severity(name)}")


def main() -> None:
    try:
        app()
    except BrokenPipeError:  # pragma: no cover
        sys.exit(0)


if __name__ == "__main__":
    main()
