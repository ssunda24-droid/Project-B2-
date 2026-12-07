"""SQLite access: per-request connections, snapshots, restore under the global lock.

The database contract is ``schema.sql``.  ``journal_mode=DELETE`` so a snapshot is one file.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path

from flask import current_app, g

from .config import PACKAGE_DIR

SCHEMA_PATH = PACKAGE_DIR / "schema.sql"


# ---------------------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------------------
def data_dir(app=None) -> Path:
    app = app or current_app
    return Path(app.config["DATA_DIR"])


def live_path(app=None) -> Path:
    return data_dir(app) / "live.sqlite"


def snapshots_dir(app=None) -> Path:
    return data_dir(app) / "snapshots"


def snapshot_path(name: str, app=None) -> Path:
    if not name or any(c in name for c in "/\\") or name.startswith("."):
        raise ValueError("invalid snapshot name")
    return snapshots_dir(app) / f"{name}.sqlite"


def packaged_base() -> Path:
    return PACKAGE_DIR / "data" / "snapshots" / "base.sqlite"


# ---------------------------------------------------------------------------------------
# Connections
# ---------------------------------------------------------------------------------------
def connect(path: Path | str, *, row_factory: bool = True) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=10, isolation_level="DEFERRED")
    if row_factory:
        conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = DELETE")
    return conn


def get_db() -> sqlite3.Connection:
    """Per-request connection (opened lazily, committed/closed at teardown)."""
    if "db" not in g:
        g.db = connect(live_path())
    return g.db


def close_db(exc=None) -> None:
    conn = g.pop("db", None)
    if conn is not None:
        try:
            if exc is None and not getattr(g, "db_rollback", False):
                conn.commit()
            else:
                conn.rollback()
        finally:
            conn.close()


def query(sql: str, params=()) -> list[sqlite3.Row]:
    return get_db().execute(sql, params).fetchall()


def one(sql: str, params=()) -> sqlite3.Row | None:
    return get_db().execute(sql, params).fetchone()


def scalar(sql: str, params=(), default=None):
    row = one(sql, params)
    if row is None:
        return default
    return row[0]


def execute(sql: str, params=()) -> sqlite3.Cursor:
    return get_db().execute(sql, params)


def insert(table: str, values: dict) -> int:
    cols = ", ".join(values.keys())
    marks = ", ".join("?" for _ in values)
    cur = get_db().execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", tuple(values.values()))
    return int(cur.lastrowid)


def update(table: str, row_id: int, values: dict) -> None:
    sets = ", ".join(f"{k} = ?" for k in values)
    get_db().execute(f"UPDATE {table} SET {sets} WHERE id = ?", (*values.values(), row_id))


# ---------------------------------------------------------------------------------------
# Time helpers
# ---------------------------------------------------------------------------------------
def now_ts() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")


def today_iso() -> str:
    """The app's notion of 'today' is the seeded business date, for reproducible defaults."""
    return setting("business_date", "2026-09-01")


# ---------------------------------------------------------------------------------------
# Settings, numbering, audit
# ---------------------------------------------------------------------------------------
def setting(key: str, default: str | None = None) -> str | None:
    row = one("SELECT value FROM app_settings WHERE key = ?", (key,))
    return row[0] if row else default


def set_setting(key: str, value: str) -> None:
    execute(
        "INSERT INTO app_settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def all_settings() -> dict[str, str]:
    return {r["key"]: r["value"] for r in query("SELECT key, value FROM app_settings")}


NUMBERING = {
    "customers": ("customer_no", "C-", 5),
    "orders": ("order_no", "SO-2026-", 5),
    "shipments": ("shipment_no", "SH-", 5),
    "invoices": ("invoice_no", "INV-2026-", 5),
    "service_tickets": ("ticket_no", "ST-", 5),
}


def next_number(table: str) -> str:
    """Next document number in sequence (C-1XXXX, SO-2026-NNNNN, ...)."""
    col, prefix, width = NUMBERING[table]
    row = one(
        f"SELECT {col} FROM {table} WHERE {col} LIKE ? ORDER BY CAST(substr({col}, ?) AS INTEGER) DESC LIMIT 1",
        (prefix + "%", len(prefix) + 1),
    )
    if row is None:
        n = 10000 if table == "customers" else 0
    else:
        n = int(row[0][len(prefix) :])
    return f"{prefix}{n + 1:0{width}d}"


def audit(entity: str, entity_id: int | None, action: str, details: dict | None = None) -> None:
    from .auth import current_user_id

    insert(
        "audit_log",
        {
            "at": now_ts(),
            "user_id": current_user_id(),
            "entity": entity,
            "entity_id": entity_id,
            "action": action,
            "details": json.dumps(details or {}, sort_keys=True),
        },
    )


# ---------------------------------------------------------------------------------------
# Snapshots (sqlite backup API) and restore under the writer lock
# ---------------------------------------------------------------------------------------
def init_data_dir(app, *, force: bool = False) -> Path:
    """Create data/ and copy the packaged base snapshot into live.sqlite."""
    snaps = snapshots_dir(app)
    snaps.mkdir(parents=True, exist_ok=True)
    base = snaps / "base.sqlite"
    if not base.exists():
        src = packaged_base()
        if not src.exists():
            raise FileNotFoundError(f"packaged base snapshot missing: {src} (run `meridian seed`)")
        shutil.copyfile(src, base)
        manifest = src.parent / "seed_manifest.json"
        if manifest.exists():
            shutil.copyfile(manifest, snaps / "seed_manifest.json")
    live = live_path(app)
    if force or not live.exists():
        shutil.copyfile(base, live)
    return live


def save_snapshot(app, name: str) -> Path:
    state = app.extensions["meridian"]
    dest = snapshot_path(name, app)
    with state.lock.write():
        src = sqlite3.connect(str(live_path(app)))
        try:
            if dest.exists():
                dest.unlink()
            dst = sqlite3.connect(str(dest))
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()
    return dest


def restore_snapshot(app, name: str) -> float:
    """Restore ``snapshots/<name>.sqlite`` into live.sqlite; bump session_epoch; clear tokens.

    Returns elapsed milliseconds. Takes the writer lock so no request is mid-flight.
    """
    state = app.extensions["meridian"]
    src_path = snapshot_path(name, app)
    if not src_path.exists():
        raise FileNotFoundError(name)
    started = time.perf_counter()
    with state.lock.write():
        live = live_path(app)
        old_epoch = 0
        if live.exists():
            c = sqlite3.connect(str(live))
            try:
                row = c.execute(
                    "SELECT value FROM app_settings WHERE key='session_epoch'"
                ).fetchone()
                old_epoch = int(row[0]) if row else 0
            except sqlite3.Error:
                old_epoch = 0
            finally:
                c.close()
        src = sqlite3.connect(str(src_path))
        dst = sqlite3.connect(str(live))
        try:
            src.backup(dst)
            row = dst.execute("SELECT value FROM app_settings WHERE key='session_epoch'").fetchone()
            snap_epoch = int(row[0]) if row else 0
            new_epoch = max(old_epoch, snap_epoch) + 1
            dst.execute(
                "UPDATE app_settings SET value = ? WHERE key = 'session_epoch'", (str(new_epoch),)
            )
            dst.commit()
        finally:
            dst.close()
            src.close()
        state.clear_transient()
    return (time.perf_counter() - started) * 1000.0


def list_snapshots(app) -> list[str]:
    d = snapshots_dir(app)
    if not d.exists():
        return []
    names = sorted(p.stem for p in d.glob("*.sqlite"))
    if "base" in names:
        names.remove("base")
        names.insert(0, "base")
    return names


def run_control_sql(app, statements: list[str]) -> list[int]:
    """Execute statements in one transaction under the writer lock (control plane)."""
    state = app.extensions["meridian"]
    affected: list[int] = []
    with state.lock.write():
        conn = sqlite3.connect(str(live_path(app)))
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            for stmt in statements:
                cur = conn.execute(stmt)
                affected.append(cur.rowcount if cur.rowcount is not None else -1)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    return affected


def create_empty_db(path: Path) -> None:
    if path.exists():
        path.unlink()
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("PRAGMA journal_mode = DELETE")
        conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        conn.commit()
    finally:
        conn.close()


def table_names(conn: sqlite3.Connection) -> list[str]:
    return [
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    ]
