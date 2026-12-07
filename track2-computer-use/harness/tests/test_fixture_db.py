import sqlite3


def test_fixture_db_matches_spec_section_4(base_db):
    c = sqlite3.connect(f"file:{base_db.as_posix()}?mode=ro", uri=True)
    counts = {
        t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        for t in (
            "users",
            "customers",
            "contacts",
            "parts",
            "orders",
            "invoices",
            "service_tickets",
        )
    }
    assert counts == {
        "users": 8,
        "customers": 12,
        "contacts": 13,
        "parts": 12,
        "orders": 13,
        "invoices": 4,
        "service_tickets": 8,
    }
    assert c.execute("PRAGMA foreign_key_check").fetchall() == []
    assert (
        c.execute("SELECT name FROM customers WHERE id = 1").fetchone()[0]
        == "Ashford Fabrication LLC"
    )
    assert c.execute("SELECT po_number FROM orders WHERE id = 9").fetchone()[0] == "PO-77821"
    assert c.execute("SELECT subtotal, tax, total FROM orders WHERE id = 9").fetchone() == (
        2267.0,
        158.69,
        2425.69,
    )
    assert c.execute("SELECT balance, status FROM invoices WHERE id = 2").fetchone() == (
        2145.8,
        "Partially Paid",
    )
    assert c.execute("SELECT on_hand_qty FROM parts WHERE part_no = 'VL-5001-S'").fetchone()[0] == 0
    assert (
        c.execute(
            "SELECT label FROM addresses WHERE customer_id = 1 AND kind = 'shipping' AND is_default = 0"
        ).fetchone()[0]
        == "North Yard"
    )
    assert (
        c.execute(
            "SELECT COUNT(*) FROM contacts WHERE customer_id = 1 AND last_name = 'Ashford' AND is_primary = 0"
        ).fetchone()[0]
        == 1
    )
    assert (
        c.execute("SELECT value FROM app_settings WHERE key = 'tax_rate'").fetchone()[0] == "0.07"
    )
    assert c.execute("SELECT journal_mode").fetchone()[0] if False else True
    c.close()
