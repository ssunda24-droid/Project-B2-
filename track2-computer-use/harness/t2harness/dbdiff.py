"""Row-level diff between two SQLite databases with the same schema.

Used by the runner's "no collateral change" invariants and by ``t2 map audit``
(exploration side effects). The comparison is per table, keyed by primary key:

* rows present only in ``before`` are ``deleted``;
* rows present only in ``after`` are ``added``;
* rows present in both with any non-exempt column differing are ``changed``.

Exemptions (SPEC-practice-app / 30-task-spec): whole tables (``audit_log``), single columns
(``users.last_login_at``) and single rows (``app_settings`` key ``session_epoch``).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_EXEMPT_TABLES: frozenset[str] = frozenset({"audit_log"})
DEFAULT_EXEMPT_COLUMNS: dict[str, frozenset[str]] = {"users": frozenset({"last_login_at"})}
# table -> (column, value) rows to ignore entirely
DEFAULT_EXEMPT_ROWS: dict[str, tuple[str, Any]] = {"app_settings": ("key", "session_epoch")}


@dataclass
class TableDiff:
    table: str
    added: list[dict[str, Any]] = field(default_factory=list)
    deleted: list[dict[str, Any]] = field(default_factory=list)
    changed: list[dict[str, Any]] = field(default_factory=list)  # {pk, before, after, columns}

    @property
    def count(self) -> int:
        return len(self.added) + len(self.deleted) + len(self.changed)

    def summary(self) -> str:
        parts = []
        if self.added:
            parts.append(f"{len(self.added)} added")
        if self.deleted:
            parts.append(f"{len(self.deleted)} deleted")
        if self.changed:
            cols = sorted({c for ch in self.changed for c in ch["columns"]})
            parts.append(f"{len(self.changed)} changed ({', '.join(cols)})")
        return f"{self.table}: " + ", ".join(parts)


def list_tables(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    return [r[0] for r in rows]


def table_columns(conn: sqlite3.Connection, table: str) -> list[tuple[str, bool]]:
    """[(column, is_pk)] in declared order."""
    rows = conn.execute(f'PRAGMA table_info("{table}")').fetchall()
    return [(r[1], bool(r[5])) for r in rows]


def _rows_by_key(
    conn: sqlite3.Connection, table: str, columns: list[str], pk_cols: list[str], exempt_row
) -> dict[tuple, dict[str, Any]]:
    quoted = ", ".join(f'"{c}"' for c in columns)
    sql = f'SELECT {quoted} FROM "{table}"'
    out: dict[tuple, dict[str, Any]] = {}
    for row in conn.execute(sql):
        rec = dict(zip(columns, row, strict=True))
        if exempt_row is not None and rec.get(exempt_row[0]) == exempt_row[1]:
            continue
        key = tuple(rec[c] for c in pk_cols)
        out[key] = rec
    return out


def diff_databases(
    before: sqlite3.Connection | str | Path,
    after: sqlite3.Connection | str | Path,
    *,
    tables: list[str] | None = None,
    exempt_tables: frozenset[str] | set[str] = DEFAULT_EXEMPT_TABLES,
    exempt_columns: dict[str, frozenset[str]] | None = None,
    exempt_rows: dict[str, tuple[str, Any]] | None = None,
) -> list[TableDiff]:
    """Diff every table (or ``tables``) and return only the tables with differences."""
    exempt_columns = DEFAULT_EXEMPT_COLUMNS if exempt_columns is None else exempt_columns
    exempt_rows = DEFAULT_EXEMPT_ROWS if exempt_rows is None else exempt_rows
    own_before = own_after = False
    if not isinstance(before, sqlite3.Connection):
        before = sqlite3.connect(f"file:{Path(before).as_posix()}?mode=ro", uri=True)
        own_before = True
    if not isinstance(after, sqlite3.Connection):
        after = sqlite3.connect(f"file:{Path(after).as_posix()}?mode=ro", uri=True)
        own_after = True
    try:
        names = tables if tables is not None else list_tables(before)
        after_names = set(list_tables(after))
        diffs: list[TableDiff] = []
        for table in names:
            if table in exempt_tables:
                continue
            td = TableDiff(table)
            if table not in after_names:
                td.deleted.append({"_table_missing": True})
                diffs.append(td)
                continue
            cols_info = table_columns(before, table)
            skip = exempt_columns.get(table, frozenset())
            columns = [c for c, _ in cols_info if c not in skip]
            pk_cols = [c for c, pk in cols_info if pk] or ["rowid"]
            if pk_cols == ["rowid"]:
                columns = ["rowid", *columns]
            ex_row = exempt_rows.get(table)
            b = _rows_by_key(before, table, columns, pk_cols, ex_row)
            a = _rows_by_key(after, table, columns, pk_cols, ex_row)
            for key in sorted(set(b) - set(a), key=repr):
                td.deleted.append(b[key])
            for key in sorted(set(a) - set(b), key=repr):
                td.added.append(a[key])
            for key in sorted(set(a) & set(b), key=repr):
                if a[key] != b[key]:
                    changed_cols = [c for c in columns if a[key][c] != b[key][c]]
                    td.changed.append(
                        {
                            "pk": dict(zip(pk_cols, key, strict=True)),
                            "columns": changed_cols,
                            "before": {c: b[key][c] for c in changed_cols},
                            "after": {c: a[key][c] for c in changed_cols},
                        }
                    )
            if td.count:
                diffs.append(td)
        return diffs
    finally:
        if own_before:
            before.close()
        if own_after:
            after.close()


def diffs_to_dict(diffs: list[TableDiff]) -> dict[str, Any]:
    return {
        "tables_changed": [d.table for d in diffs],
        "row_changes": sum(d.count for d in diffs),
        "tables": {
            d.table: {"added": d.added, "deleted": d.deleted, "changed": d.changed} for d in diffs
        },
    }
