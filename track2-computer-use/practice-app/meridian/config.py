"""Configuration for the Meridian Parts Desk app.

Everything is overridable through ``create_app(config={...})`` or the ``MERIDIAN_*``
environment variables listed in SPEC-practice-app.md §1.
"""

from __future__ import annotations

import os
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
DEFAULT_DATA_DIR = PACKAGE_DIR / "data"
VERSION = "1.0.0"
APP_NAME = "Meridian Parts Desk"

ROLES = ["admin", "sales", "sales_mgr", "warehouse", "service", "viewer"]


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def build_config(overrides: dict | None = None) -> dict:
    """Return the effective config dict: defaults < environment < explicit overrides."""
    cfg = {
        "DATA_DIR": str(Path(os.environ.get("MERIDIAN_DATA_DIR") or DEFAULT_DATA_DIR)),
        "MAP_HINTS": _truthy(os.environ.get("MERIDIAN_MAP_HINTS")),
        "MAP_COLLECT": False,
        "SIM_PROFILE": os.environ.get("MERIDIAN_SIM_PROFILE") or None,
        "SECRET_KEY": os.environ.get("MERIDIAN_SECRET_KEY") or "meridian-dev-key-not-secret",
        "TESTING": False,
        "SESSION_COOKIE_NAME": "meridian_session",
        "SESSION_COOKIE_HTTPONLY": True,
        "SESSION_COOKIE_SAMESITE": "Lax",
        "MAX_CONTENT_LENGTH": 2 * 1024 * 1024,
        "TEMPLATES_AUTO_RELOAD": False,
        "PBKDF2_ITERATIONS": 100_000,
    }
    if overrides:
        cfg.update(overrides)
    return cfg
