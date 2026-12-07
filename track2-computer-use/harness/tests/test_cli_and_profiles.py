import json
import sqlite3

import pytest
from conftest import TASKS
from typer.testing import CliRunner

from t2harness import schemas
from t2harness.cli import app
from t2harness.sim_profiles import (
    ALL_MUTATIONS,
    expand_matrix,
    named_profiles,
    profile_severity,
    resolve_profile,
    set_implemented,
    single_profile_names,
)
from t2harness.util import copy_sqlite

runner = CliRunner()


def test_version():
    r = runner.invoke(app, ["--version"])
    assert r.exit_code == 0 and "t2harness" in r.output


def test_map_grade_cli(toy_key_path, toy_submission_path, tmp_path):
    r = runner.invoke(
        app,
        [
            "map",
            "grade",
            "--key",
            str(toy_key_path),
            "--submission",
            str(toy_submission_path),
            "--out",
            str(tmp_path),
            "--resolver",
            "pattern",
        ],
    )
    assert r.exit_code == 0, r.output
    assert (tmp_path / "report.json").exists() and (tmp_path / "report.md").exists()
    assert "map_score" in r.output
    r = runner.invoke(
        app,
        [
            "map",
            "grade",
            "--key",
            str(toy_key_path),
            "--submission",
            str(toy_submission_path),
            "--granularity",
            "bogus",
        ],
    )
    assert r.exit_code == 1


def test_map_audit_cli(base_db, tmp_path):
    after = copy_sqlite(base_db, tmp_path / "after.sqlite")
    conn = sqlite3.connect(str(after))
    conn.execute("UPDATE parts SET on_hand_qty = 5 WHERE id = 6")
    conn.execute("UPDATE users SET last_login_at = 'x' WHERE id = 2")
    conn.commit()
    conn.close()
    out = tmp_path / "audit.json"
    r = runner.invoke(
        app, ["map", "audit", "--before", str(base_db), "--after", str(after), "--out", str(out)]
    )
    assert r.exit_code == 0, r.output
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert doc["exploration_side_effects"] == 1 and doc["tables_changed"] == ["parts"]


def test_tasks_lint_cli(base_db):
    r = runner.invoke(app, ["tasks", "lint", str(TASKS / "public"), "--db", str(base_db)])
    assert r.exit_code == 0, r.output
    assert "30 task(s) linted" in r.output and "errors=0" in r.output


def test_tasks_grade_cli(base_db, tmp_path):
    after = copy_sqlite(base_db, tmp_path / "after.sqlite")
    r = runner.invoke(
        app, ["tasks", "grade", "--task", "T-012", "--after", str(after), "--db", str(base_db)]
    )
    assert r.exit_code == 1 and "FAIL" in r.output
    conn = sqlite3.connect(str(after))
    conn.execute(
        "UPDATE orders SET status='Approved', approved_by=4, approved_at='2026-09-07 10:00:00' WHERE id=2"
    )
    conn.commit()
    conn.close()
    out = tmp_path / "grade.json"
    r = runner.invoke(
        app,
        [
            "tasks",
            "grade",
            "--task",
            "T-012",
            "--after",
            str(after),
            "--db",
            str(base_db),
            "--out",
            str(out),
        ],
    )
    assert r.exit_code == 0, r.output
    assert json.loads(out.read_text(encoding="utf-8"))["passed"] is True


def test_tasks_report_cli(tmp_path):
    rec = {
        "run_id": "T-001-none-00-abc",
        "batch": "b",
        "task_id": "T-001",
        "category": "create",
        "tier": "short",
        "agent": "x",
        "profile": "none",
        "sim_seed": 1,
        "sim_state_hash": None,
        "run_idx": 0,
        "status": "pass",
        "duration_s": 1.0,
        "started_at": "2026-09-07T00:00:00Z",
        "checks": [{"name": "c", "passed": True}],
        "invariants_ok": True,
        "invariant_violations": [],
        "agent_report": {"actions": 3, "llm_steps": 1, "scripted_steps": 2},
        "artifacts": {},
        "error": None,
    }
    schemas.validate("results", rec)
    batch = tmp_path / "batch"
    batch.mkdir()
    lines = []
    for i, status in enumerate(["pass", "pass", "fail"]):
        r = dict(rec, run_idx=i, status=status, run_id=f"r{i}")
        lines.append(json.dumps(r))
    r2 = dict(rec, profile="P3-behavioral", run_id="r9", status="fail")
    lines.append(json.dumps(r2))
    (batch / "runs.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    r = runner.invoke(app, ["tasks", "report", str(batch), "--verdict-threshold", "0.6"])
    assert r.exit_code == 0, r.output
    md = (batch / "summary.md").read_text(encoding="utf-8")
    assert "**automate**" in md  # 2/3 on none >= 0.6; P3 (S3) is ignored for the verdict
    csv = (batch / "summary.csv").read_text(encoding="utf-8").splitlines()
    assert csv[0].startswith(
        "task_id,category,tier,profile,severity,n,passes,pass_rate,wilson_low,wilson_high"
    )
    assert any(line.startswith("T-001,create,short,none,S0,3,2,0.6667") for line in csv)
    runs = (batch / "runs.csv").read_text(encoding="utf-8").splitlines()
    assert len(runs) == 5
    r = runner.invoke(app, ["tasks", "report", str(batch), "--verdict-threshold", "0.9"])
    assert "**not yet**" in (batch / "summary.md").read_text(encoding="utf-8")


def test_sim_profiles_validate_against_schema():
    for name in list(named_profiles()) + single_profile_names():
        doc = resolve_profile(name, seed=3)
        schemas.validate("sim-profile", doc)
        assert doc["seed"] == 3 and doc["profile"] == name
    assert len(single_profile_names()) == 18
    assert profile_severity("none") == "S0" and profile_severity("P1-cosmetic") == "S1"
    assert profile_severity("single-inject_modal_notice") == "S3"
    assert expand_matrix("single", []) == ["none", *single_profile_names()]
    assert expand_matrix(None, ["P2-structural"]) == ["P2-structural"]
    with pytest.raises(ValueError):
        resolve_profile("single-nope", seed=1)
    with pytest.raises(ValueError):
        expand_matrix("weird", [])


def test_implemented_mutations_configurable(monkeypatch):
    try:
        set_implemented(["rename_labels", "extra_confirm_step"])
        assert single_profile_names() == ["single-rename_labels", "single-extra_confirm_step"]
        assert named_profiles()["P5-chaos"] == ["rename_labels"]
        with pytest.raises(ValueError):
            set_implemented(["bogus"])
    finally:
        set_implemented(None)
    monkeypatch.setenv("T2_SIM_MUTATIONS", "theme_swap,loading_delay")
    assert single_profile_names() == ["single-theme_swap", "single-loading_delay"]
    assert len(ALL_MUTATIONS) == 21


def test_sim_list_cli():
    r = runner.invoke(app, ["sim", "list", "--show"])
    assert r.exit_code == 0 and "P5-chaos" in r.output and "single-rename_labels" in r.output


def test_profile_json_file(tmp_path):
    p = tmp_path / "custom.json"
    p.write_text(
        json.dumps(
            {
                "profile": "custom",
                "seed": 5,
                "mutations": [{"id": "theme_swap", "params": {"theme": "dark"}}],
            }
        ),
        encoding="utf-8",
    )
    doc = resolve_profile(str(p), seed=1)
    assert doc["seed"] == 5 and doc["mutations"][0]["params"]["theme"] == "dark"
