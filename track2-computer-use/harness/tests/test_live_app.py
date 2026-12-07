"""End-to-end against the real practice app (slow; run via ``verify.py --full``).

Starts ``meridian run --control`` on free ports with a private data directory, then:

* the no-op agent on two tasks must ``fail`` (not ``error``) with the invariants intact;
* the script-only baseline on T-001 must ``pass`` and report ``llm_steps: 0``.

Skipped when the practice app is not installed or no Chromium can be launched.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import pytest
from conftest import AGENTS, TASKS

from t2harness.taskrunner.agent_proc import kill_tree
from t2harness.taskrunner.runner import RunConfig, run_batch

pytestmark = pytest.mark.slow
pytest.importorskip("meridian", reason="practice app not installed")
pytest.importorskip("playwright.sync_api", reason="playwright not installed")

INPUTS = TASKS / "inputs" / "public_inputs.json"
NOOP = f'"{sys.executable}" "{AGENTS / "example_noop" / "run.py"}"'
BASELINE = f'"{sys.executable}" "{AGENTS / "baseline_script" / "run.py"}"'


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _health(control_url: str) -> bool:
    try:
        with urllib.request.urlopen(control_url + "/control/health", timeout=5) as resp:
            return bool(json.loads(resp.read().decode() or "{}").get("ok"))
    except Exception:
        return False


@pytest.fixture(scope="module")
def chromium_available() -> None:
    from playwright.sync_api import sync_playwright

    from t2harness.crawler.dom import launch_chromium

    try:
        with sync_playwright() as pw:
            launch_chromium(pw, headless=True).close()
    except Exception as exc:  # pragma: no cover - environment dependent
        pytest.skip(f"no Chromium available: {str(exc)[:120]}")


@pytest.fixture(scope="module")
def live_app():
    tmp = Path(tempfile.mkdtemp(prefix="t2-live-app-"))
    port, cport = _free_port(), _free_port()
    env = dict(os.environ, MERIDIAN_DATA_DIR=str(tmp), PYTHONUTF8="1")
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "meridian.cli",
            "run",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--control",
            "--control-port",
            str(cport),
        ],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    app_url, control_url = f"http://127.0.0.1:{port}", f"http://127.0.0.1:{cport}"
    try:
        deadline = time.time() + 60
        while time.time() < deadline and not _health(control_url):
            if proc.poll() is not None:
                pytest.fail(f"practice app exited early with code {proc.returncode}")
            time.sleep(0.5)
        if not _health(control_url):
            pytest.fail("practice app did not come up within 60 s")
        yield app_url, control_url
    finally:
        kill_tree(proc)
        shutil.rmtree(tmp, ignore_errors=True)


def _cfg(live_app, out_dir: Path, agent: str, task_ids: list[str]) -> RunConfig:
    app_url, control_url = live_app
    return RunConfig(
        agent=agent,
        out_dir=out_dir,
        tasks_dir=TASKS / "public",
        task_ids=task_ids,
        inputs_path=INPUTS,
        app_url=app_url,
        control_url=control_url,
        log=lambda s: None,
    )


def test_noop_agent_fails_cleanly_on_real_app(live_app, tmp_path):
    records = run_batch(_cfg(live_app, tmp_path / "noop", NOOP, ["T-001", "T-012"]))
    assert [r["task_id"] for r in records] == ["T-001", "T-012"]
    for rec in records:
        assert rec["status"] == "fail", rec
        assert rec["error"] is None
        assert rec["invariants_ok"], rec["invariant_violations"]
        assert not all(c["passed"] for c in rec["checks"])
        assert rec["agent_report"]["actions"] == 0
    assert (tmp_path / "noop" / "summary.md").exists()


def test_baseline_script_passes_t001_on_real_app(live_app, chromium_available, tmp_path):
    rec = run_batch(_cfg(live_app, tmp_path / "baseline", BASELINE, ["T-001"]))[0]
    run_dir = Path(rec["artifacts"]["run_dir"])
    stderr = (run_dir / "agent.stderr.log").read_text(encoding="utf-8", errors="replace")
    assert rec["status"] == "pass", (rec["checks"], rec["invariant_violations"], stderr[-2000:])
    report = rec["agent_report"]
    assert report["llm_steps"] == 0 and report["llm_calls"] == 0
    assert report["scripted_steps"] > 0 and report["actions"] == report["scripted_steps"]
    assert report["notes"].startswith("ok")
