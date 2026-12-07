"""Order wizard (writes nothing until step 3), idle timeout, session_epoch invalidation."""

from __future__ import annotations

from meridian import auth

from .conftest import Client, page_of, q1, scrape_tokens


def test_wizard_writes_nothing_until_confirm(app, reset):
    sales = Client(app, "sales")
    n_orders = q1(app, "SELECT COUNT(*) FROM orders")[0]
    n_lines = q1(app, "SELECT COUNT(*) FROM order_lines")[0]
    r = sales.get("/orders/new/step1")
    assert page_of(r) == "orders.wizard.step1[customer=unselected]"
    assert "Order in progress" in r.get_data(as_text=True)  # banner appears once a draft exists
    r = sales.post("/orders/new/step1", {"_reload": "1", "customer_id": "1"})
    assert r.status_code == 200 and page_of(r) == "orders.wizard.step1[customer=selected]"
    assert "North Yard" in r.get_data(as_text=True)
    r = sales.post("/orders/new/step1", {"_action": "next", "customer_id": "1"})
    assert page_of(r) == "orders.wizard.step1[customer=selected,validation=error]"
    r = sales.post(
        "/orders/new/step1",
        {"_action": "next", "customer_id": "1", "contact_id": "13", "ship_to_address_id": "3"},
    )
    assert r.status_code == 302 and r.headers["Location"].endswith("/orders/new/step2")
    r = sales.get("/orders/new/step2")
    assert page_of(r) == "orders.wizard.step2[lines=0]"
    r = sales.post("/orders/new/step2", {"_action": "next"})
    assert page_of(r) == "orders.wizard.step2[lines=0,validation=error]"
    r = sales.post("/orders/new/step2", {"_action": "add", "part_id": "3", "qty": "4"})
    assert page_of(r) == "orders.wizard.step2[lines=>0]"
    r = sales.post("/orders/new/step2", {"_action": "add", "part_id": "1", "qty": "2"})
    r = sales.post("/orders/new/step2", {"_action": "remove", "line_idx": "1"})
    assert page_of(r) == "orders.wizard.step2[lines=>0]"
    r = sales.post("/orders/new/step2", {"_action": "next"})
    assert r.status_code == 302
    r = sales.get("/orders/new/step3")
    assert page_of(r) == "orders.wizard.step3"
    r = sales.post(
        "/orders/new/step3",
        {"_action": "confirm", "priority": "Rush", "requested_date": "13/45/2026"},
    )
    assert page_of(r) == "orders.wizard.step3[validation=error]"
    # nothing written so far
    assert q1(app, "SELECT COUNT(*) FROM orders")[0] == n_orders
    assert q1(app, "SELECT COUNT(*) FROM order_lines")[0] == n_lines
    # wizard token mismatch -> 400
    page = sales.get("/orders/new/step3")
    tokens = scrape_tokens(page.get_data(as_text=True))
    r = sales.c.post(
        "/orders/new/step3",
        data={
            "_action": "confirm",
            "priority": "Rush",
            "_csrf": tokens["_csrf"],
            "_ft": tokens["_ft"],
            "_wiz": "deadbeef",
        },
    )
    assert r.status_code == 400
    r = sales.post(
        "/orders/new/step3",
        {
            "_action": "confirm",
            "priority": "Rush",
            "po_number": "PO-1",
            "requested_date": "09/20/2026",
            "notes": "hi",
        },
    )
    assert r.status_code == 302 and "/created" in r.headers["Location"]
    o = q1(app, "SELECT * FROM orders ORDER BY id DESC LIMIT 1")
    assert o["order_no"] == "SO-2026-00301" and o["status"] == "Draft" and o["customer_id"] == 1
    assert (
        o["contact_id"] == 13
        and o["ship_to_address_id"] == 3
        and o["priority"] == "Rush"
        and o["requested_date"] == "2026-09-20"
    )
    lines = q1(
        app, "SELECT COUNT(*), SUM(line_total) FROM order_lines WHERE order_id=?", (o["id"],)
    )
    assert lines[0] == 1 and lines[1] == 4 * 38.5
    assert o["subtotal"] == 154.0 and o["tax"] == 10.78 and o["total"] == 164.78
    r = sales.get(r.headers["Location"])
    assert page_of(r) == "orders.created"
    assert "Order in progress" not in sales.get("/dashboard").get_data(as_text=True)
    assert (
        q1(
            app,
            "SELECT COUNT(*) FROM audit_log WHERE entity='order' AND action='create' AND entity_id=?",
            (o["id"],),
        )[0]
        == 1
    )


def test_wizard_discard(app, reset):
    sales = Client(app, "sales")
    sales.get("/orders/new/step1")
    assert "Order in progress" in sales.get("/dashboard").get_data(as_text=True)
    r = sales.post("/orders/new/discard", token_url="/dashboard")
    assert r.status_code == 302
    assert "Order in progress" not in sales.get("/dashboard").get_data(as_text=True)


def test_idle_timeout(app, monkeypatch):
    c = Client(app, "sales")
    assert c.get("/dashboard").status_code == 200
    now = auth.clock()
    monkeypatch.setattr(auth, "clock", lambda: now + 31 * 60)
    r = c.get("/dashboard")
    assert r.status_code == 302 and r.headers["Location"].endswith("/login?expired=1")
    monkeypatch.undo()
    assert c.get("/dashboard").status_code == 302  # session was cleared


def test_timeout_setting_is_live(app, reset, monkeypatch):
    admin = Client(app, "admin")
    r = admin.post(
        "/admin/settings",
        {
            "company_name": "Meridian Parts Desk",
            "tax_rate": "0.07",
            "session_timeout_min": "5",
            "business_date": "09/01/2026",
            "rows_per_page": "25",
            "banner_text": "",
        },
        token_url="/admin/settings",
    )
    assert r.status_code == 302 and r.headers["Location"].endswith("?saved=1")
    assert page_of(admin.get("/admin/settings?saved=1")) == "admin.settings[saved]"
    now = auth.clock()
    monkeypatch.setattr(auth, "clock", lambda: now + 6 * 60)
    assert admin.get("/dashboard").status_code == 302


def test_restore_bumps_epoch_and_invalidates_sessions(app, control):
    c = Client(app, "sales")
    assert c.get("/dashboard").status_code == 200
    r = control.post("/control/reset")
    assert r.status_code == 200 and r.get_json()["ok"] and r.get_json()["restored"] == "base"
    r = c.get("/dashboard")
    assert r.status_code == 302 and "expired=1" in r.headers["Location"]
    assert Client(app, "sales").get("/dashboard").status_code == 200


def test_restore_clears_tokens_and_drafts(app, control):
    sales = Client(app, "sales")
    sales.get("/orders/new/step1")
    assert app.extensions["meridian"].wizard_drafts
    assert app.extensions["meridian"].form_tokens
    control.post("/control/reset")
    assert not app.extensions["meridian"].wizard_drafts
    assert not app.extensions["meridian"].form_tokens


def test_inactive_user_cannot_login(app, reset):
    from .conftest import sql

    sql(app, "UPDATE users SET active = 0 WHERE username = 'viewer'")
    c = Client(app, None)
    r = c.login("viewer", "view123")
    assert r.status_code == 200 and page_of(r) == "auth.login[error]"


def test_logout(app):
    c = Client(app, "sales")
    r = c.post("/logout", token_url="/dashboard")
    assert r.status_code == 302 and r.headers["Location"].endswith("/login")
    assert c.get("/dashboard").status_code == 302
