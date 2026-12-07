"""Snapshot save/restore hash equality, control-plane contract, seed determinism (manifest hashes)."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
from importlib.metadata import version as pkg_version
from pathlib import Path

import pytest

from meridian import db
from meridian.config import PACKAGE_DIR
from meridian.seed.generate import generate, table_hashes

from .conftest import Client, q1, sql

MANIFEST = PACKAGE_DIR / "data" / "snapshots" / "seed_manifest.json"


def _hashes(path: Path) -> dict[str, str]:
    conn = sqlite3.connect(str(path))
    try:
        return table_hashes(conn)[1]
    finally:
        conn.close()


def test_snapshot_save_restore_roundtrip(app, control):
    live = db.live_path(app)
    base_h = _hashes(live)
    sql(app, "UPDATE customers SET name = 'Changed Co' WHERE id = 1")
    assert _hashes(live) != base_h
    r = control.post("/control/snapshot/mid")
    assert r.status_code == 200 and r.get_json()["ok"]
    assert "mid" in control.get("/control/snapshots").get_json()["snapshots"]
    r = control.post("/control/restore/base")
    assert r.get_json()["ok"] and r.get_json()["ms"] < 5000
    h = _hashes(live)
    h.pop("app_settings")  # session_epoch is bumped on restore (exempt from invariants)
    b = dict(base_h)
    b.pop("app_settings")
    assert h == b
    assert q1(app, "SELECT name FROM customers WHERE id=1")[0] == "Ashford Fabrication LLC"
    r = control.post("/control/restore/mid")
    assert r.get_json()["restored"] == "mid"
    assert q1(app, "SELECT name FROM customers WHERE id=1")[0] == "Changed Co"
    control.post("/control/reset")
    assert control.post("/control/restore/nope").status_code == 404
    assert control.post("/control/snapshot/../x").status_code in (400, 404)


def test_control_health_sql_and_dbpath(app, control):
    h = control.get("/control/health").get_json()
    assert (
        h["ok"]
        and h["sim_profile"] == "none"
        and h["hints"] is True
        and h["db_path"].endswith("live.sqlite")
    )
    assert control.get("/control/db-path").get_json()["db_path"] == h["db_path"]
    r = control.post(
        "/control/sql",
        json={
            "statements": [
                "UPDATE customers SET credit_limit = 1 WHERE id IN (1,2)",
                "UPDATE parts SET on_hand_qty = 5 WHERE id = 6",
            ]
        },
    )
    assert r.get_json() == {"ok": True, "rows_affected": [2, 1]}
    assert q1(app, "SELECT credit_limit FROM customers WHERE id=1")[0] == 1
    r = control.post(
        "/control/sql", json={"statements": ["UPDATE customers SET name = NULL WHERE id = 1"]}
    )
    assert r.status_code == 400 and not r.get_json()["ok"]
    assert control.post("/control/sql", json={"statements": "x"}).status_code == 400
    control.post("/control/reset")


def test_control_plane_not_on_app_port(admin):
    assert admin.get("/control/health").status_code == 404
    assert admin.c.post("/control/reset").status_code == 404


def test_restore_under_concurrent_requests(app, control):
    """Requests hold the shared lock; restore takes the writer lock; nothing corrupts."""
    import threading

    stop = threading.Event()
    errors: list[str] = []

    def hammer():
        c = Client(app, "viewer")
        while not stop.is_set():
            r = c.get("/customers")
            if r.status_code not in (200, 302):
                errors.append(str(r.status_code))
            if r.status_code == 302:
                c = Client(app, "viewer")

    threads = [threading.Thread(target=hammer, daemon=True) for _ in range(3)]
    for t in threads:
        t.start()
    for _ in range(5):
        r = control.post("/control/reset")
        assert r.get_json()["ok"]
    stop.set()
    for t in threads:
        t.join(timeout=10)
    assert not errors
    conn = sqlite3.connect(str(db.live_path(app)))
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    conn.close()


def test_seed_manifest_hashes_match_committed():
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert manifest["seed"] == 4242
    if manifest.get("faker_version") != pkg_version("faker"):
        pytest.skip(
            f"Faker {pkg_version('faker')} installed; manifest generated with {manifest.get('faker_version')}"
        )
    with tempfile.TemporaryDirectory() as d:
        fresh = generate(Path(d))
    assert fresh["sha256"] == manifest["sha256"]
    assert fresh["counts"] == manifest["counts"]
    committed = _hashes(PACKAGE_DIR / "data" / "snapshots" / "base.sqlite")
    assert committed == manifest["sha256"]


def test_seed_is_deterministic_across_runs():
    with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
        a = generate(Path(d1))
        b = generate(Path(d2))
    assert a["sha256"] == b["sha256"]
    assert (
        hashlib.sha256(json.dumps(a["counts"], sort_keys=True).encode()).hexdigest()
        == hashlib.sha256(json.dumps(b["counts"], sort_keys=True).encode()).hexdigest()
    )


def test_seed_fixtures_and_sizes():
    conn = sqlite3.connect(str(PACKAGE_DIR / "data" / "snapshots" / "base.sqlite"))
    conn.row_factory = sqlite3.Row
    q = lambda s, p=(): conn.execute(s, p).fetchone()  # noqa: E731
    assert q("SELECT COUNT(*) FROM customers")[0] == 60
    assert q("SELECT COUNT(*) FROM parts")[0] == 200
    assert q("SELECT COUNT(*) FROM orders")[0] == 300
    assert q("SELECT COUNT(*) FROM service_tickets")[0] == 80
    assert 850 <= q("SELECT COUNT(*) FROM order_lines")[0] <= 1000
    assert q("SELECT name, status, hold_reason FROM customers WHERE id=3")[:] == (
        "Coldbrook Refining Services",
        "On Hold",
        "Past due invoices",
    )
    assert q("SELECT label FROM addresses WHERE customer_id=1 AND is_default=0")[0] == "North Yard"
    assert q("SELECT first_name, last_name, is_primary FROM contacts WHERE id=13")[:] == (
        "Lee",
        "Ashford",
        0,
    )
    assert (
        q("SELECT email FROM contacts WHERE id=1")[0] == "dana.whitcomb@ashford-fabrication.example"
    )
    assert q("SELECT superseded_by_part_id FROM parts WHERE id=10")[0] == 1
    assert q("SELECT status, po_number FROM orders WHERE id=9")[:] == ("Approved", "PO-77821")
    assert q("SELECT status, void_reason FROM invoices WHERE id=4")[:] == ("Void", "Duplicate")
    assert q("SELECT amount, method FROM payments WHERE invoice_id=2")[:] == (1000.0, "ACH")
    assert q("SELECT qty_shipped FROM order_lines WHERE order_id=5 AND line_no=1")[0] == 40
    assert q("SELECT part_id, qty FROM ticket_parts WHERE ticket_id=5")[:] == (6, 1)
    assert q("SELECT value FROM app_settings WHERE key='business_date'")[0] == "2026-09-01"
    for table in ("customers", "orders", "shipments", "invoices", "service_tickets", "parts"):
        for row in conn.execute(f"SELECT status, COUNT(*) AS n FROM {table} GROUP BY status"):
            assert row["n"] >= 3, (table, row["status"], row["n"])
    assert q("SELECT COUNT(*) FROM contacts WHERE email NOT LIKE '%.example'")[0] == 0
    conn.close()


def test_cli_seed_and_init(tmp_path):
    from typer.testing import CliRunner

    from meridian.cli import app as cli

    runner = CliRunner()
    out = tmp_path / "snaps"
    r = runner.invoke(cli, ["seed", "--out", str(out)])
    assert r.exit_code == 0, r.output
    assert (out / "base.sqlite").exists() and (out / "seed_manifest.json").exists()
    data = tmp_path / "data"
    r = runner.invoke(cli, ["init", "--data-dir", str(data)])
    assert r.exit_code == 0, r.output
    assert (data / "live.sqlite").exists() and (data / "snapshots" / "base.sqlite").exists()
    r = runner.invoke(cli, ["snapshot", "list", "--data-dir", str(data)])
    assert "base" in r.output
    r = runner.invoke(cli, ["snapshot", "save", "s1", "--data-dir", str(data)])
    assert r.exit_code == 0
    r = runner.invoke(cli, ["reset", "--data-dir", str(data)])
    assert r.exit_code == 0 and "reset to base" in r.output
    r = runner.invoke(cli, ["sim", "state", "--profile", "P1-cosmetic"])
    assert r.exit_code == 0 and "state_hash" in r.output
    r = runner.invoke(cli, ["sim", "catalog"])
    assert "rename_labels" in r.output and "NOT IMPLEMENTED" in r.output
