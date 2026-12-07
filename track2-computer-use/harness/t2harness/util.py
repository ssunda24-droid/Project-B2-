"""Small shared helpers: LF-only file writing, JSON, sqlite copies, statistics."""

from __future__ import annotations

import json
import math
import os
import sqlite3
from pathlib import Path
from typing import Any


def write_text(path: str | os.PathLike[str], text: str) -> None:
    """Write UTF-8 text with LF line endings regardless of platform."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def write_json(path: str | os.PathLike[str], doc: Any, *, indent: int | None = 2) -> None:
    text = json.dumps(doc, indent=indent, ensure_ascii=False, sort_keys=False)
    write_text(path, text + "\n")


def read_json(path: str | os.PathLike[str]) -> Any:
    with Path(path).open("r", encoding="utf-8") as fh:
        return json.load(fh)


def copy_sqlite(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> Path:
    """Copy a SQLite database consistently using the online backup API.

    Safer than a file copy while the app holds the file open; also normalises journal state.
    """
    dst_p = Path(dst)
    dst_p.parent.mkdir(parents=True, exist_ok=True)
    if dst_p.exists():
        dst_p.unlink()
    src_conn = sqlite3.connect(f"file:{Path(src).as_posix()}?mode=ro", uri=True, timeout=30)
    try:
        dst_conn = sqlite3.connect(str(dst_p))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
    finally:
        src_conn.close()
    return dst_p


def open_ro(path: str | os.PathLike[str]) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def wilson_interval(passes: int, n: int, z: float = 1.959964) -> tuple[float, float]:
    """Wilson score interval for a binomial proportion (95 % by default)."""
    if n <= 0:
        return (0.0, 0.0)
    p = passes / n
    denom = 1 + z * z / n
    centre = p + z * z / (2 * n)
    margin = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    low = (centre - margin) / denom
    high = (centre + margin) / denom
    return (max(0.0, low), min(1.0, high))


def safe_div(num: float, den: float, *, zero: float | None = None) -> float | None:
    """num/den, or ``zero`` when den == 0 (None marks 'undefined')."""
    if den == 0:
        return zero
    return num / den


def round_money(x: float) -> float:
    """Round half away from zero to 2 decimals, matching the app's money rule."""
    from decimal import ROUND_HALF_UP, Decimal

    return float(Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
