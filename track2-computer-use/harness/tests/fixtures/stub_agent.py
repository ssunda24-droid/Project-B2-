"""Test-only agent that fakes a UI outcome by editing the live SQLite file directly.

Real agents must never touch the database (30-task-spec.md section 4); this one exists purely
so the runner can be tested without the app. Behaviour is chosen with ``STUB_AGENT_MODE``:

* ``correct``     execute the SQL statements in ``STUB_AGENT_SQL`` (JSON list) on ``STUB_DB_PATH``
* ``collateral``  same, then also modify an unrelated table (invariant violation)
* ``noop``        do nothing
* ``sleep``       spawn a grandchild that sleeps, then sleep (for the timeout / kill-tree test)
* ``crash``       exit non-zero after doing the correct edit (exit code must be ignored)

It always writes ``agent_report.json`` unless ``STUB_AGENT_NO_REPORT`` is set.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path


def main() -> int:
    task_file = os.environ["T2_TASK_FILE"]
    run_dir = Path(os.environ["T2_RUN_DIR"])
    task = json.loads(Path(task_file).read_text(encoding="utf-8"))
    mode = os.environ.get("STUB_AGENT_MODE", "noop")
    db = os.environ.get("STUB_DB_PATH")
    statements = json.loads(os.environ.get("STUB_AGENT_SQL", "[]"))
    print(f"stub agent: task={task['task_id']} mode={mode} user={os.environ.get('T2_USERNAME')}")

    if mode == "sleep":
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
        (run_dir / "child.pid").write_text(str(child.pid), encoding="utf-8")
        (run_dir / "self.pid").write_text(str(os.getpid()), encoding="utf-8")
        time.sleep(600)
        return 0

    if mode in ("correct", "collateral", "crash") and db:
        conn = sqlite3.connect(db)
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            for s in statements:
                conn.execute(s)
            if mode == "collateral":
                conn.execute("UPDATE parts SET reorder_point = reorder_point + 1 WHERE id = 3")
            conn.commit()
        finally:
            conn.close()

    if not os.environ.get("STUB_AGENT_NO_REPORT"):
        report = {
            "actions": 5,
            "llm_calls": 0,
            "llm_steps": 0,
            "scripted_steps": 5,
            "model": "stub",
            "cost_usd": 0.0,
            "notes": f"mode={mode}",
        }
        (run_dir / "agent_report.json").write_text(json.dumps(report), encoding="utf-8")
    if mode == "crash":
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
