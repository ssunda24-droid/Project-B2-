"""Locate a base snapshot for grading/linting without a running app.

Order of preference: an explicit path, the practice app's committed
``practice-app/meridian/data/snapshots/base.sqlite``, else a synthetic database built from
``schema.sql`` and the SPEC section 4 fixture rows by ``harness/tests/fixtures/make_base_db.py``
(cached under the system temp directory; rebuilt when the generator changes).
"""

from __future__ import annotations

import importlib.util
import os
import tempfile
from pathlib import Path

from t2harness import HARNESS_DIR, PRACTICE_BASE_SNAPSHOT

GENERATOR = HARNESS_DIR / "tests" / "fixtures" / "make_base_db.py"


def build_synthetic_base(dest: Path) -> Path:
    spec = importlib.util.spec_from_file_location("t2_make_base_db", GENERATOR)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {GENERATOR}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return Path(mod.build(dest))


def locate_base_db(
    explicit: str | os.PathLike[str] | None = None, *, allow_synthetic: bool = True
) -> tuple[Path, str]:
    """Return (path, source) where source is 'explicit' | 'practice-app' | 'synthetic'."""
    if explicit:
        p = Path(explicit)
        if not p.exists():
            raise FileNotFoundError(f"base database not found: {p}")
        return p, "explicit"
    if PRACTICE_BASE_SNAPSHOT.exists():
        return PRACTICE_BASE_SNAPSHOT, "practice-app"
    if not allow_synthetic:
        raise FileNotFoundError("no base snapshot available (pass --db)")
    cache = Path(tempfile.gettempdir()) / "t2harness" / "synthetic-base.sqlite"
    if not cache.exists() or cache.stat().st_mtime < GENERATOR.stat().st_mtime:
        cache.parent.mkdir(parents=True, exist_ok=True)
        build_synthetic_base(cache)
    return cache, "synthetic"
