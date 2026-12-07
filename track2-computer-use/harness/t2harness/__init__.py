"""t2harness: Track 2 evaluation harness (map grader, task runner, crawlers)."""

from __future__ import annotations

from pathlib import Path

__version__ = "0.1.0"

# Repository-relative anchors. The package is installed editable from
# track2-computer-use/harness, so these resolve at import time without configuration.
HARNESS_DIR = Path(__file__).resolve().parent.parent
SCHEMAS_DIR = HARNESS_DIR / "schemas"
TRACK2_DIR = HARNESS_DIR.parent
TASKS_DIR = TRACK2_DIR / "tasks"
AGENTS_DIR = TRACK2_DIR / "agents"
ANSWER_KEY_DIR = TRACK2_DIR / "answer-key"
PRACTICE_APP_DIR = TRACK2_DIR / "practice-app"
PRACTICE_BASE_SNAPSHOT = PRACTICE_APP_DIR / "meridian" / "data" / "snapshots" / "base.sqlite"
