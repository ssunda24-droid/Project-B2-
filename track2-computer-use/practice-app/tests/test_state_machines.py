"""Order / ticket / invoice / customer / part state machines, totals, audit, numbering."""

from __future__ import annotations

import pytest

from meridian import rules

from .conftest import page_of, q1, qs, sql


def order(app, oid):
    return q1(app, "SELECT * FROM orders WHERE id=?", (oid,))


def audit_count(app):
    return q1(app, "SELECT COUNT(*) FROM audit_log")[0]


# ---- orders --------------------------------------------------------------------------
def test_draft_submit_approve_hold_release(app, reset, sales, mgr):
    n0 = audit_count(app)
    r = sales.post("/orders/1/submit", token_url="/orders/1")
    assert r.status_code == 302
    assert order(app, 1)["status"] == "Submitted" and order(app, 1)["submitted_at"]
    assert audit_count(app) == n0 + 1
    # sales cannot approve
    assert sales.post("/orders/1/approve", token_url="/orders/1").status_code == 403
    assert mgr.post("/orders/1/approve", token_url="/orders/1?modal=approve").status_code == 302
    o = order(app, 1)
    assert o["status"] == "Approved" and o["approved_by"] == 4 and o["approved_at"]
    # hold requires a reason: re-renders the modal (same state id)
    r = mgr.post("/orders/1/hold", {"reason": ""}, token_url="/orders/1?modal=hold")
    assert r.status_code == 200 and page_of(r) == "orders.detail[status=Approved,modal=hold]"
    assert order(app, 1)["status"] == "Approved"
    assert (
        mgr.post(
            "/orders/1/hold", {"reason": "Credit check"}, token_url="/orders/1?modal=hold"
        ).status_code
        == 302
    )
    assert order(app, 1)["status"] == "On Hold" and order(app, 1)["hold_reason"] == "Credit check"
    assert mgr.post("/orders/1/release", token_url="/orders/1").status_code == 302
    assert order(app, 1)["status"] == "Submitted" and order(app, 1)["hold_reason"] is None


def test_submit_requires_a_line(app, reset, sales, admin):
    sql(app, "DELETE FROM order_lines WHERE order_id=10")
    r = sales.post("/orders/10/submit", token_url="/orders/10", follow_redirects=True)
    assert order(app, 10)["status"] == "Draft"
    assert "at least one line" in r.get_data(as_text=True)


def test_cancel_rules(app, reset, sales, mgr):
    # sales: Draft only, with reason + typed CANCEL
    r = sales.post(
        "/orders/1/cancel",
        {"reason": "dup", "confirm_text": "cancel"},
        token_url="/orders/1?modal=cancel",
    )
    assert r.status_code == 200 and page_of(r) == "orders.detail[status=Draft,modal=cancel]"
    assert order(app, 1)["status"] == "Draft"
    assert (
        sales.post(
            "/orders/1/cancel",
            {"reason": "dup", "confirm_text": "CANCEL"},
            token_url="/orders/1?modal=cancel",
        ).status_code
        == 302
    )
    assert order(app, 1)["status"] == "Cancelled" and order(app, 1)["cancel_reason"] == "dup"
    # sales cannot cancel a Submitted order (403), manager can
    assert (
        sales.post(
            "/orders/2/cancel", {"reason": "x", "confirm_text": "CANCEL"}, token_url="/orders/2"
        ).status_code
        == 403
    )
    assert (
        mgr.post(
            "/orders/2/cancel",
            {"reason": "x", "confirm_text": "CANCEL"},
            token_url="/orders/2?modal=cancel",
        ).status_code
        == 302
    )
    assert order(app, 2)["status"] == "Cancelled"
    # cannot cancel Shipped
    assert (
        mgr.post(
            "/orders/6/cancel", {"reason": "x", "confirm_text": "CANCEL"}, token_url="/orders/6"
        ).status_code
        == 400
    )


def test_line_edit_recomputes_totals(app, reset, sales):
    lines = qs(app, "SELECT * FROM order_lines WHERE order_id=1 ORDER BY line_no")
    lid = lines[0]["id"]
    r = sales.post(
        f"/orders/1/lines/{lid}/edit",
        {"qty": "5", "discount_pct": "10"},
        token_url="/orders/1?line_edit=1",
    )
    assert r.status_code == 302
    ln = q1(app, "SELECT * FROM order_lines WHERE id=?", (lid,))
    assert (
        ln["qty"] == 5
        and ln["discount_pct"] == 10
        and ln["line_total"] == rules.line_total(5, ln["unit_price"], 10)
    )
    assert ln["unit_price"] == 425.0  # copied at add time, never changes
    o = order(app, 1)
    total_lines = sum(
        x["line_total"] for x in qs(app, "SELECT line_total FROM order_lines WHERE order_id=1")
    )
    assert o["subtotal"] == rules.round2(total_lines)
    assert o["tax"] == rules.round2(o["subtotal"] * 0.07)
    assert o["total"] == rules.round2(o["subtotal"] + o["tax"])
    # add + remove
    assert (
        sales.post(
            "/orders/1/lines/add", {"part_id": "9", "qty": "2"}, token_url="/orders/1"
        ).status_code
        == 302
    )
    assert q1(app, "SELECT COUNT(*) FROM order_lines WHERE order_id=1")[0] == 3
    new_line = q1(app, "SELECT * FROM order_lines WHERE order_id=1 AND line_no=3")
    assert new_line["part_id"] == 9 and new_line["unit_price"] == 215.0
    assert (
        sales.post(f"/orders/1/lines/{lines[1]['id']}/remove", token_url="/orders/1").status_code
        == 302
    )
    assert [
        r["line_no"]
        for r in qs(app, "SELECT line_no FROM order_lines WHERE order_id=1 ORDER BY line_no")
    ] == [1, 2]
    # bad qty re-renders the line edit state
    r = sales.post(
        f"/orders/1/lines/{lid}/edit",
        {"qty": "0", "discount_pct": "0"},
        token_url="/orders/1?line_edit=1",
    )
    assert r.status_code == 200 and page_of(r) == "orders.detail[status=Draft,line_edit=1]"
    # lines are read-only on non-draft orders
    assert (
        sales.post(
            "/orders/2/lines/add", {"part_id": "9", "qty": "2"}, token_url="/orders/2"
        ).status_code
        == 400
    )


def test_picking_shipment_shipped_invoice_flow(app, reset, wh, mgr):
    # order 9: Approved with 3 lines -> start picking -> ship all -> mark shipped -> invoice
    assert wh.post("/orders/9/start-picking", token_url="/orders/9").status_code == 302
    assert order(app, 9)["status"] == "Picking"
    lines = qs(app, "SELECT * FROM order_lines WHERE order_id=9 ORDER BY line_no")
    form = {"carrier": "UPS"}
    for ln in lines:
        form[f"line_{ln['id']}"] = "1"
        form[f"qty_{ln['id']}"] = str(ln["qty"])
    r = wh.post("/orders/9/shipments/new", form, token_url="/orders/9/shipments/new")
    assert r.status_code == 302
    sh = q1(app, "SELECT * FROM shipments ORDER BY id DESC LIMIT 1")
    assert sh["status"] == "Planned" and sh["shipment_no"] == "SH-00194" and sh["order_id"] == 9
    assert all(
        x["qty_shipped"] == x["qty"] for x in qs(app, "SELECT * FROM order_lines WHERE order_id=9")
    )
    assert order(app, 9)["status"] == "Picking"  # not Shipped until the shipment is marked Shipped
    r = wh.post(
        f"/shipments/{sh['id']}/ship",
        {"carrier": "FedEx", "tracking_no": "T1", "ship_date": "09/02/2026"},
        token_url=f"/shipments/{sh['id']}?modal=mark_shipped",
    )
    assert r.status_code == 302
    assert q1(app, "SELECT status, ship_date, tracking_no FROM shipments WHERE id=?", (sh["id"],))[
        :
    ] == ("Shipped", "2026-09-02", "T1")
    o = order(app, 9)
    assert o["status"] == "Shipped" and o["shipped_at"]
    # deliver
    assert (
        wh.post(f"/shipments/{sh['id']}/deliver", token_url=f"/shipments/{sh['id']}").status_code
        == 302
    )
    assert q1(app, "SELECT status FROM shipments WHERE id=?", (sh["id"],))[0] == "Delivered"
    # invoice (sales_mgr): amount = balance = total, due = issue + NET30 (customer 1)
    assert (
        mgr.post(
            "/orders/9/invoice/new", {"issue_date": "09/03/2026"}, token_url="/orders/9/invoice/new"
        ).status_code
        == 302
    )
    inv = q1(app, "SELECT * FROM invoices ORDER BY id DESC LIMIT 1")
    assert (
        inv["order_id"] == 9
        and inv["status"] == "Open"
        and inv["amount"] == o["total"] == inv["balance"]
    )
    assert inv["due_date"] == "2026-10-03" and inv["invoice_no"] == "INV-2026-00167"
    assert order(app, 9)["status"] == "Invoiced"
    # cannot invoice twice
    assert mgr.get("/orders/9/invoice/new").status_code == 302


def test_partial_shipment_keeps_picking(app, reset, wh):
    lines = qs(app, "SELECT * FROM order_lines WHERE order_id=5 ORDER BY line_no")
    open_line = [ln for ln in lines if ln["qty"] > ln["qty_shipped"]][0]
    r = wh.post(
        "/orders/5/shipments/new",
        {"carrier": "DHL", f"line_{open_line['id']}": "1", f"qty_{open_line['id']}": "99"},
        token_url="/orders/5/shipments/new",
    )
    assert r.status_code == 200 and page_of(r) == "shipments.new[validation=error]"
    r = wh.post(
        "/orders/5/shipments/new",
        {"carrier": "DHL", f"line_{open_line['id']}": "1", f"qty_{open_line['id']}": "1"},
        token_url="/orders/5/shipments/new",
    )
    assert r.status_code == 302
    assert order(app, 5)["status"] == "Picking"
    # planned shipment SH-00001 marked shipped: line 2 still has 3 open -> stays Picking
    assert (
        wh.post(
            "/shipments/1/ship",
            {"carrier": "UPS", "ship_date": "09/01/2026"},
            token_url="/shipments/1?modal=mark_shipped",
        ).status_code
        == 302
    )
    assert order(app, 5)["status"] == "Picking"


# ---- invoices ------------------------------------------------------------------------
def test_payments_and_void(app, reset, mgr):
    inv = q1(app, "SELECT * FROM invoices WHERE id=1")
    assert inv["status"] == "Open"
    # too much
    r = mgr.post(
        "/invoices/1/payments",
        {"amount": f"{inv['balance'] + 1:.2f}", "method": "ACH", "paid_on": "09/01/2026"},
        token_url="/invoices/1?modal=record_payment",
    )
    assert (
        r.status_code == 200 and page_of(r) == "invoices.detail[status=Open,modal=record_payment]"
    )
    # partial
    assert (
        mgr.post(
            "/invoices/1/payments",
            {"amount": "$1,000.00", "method": "ACH", "paid_on": "09/01/2026", "reference": "A1"},
            token_url="/invoices/1?modal=record_payment",
        ).status_code
        == 302
    )
    inv = q1(app, "SELECT * FROM invoices WHERE id=1")
    assert inv["status"] == "Partially Paid" and inv["balance"] == rules.round2(
        inv["amount"] - 1000
    )
    # void not allowed with payments
    assert mgr.post("/invoices/1/void", {"reason": "x"}, token_url="/invoices/1").status_code == 400
    # pay the rest
    assert (
        mgr.post(
            "/invoices/1/payments",
            {"amount": f"{inv['balance']:.2f}", "method": "Check", "paid_on": "09/02/2026"},
            token_url="/invoices/1?modal=record_payment",
        ).status_code
        == 302
    )
    inv = q1(app, "SELECT * FROM invoices WHERE id=1")
    assert inv["status"] == "Paid" and inv["balance"] == 0
    assert q1(app, "SELECT COUNT(*) FROM payments WHERE invoice_id=1")[0] == 2
    # void an open invoice without payments: order returns to Shipped
    open_inv = q1(
        app,
        "SELECT i.* FROM invoices i WHERE i.status='Open' AND NOT EXISTS (SELECT 1 FROM payments p WHERE p.invoice_id=i.id) ORDER BY id LIMIT 1",
    )
    assert (
        mgr.post(
            f"/invoices/{open_inv['id']}/void",
            {"reason": "Duplicate"},
            token_url=f"/invoices/{open_inv['id']}?modal=void",
        ).status_code
        == 302
    )
    v = q1(app, "SELECT * FROM invoices WHERE id=?", (open_inv["id"],))
    assert (
        v["status"] == "Void"
        and v["void_reason"] == "Duplicate"
        and v["balance"] == open_inv["balance"]
    )
    assert order(app, open_inv["order_id"])["status"] == "Shipped"


# ---- tickets -------------------------------------------------------------------------
def test_ticket_lifecycle(app, reset, svc, sales, viewer):
    assert (
        svc.post(
            "/tickets/1/assign", {"assigned_to": "6"}, token_url="/tickets/1?modal=assign"
        ).status_code
        == 302
    )
    t = q1(app, "SELECT * FROM service_tickets WHERE id=1")
    assert t["status"] == "Assigned" and t["assigned_to"] == 6
    assert svc.post("/tickets/1/start", token_url="/tickets/1").status_code == 302
    assert q1(app, "SELECT status FROM service_tickets WHERE id=1")[0] == "In Progress"
    assert (
        svc.post(
            "/tickets/1/request-parts",
            {"part_id": "6", "qty": "2"},
            token_url="/tickets/1?modal=request_parts",
        ).status_code
        == 302
    )
    assert q1(app, "SELECT status FROM service_tickets WHERE id=1")[0] == "Waiting Parts"
    assert q1(app, "SELECT part_id, qty FROM ticket_parts WHERE ticket_id=1")[:] == (6, 2)
    assert svc.post("/tickets/1/parts-received", token_url="/tickets/1").status_code == 302
    r = svc.post("/tickets/1/resolve", {"resolution": ""}, token_url="/tickets/1?modal=resolve")
    assert r.status_code == 200 and page_of(r) == "tickets.detail[status=In Progress,modal=resolve]"
    assert (
        svc.post(
            "/tickets/1/resolve",
            {"resolution": "Replaced transmitter"},
            token_url="/tickets/1?modal=resolve",
        ).status_code
        == 302
    )
    t = q1(app, "SELECT * FROM service_tickets WHERE id=1")
    assert (
        t["status"] == "Resolved" and t["resolved_at"] and t["resolution"] == "Replaced transmitter"
    )
    assert svc.post("/tickets/1/reopen", token_url="/tickets/1").status_code == 302
    assert q1(app, "SELECT status, resolved_at FROM service_tickets WHERE id=1")[:] == (
        "In Progress",
        None,
    )
    # reassign
    assert (
        svc.post(
            "/tickets/1/assign", {"assigned_to": "7"}, token_url="/tickets/1?modal=assign"
        ).status_code
        == 302
    )
    assert q1(app, "SELECT status, assigned_to FROM service_tickets WHERE id=1")[:] == (
        "In Progress",
        7,
    )
    # notes: sales can, viewer cannot; closed tickets refuse
    assert (
        sales.post("/tickets/1/notes", {"body": "hello"}, token_url="/tickets/1").status_code == 302
    )
    assert (
        viewer.post("/tickets/1/notes", {"body": "hello"}, token_url="/tickets/1").status_code
        == 403
    )
    assert (
        sales.post("/tickets/7/notes", {"body": "hello"}, token_url="/tickets/7").status_code == 400
    )
    # sales cannot work tickets
    assert (
        sales.post("/tickets/2/assign", {"assigned_to": "6"}, token_url="/tickets/2").status_code
        == 403
    )
    # resolved -> close
    assert svc.post("/tickets/6/close", token_url="/tickets/6").status_code == 302
    assert q1(app, "SELECT status, closed_at FROM service_tickets WHERE id=6")[0] == "Closed"


# ---- customers -----------------------------------------------------------------------
def test_customer_hold_release_close_and_wizard_exclusion(app, reset, mgr, sales):
    r = mgr.post("/customers/1/hold", {"reason": ""}, token_url="/customers/1?modal=hold")
    assert r.status_code == 200 and page_of(r) == "customers.detail[status=Active,modal=hold]"
    assert (
        mgr.post(
            "/customers/1/hold", {"reason": "Past due"}, token_url="/customers/1?modal=hold"
        ).status_code
        == 302
    )
    c = q1(app, "SELECT status, hold_reason FROM customers WHERE id=1")
    assert c[:] == ("On Hold", "Past due")
    # on-hold customer is refused by the wizard
    r = sales.post(
        "/orders/new/step1",
        {"_action": "next", "customer_id": "1", "ship_to_address_id": "2"},
        token_url="/orders/new/step1",
    )
    assert (
        r.status_code == 200
        and page_of(r) == "orders.wizard.step1[customer=unselected,validation=error]"
    )
    assert "On Hold" in r.get_data(as_text=True)
    assert (
        mgr.post("/customers/1/release", token_url="/customers/1?modal=release").status_code == 302
    )
    assert q1(app, "SELECT status, hold_reason FROM customers WHERE id=1")[:] == ("Active", None)
    assert sales.post("/customers/1/close", token_url="/customers/1").status_code == 403
    assert mgr.post("/customers/1/close", token_url="/customers/1").status_code == 302
    assert q1(app, "SELECT status FROM customers WHERE id=1")[0] == "Closed"


def test_customer_create_numbering_and_contacts(app, reset, sales):
    r = sales.post(
        "/customers/new",
        {
            "name": "Zephyr Test Works",
            "type": "OEM",
            "region": "West",
            "payment_terms": "NET30",
            "credit_limit": "$12,500.00",
        },
        token_url="/customers/new",
    )
    assert r.status_code == 302
    c = q1(app, "SELECT * FROM customers ORDER BY id DESC LIMIT 1")
    assert (
        c["customer_no"] == "C-10061" and c["credit_limit"] == 12500.0 and c["status"] == "Active"
    )
    cid = c["id"]
    r = sales.post(
        f"/customers/{cid}/contacts/new",
        {"first_name": "Ann", "last_name": "Lee", "is_primary": "1"},
        token_url=f"/customers/{cid}/contacts/new",
    )
    assert r.status_code == 302
    r = sales.post(
        f"/customers/{cid}/contacts/new",
        {"first_name": "Bob", "last_name": "Ray", "is_primary": "1"},
        token_url=f"/customers/{cid}/contacts/new",
    )
    prim = qs(
        app, "SELECT first_name, is_primary FROM contacts WHERE customer_id=? ORDER BY id", (cid,)
    )
    assert [(p["first_name"], p["is_primary"]) for p in prim] == [("Ann", 0), ("Bob", 1)]
    ann = q1(app, "SELECT id FROM contacts WHERE customer_id=? AND first_name='Ann'", (cid,))["id"]
    assert (
        sales.post(
            f"/contacts/{ann}/make-primary", token_url=f"/customers/{cid}?tab=contacts"
        ).status_code
        == 302
    )
    assert [
        p["is_primary"]
        for p in qs(app, "SELECT is_primary FROM contacts WHERE customer_id=? ORDER BY id", (cid,))
    ] == [1, 0]
    assert (
        sales.post(
            f"/contacts/{ann}/delete", token_url=f"/customers/{cid}?tab=contacts"
        ).status_code
        == 302
    )
    assert q1(app, "SELECT active FROM contacts WHERE id=?", (ann,))[0] == 0
    # address default rule
    r = sales.post(
        f"/customers/{cid}/addresses/new",
        {
            "kind": "shipping",
            "line1": "1 Main",
            "city": "Reno",
            "state": "NV",
            "postal_code": "89501",
            "country": "USA",
            "is_default": "1",
        },
        token_url=f"/customers/{cid}/addresses/new",
    )
    r = sales.post(
        f"/customers/{cid}/addresses/new",
        {
            "kind": "shipping",
            "line1": "2 Main",
            "city": "Reno",
            "state": "NV",
            "postal_code": "89501",
            "country": "USA",
            "is_default": "1",
        },
        token_url=f"/customers/{cid}/addresses/new",
    )
    assert [
        a["is_default"]
        for a in qs(app, "SELECT is_default FROM addresses WHERE customer_id=? ORDER BY id", (cid,))
    ] == [0, 1]
    # validation error state
    r = sales.post("/customers/new", {"name": ""}, token_url="/customers/new")
    assert r.status_code == 200 and page_of(r) == "customers.form[mode=new,validation=error]"


# ---- parts ---------------------------------------------------------------------------
def test_stock_adjust_rules(app, reset, wh):
    r = wh.post(
        "/parts/2/adjust-stock",
        {"delta": "-9", "reason": "Damage"},
        token_url="/parts/2?modal=adjust_stock",
    )
    assert r.status_code == 200 and page_of(r) == "parts.detail[status=Active,modal=adjust_stock]"
    assert "window.alert(" in r.get_data(as_text=True)
    assert q1(app, "SELECT on_hand_qty FROM parts WHERE id=2")[0] == 8
    assert (
        wh.post(
            "/parts/2/adjust-stock",
            {"delta": "-8", "reason": "Damage", "note": "dropped"},
            token_url="/parts/2?modal=adjust_stock",
        ).status_code
        == 302
    )
    assert q1(app, "SELECT on_hand_qty FROM parts WHERE id=2")[0] == 0
    assert q1(app, "SELECT delta, reason, note FROM stock_adjustments ORDER BY id DESC LIMIT 1")[
        :
    ] == (-8, "Damage", "dropped")
    # superseded requires superseded_by
    r = wh.post(
        "/parts/3/edit",
        {
            "part_no": "TC-2001-K",
            "description": "x",
            "category_id": "1",
            "subcategory_id": "6",
            "uom": "EA",
            "unit_price": "38.50",
            "status": "Superseded",
        },
        token_url="/parts/3/edit",
    )
    assert r.status_code == 200 and page_of(r) == "parts.form[mode=edit,validation=error]"


def test_wizard_part_picker_hides_obsolete(sales):
    html = sales.get("/orders/new/step1").get_data(as_text=True)
    assert "C-10003" not in html  # On Hold customer excluded
    assert "C-10006" not in html  # Closed customer excluded
    r = sales.post(
        "/orders/new/step1",
        {"_action": "next", "customer_id": "1", "ship_to_address_id": "2"},
        token_url="/orders/new/step1",
    )
    assert r.status_code == 302
    html = sales.get("/orders/new/step2").get_data(as_text=True)
    assert "TC-2002-J" not in html and "HX-1001-Z" not in html and "HX-1001-A" in html


@pytest.mark.parametrize(
    "table,expected",
    [
        ("customers", "C-10061"),
        ("orders", "SO-2026-00301"),
        ("shipments", "SH-00194"),
        ("invoices", "INV-2026-00167"),
        ("service_tickets", "ST-00081"),
    ],
)
def test_next_numbers(app, table, expected):
    from meridian import db

    with app.app_context():
        with app.test_request_context():
            assert db.next_number(table) == expected
