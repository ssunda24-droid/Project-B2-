"""Spawn the agent command with the contract environment and kill its whole tree on timeout.

Windows: the agent runs in its own process group and is killed with ``taskkill /T /F``.
POSIX: ``start_new_session=True`` and ``os.killpg``. Both are exercised by
``tests/test_runner.py`` (the stub agent spawns a grandchild that must not survive).
"""

from __future__ import annotations

import os
import shlex
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

IS_WINDOWS = sys.platform.startswith("win")


@dataclass
class AgentResult:
    returncode: int | None
    timed_out: bool
    duration_s: float
    pid: int | None = None
    spawn_error: str | None = None


def _popen_args(command: str) -> list[str] | str:
    if IS_WINDOWS:
        # CreateProcess parses the command line itself (quotes honoured); no cmd.exe wrapper
        # so the tree is exactly agent -> children.
        return command
    return shlex.split(command)


def kill_tree(proc: subprocess.Popen) -> None:
    """Kill ``proc`` and every descendant. Safe to call when it already exited."""
    if proc.poll() is not None and not IS_WINDOWS:
        # still try the group: grandchildren may outlive a finished parent
        pass
    try:
        if IS_WINDOWS:
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                capture_output=True,
                check=False,
                timeout=30,
            )
        else:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except ProcessLookupError:
                return
            deadline = time.time() + 3
            while time.time() < deadline and proc.poll() is None:
                time.sleep(0.05)
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except ProcessLookupError:
                pass
    finally:
        try:
            proc.kill()
        except OSError:
            pass
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass


def run_agent(
    command: str,
    *,
    env: dict[str, str],
    cwd: str | Path | None,
    timeout_s: float,
    stdout_path: Path,
    stderr_path: Path,
) -> AgentResult:
    started = time.time()
    stdout_path.parent.mkdir(parents=True, exist_ok=True)
    creationflags = 0
    popen_kwargs: dict = {}
    if IS_WINDOWS:
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
    else:
        popen_kwargs["start_new_session"] = True
    full_env = {**os.environ, **env}
    with stdout_path.open("wb") as out, stderr_path.open("wb") as err:
        try:
            proc = subprocess.Popen(
                _popen_args(command),
                cwd=str(cwd) if cwd else None,
                env=full_env,
                stdout=out,
                stderr=err,
                stdin=subprocess.DEVNULL,
                creationflags=creationflags,
                **popen_kwargs,
            )
        except (OSError, ValueError) as exc:
            return AgentResult(None, False, time.time() - started, None, f"spawn failed: {exc}")
        timed_out = False
        try:
            proc.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            timed_out = True
            kill_tree(proc)
        rc = proc.returncode
    return AgentResult(rc, timed_out, time.time() - started, proc.pid)


def process_alive(pid: int) -> bool:
    """Best-effort liveness check used by the tests."""
    if IS_WINDOWS:
        res = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, check=False
        )
        return str(pid) in res.stdout
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True
