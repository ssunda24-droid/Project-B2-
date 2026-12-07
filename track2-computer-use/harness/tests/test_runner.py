"""End-to-end runner tests against the stub control plane and the stub agent."""

import json
import os
import sys
import time
from pathlib import Path

import pytest
from conftest import AGENTS, FIXTURES, TASKS

from t2harness import schemas
from t2harness.taskrunner.agent_proc import process_alive
from t2harness.taskrunner.report import read_runs
from t2harness.taskrunner.runner import ROLE_CREDENTIALS, RunConfig, run_batch

STUB_AGENT = f'"{sys.executable}" "{FIXTURES / "stub_agent.py"}"'
INPUTS = TASKS / "inputs" / "public_inputs.json"


def _t001_sql():
    inputs = json.loads(INPUTS.read_text(encoding="utf-8"))["tasks"]["T-001"]["contact"]
    return json.dumps(
        [
            "INSERT INTO contacts (customer_id, first_name, last_name, title, email, phone, is_primary, active) "
            f"VALUES (1, '{inputs['first_name']}', '{inputs['last_name']}', '{inputs['title']}', '{inputs['email']}', '{inputs['phone']}', 0, 1)"
        ]
    )


def _cfg(stub_control, tmp_path, **kw):
    return RunConfig(
        agent=STUB_AGENT,
        out_dir=tmp_path / "results" / "batch1",
        tasks_dir=TASKS / "public",
        inputs_path=INPUTS,
        control_url=stub_control.url,
        app_url="http://127.0.0.1:1",
        log=lambda s: None,
        **kw,
    )


@pytest.fixture
def stub_env(stub_control, monkeypatch):
    monkeypatch.setenv("STUB_DB_PATH", str(stub_control.live_db))
    monkeypatch.setenv("STUB_AGENT_SQL", _t001_sql())
    return stub_control


def test_correct_edit_passes_and_files_are_written(stub_env, tmp_path, monkeypatch):
    monkeypatch.setenv("STUB_AGENT_MODE", "correct")
    cfg = _cfg(stub_env, tmp_path, task_ids=["T-001"])
    records = run_batch(cfg)
    assert len(records) == 1
    rec = records[0]
    assert rec["status"] == "pass", rec
    assert rec["invariants_ok"] and all(c["passed"] for c in rec["checks"])
    assert rec["agent_report"]["llm_steps"] == 0 and rec["agent_report"]["scripted_steps"] == 5
    schemas.validate("results", rec)
    out = cfg.out_dir
    for name in ("runs.jsonl", "runs.csv", "summary.csv", "summary.md", "batch.json"):
        assert (out / name).exists(), name
    run_dir = Path(rec["artifacts"]["run_dir"])
    for name in (
        "task.json",
        "baseline.sqlite",
        "after.sqlite",
        "agent.stdout.log",
        "agent_report.json",
        "grade.json",
    ):
        assert (run_dir / name).exists(), name
    task_json = json.loads((run_dir / "task.json").read_text(encoding="utf-8"))
    assert task_json["credentials"] == dict(
        zip(("username", "password"), ROLE_CREDENTIALS["sales"], strict=True)
    )
    assert task_json["inputs"]["contact"]["first_name"] in task_json["instruction"]
    assert "stub agent: task=T-001" in (run_dir / "agent.stdout.log").read_text(encoding="utf-8")
    # restore + setup + sim/clear + db-path were called in order
    calls = stub_env.state.calls
    assert (
        calls.index("POST /control/restore/base")
        < calls.index("GET /control/db-path")
        < calls.index("POST /control/sim/clear")
    )
    md = (out / "summary.md").read_text(encoding="utf-8")
    assert "T-001" in md and "automate" in md
    assert read_runs(out / "runs.jsonl")[0]["run_id"] == rec["run_id"]


def test_collateral_change_fails_invariants(stub_env, tmp_path, monkeypatch):
    monkeypatch.setenv("STUB_AGENT_MODE", "collateral")
    rec = run_batch(_cfg(stub_env, tmp_path, task_ids=["T-001"]))[0]
    assert rec["status"] == "fail"
    assert all(c["passed"] for c in rec["checks"])
    assert not rec["invariants_ok"]
    assert rec["invariant_violations"][0].startswith("parts:")


def test_noop_fails_and_exit_code_ignored(stub_env, tmp_path, monkeypatch):
    monkeypatch.setenv("STUB_AGENT_MODE", "noop")
    rec = run_batch(_cfg(stub_env, tmp_path, task_ids=["T-001"]))[0]
    assert rec["status"] == "fail" and rec["invariants_ok"]
    monkeypatch.setenv("STUB_AGENT_MODE", "crash")  # correct edit, exit code 3
    rec = run_batch(_cfg(stub_env, tmp_path / "b", task_ids=["T-001"]))[0]
    assert rec["status"] == "pass"


def test_setup_sql_is_applied_and_baseline_reflects_it(stub_env, tmp_path, monkeypatch):
    import sqlite3

    monkeypatch.setenv("STUB_AGENT_MODE", "noop")
    rec = run_batch(_cfg(stub_env, tmp_path, task_ids=["T-028"]))[0]
    base = sqlite3.connect(rec["artifacts"]["baseline_db"])
    assert base.execute("SELECT title FROM contacts WHERE id = 1").fetchone()[0] == "Intern"
    base.close()
    assert rec["status"] == "fail"
    assert "POST /control/sql" in stub_env.state.calls


def test_timeout_kills_process_tree(stub_env, tmp_path, monkeypatch):
    monkeypatch.setenv("STUB_AGENT_MODE", "sleep")
    t0 = time.time()
    rec = run_batch(_cfg(stub_env, tmp_path, task_ids=["T-001"], timeout_override=3))[0]
    assert rec["status"] == "timeout"
    assert time.time() - t0 < 30
    run_dir = Path(rec["artifacts"]["run_dir"])
    child_pid = int((run_dir / "child.pid").read_text())
    self_pid = int((run_dir / "self.pid").read_text())
    deadline = time.time() + 10
    while time.time() < deadline and (process_alive(child_pid) or process_alive(self_pid)):
        time.sleep(0.2)
    assert not process_alive(self_pid), "agent process survived the kill"
    assert not process_alive(child_pid), "grandchild survived the kill tree"


def test_profile_matrix_applies_sim_profiles(stub_env, tmp_path, monkeypatch):
    monkeypatch.setenv("STUB_AGENT_MODE", "correct")
    cfg = _cfg(
        stub_env,
        tmp_path,
        task_ids=["T-001"],
        profiles=["none", "P1-cosmetic", "single-rename_labels"],
        repeat=2,
        sim_seed_per_run=True,
    )
    records = run_batch(cfg)
    assert len(records) == 6
    assert {r["profile"] for r in records} == {"none", "P1-cosmetic", "single-rename_labels"}
    assert all(r["status"] == "pass" for r in records)
    hashes = {r["profile"]: r["sim_state_hash"] for r in records}
    assert hashes["none"] is None and hashes["P1-cosmetic"] and hashes["single-rename_labels"]
    seeds = sorted(r["sim_seed"] for r in records if r["profile"] == "P1-cosmetic")
    assert seeds == [1, 2]
    assert stub_env.state.calls.count("POST /control/sim/apply") == 4
    md = (cfg.out_dir / "summary.md").read_text(encoding="utf-8")
    assert "P1-cosmetic" in md and "single-rename_labels" in md
    rows = (cfg.out_dir / "summary.csv").read_text(encoding="utf-8").splitlines()
    assert len(rows) == 4  # header + 3 profiles


def test_control_plane_down_is_reported(tmp_path):
    from t2harness.control_client import ControlError

    cfg = RunConfig(
        agent=STUB_AGENT,
        out_dir=tmp_path / "x",
        tasks_dir=TASKS / "public",
        inputs_path=INPUTS,
        control_url="http://127.0.0.1:9",
        task_ids=["T-001"],
    )
    with pytest.raises(ControlError):
        run_batch(cfg)


def test_noop_agent_scores_zero_on_every_task(stub_control, tmp_path):
    noop = f'"{sys.executable}" "{AGENTS / "example_noop" / "run.py"}"'
    cfg = RunConfig(
        agent=noop,
        out_dir=tmp_path / "noop",
        tasks_dir=TASKS / "public",
        inputs_path=INPUTS,
        control_url=stub_control.url,
        log=lambda s: None,
    )
    records = run_batch(cfg)
    assert len(records) == 30
    assert all(r["status"] == "fail" for r in records), [
        r["task_id"] for r in records if r["status"] != "fail"
    ]
    assert all(r["invariants_ok"] for r in records)
    assert all(r["agent_report"]["actions"] == 0 for r in records)
    md = (cfg.out_dir / "summary.md").read_text(encoding="utf-8")
    assert "not yet" in md and md.count("| **all** |") == 1


@pytest.mark.skipif(os.name != "nt", reason="Windows-specific command parsing")
def test_windows_command_string_with_quotes(stub_env, tmp_path, monkeypatch):
    monkeypatch.setenv("STUB_AGENT_MODE", "correct")
    rec = run_batch(_cfg(stub_env, tmp_path, task_ids=["T-001"]))[0]
    assert rec["status"] == "pass"
