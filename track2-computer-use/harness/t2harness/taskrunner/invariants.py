"""'No collateral change' invariants: every table not in ``touches`` must equal the baseline.

Exemptions (30-task-spec.md section 1): ``audit_log`` (whole table), ``users.last_login_at``
(column), ``app_settings.session_epoch`` (row).
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from t2harness.dbdiff import (
    DEFAULT_EXEMPT_COLUMNS,
    DEFAULT_EXEMPT_ROWS,
    DEFAULT_EXEMPT_TABLES,
    TableDiff,
    diff_databases,
    list_tables,
)


def _connect_ro(db: sqlite3.Connection | str | Path) -> tuple[sqlite3.Connection, bool]:
    if isinstance(db, sqlite3.Connection):
        return db, False
    return sqlite3.connect(f"file:{Path(db).as_posix()}?mode=ro", uri=True), True


def check_invariants(
    baseline: sqlite3.Connection | str | Path,
    after: sqlite3.Connection | str | Path,
    touches: list[str],
    *,
    max_examples: int = 3,
) -> list[str]:
    """Return human-readable violation strings (empty when the invariants hold)."""
    b_conn, own_b = _connect_ro(baseline)
    a_conn, own_a = _connect_ro(after)
    try:
        touched = set(touches)
        tables = [t for t in list_tables(b_conn) if t not in touched]
        diffs = diff_databases(
            b_conn,
            a_conn,
            tables=tables,
            exempt_tables=DEFAULT_EXEMPT_TABLES,
            exempt_columns=DEFAULT_EXEMPT_COLUMNS,
            exempt_rows=DEFAULT_EXEMPT_ROWS,
        )
    finally:
        if own_b:
            b_conn.close()
        if own_a:
            a_conn.close()
    return [describe(d, max_examples) for d in diffs]


def describe(d: TableDiff, max_examples: int = 3) -> str:
    bits = [d.summary()]
    examples: list[str] = []
    for r in d.added[:max_examples]:
        examples.append(f"added {_pk(r)}")
    for r in d.deleted[:max_examples]:
        examples.append(f"deleted {_pk(r)}")
    for ch in d.changed[:max_examples]:
        examples.append(f"changed {ch['pk']} {ch['before']} -> {ch['after']}")
    if examples:
        bits.append("; ".join(examples))
    return " | ".join(bits)


def _pk(row: dict) -> str:
    for k in ("id", "key", "rowid"):
        if k in row:
            return f"{k}={row[k]!r}"
    return repr(row)[:80]
