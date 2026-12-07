import sqlite3

from t2harness.dbdiff import diff_databases, diffs_to_dict
from t2harness.taskrunner.invariants import check_invariants
from t2harness.util import copy_sqlite


def _edit(db, sql, params=()):
    conn = sqlite3.connect(str(db))
    try:
        conn.execute(sql, params)
        conn.commit()
    finally:
        conn.close()


def test_identical_databases_have_no_diff(base_db, tmp_path):
    after = copy_sqlite(base_db, tmp_path / "after.sqlite")
    assert diff_databases(base_db, after) == []
    assert check_invariants(base_db, after, []) == []


def test_one_row_change_detected(base_db, tmp_path):
    after = copy_sqlite(base_db, tmp_path / "after.sqlite")
    _edit(after, "UPDATE customers SET credit_limit = 99999 WHERE id = 5")
    diffs = diff_databases(base_db, after)
    assert [d.table for d in diffs] == ["customers"]
    assert diffs[0].count == 1
    ch = diffs[0].changed[0]
    assert ch["pk"] == {"id": 5} and ch["columns"] == ["credit_limit"]
    assert ch["before"]["credit_limit"] == 60000.0 and ch["after"]["credit_limit"] == 99999.0
    doc = diffs_to_dict(diffs)
    assert doc["row_changes"] == 1 and doc["tables_changed"] == ["customers"]


def test_added_and_deleted_rows(base_db, tmp_path):
    after = copy_sqlite(base_db, tmp_path / "after.sqlite")
    _edit(after, "DELETE FROM ticket_parts WHERE id = 1")
    _edit(
        after,
        "INSERT INTO ticket_notes (ticket_id, author_id, body, created_at) VALUES (1, 2, 'x', '2026-09-07 00:00:00')",
    )
    diffs = {d.table: d for d in diff_databases(base_db, after)}
    assert set(diffs) == {"ticket_notes", "ticket_parts"}
    assert len(diffs["ticket_notes"].added) == 1 and len(diffs["ticket_parts"].deleted) == 1


def test_exemptions(base_db, tmp_path):
    after = copy_sqlite(base_db, tmp_path / "after.sqlite")
    _edit(
        after,
        "INSERT INTO audit_log (at, user_id, entity, action) VALUES ('2026-09-07 00:00:00', 1, 'session', 'login')",
    )
    _edit(after, "UPDATE users SET last_login_at = '2026-09-07 00:00:00' WHERE id = 1")
    _edit(after, "UPDATE app_settings SET value = '7' WHERE key = 'session_epoch'")
    assert diff_databases(base_db, after) == []
    assert check_invariants(base_db, after, []) == []
    # but a real settings change is caught
    _edit(after, "UPDATE app_settings SET value = '10' WHERE key = 'rows_per_page'")
    viol = check_invariants(base_db, after, [])
    assert len(viol) == 1 and viol[0].startswith("app_settings")
    assert check_invariants(base_db, after, ["app_settings"]) == []


def test_touches_scopes_invariants(base_db, tmp_path):
    after = copy_sqlite(base_db, tmp_path / "after.sqlite")
    _edit(after, "UPDATE parts SET on_hand_qty = 12 WHERE id = 6")
    _edit(after, "UPDATE orders SET notes = 'oops' WHERE id = 1")
    viol = check_invariants(base_db, after, ["parts"])
    assert len(viol) == 1 and viol[0].startswith("orders:") and "notes" in viol[0]
    assert check_invariants(base_db, after, ["parts", "orders"]) == []
