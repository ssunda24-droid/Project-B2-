"""Orders: list, detail (state machine, modals, inline line edit), 3-step wizard, print."""

from __future__ import annotations

import secrets

from flask import Blueprint, abort, current_app, redirect, request, session, url_for

from .. import auth, db, rules
from ..auth import requires_perm
from ..mapmeta import State, mapped
from ..runtime import WizardDraft
from ..security import is_reload_postback
from ..specs import Column, Field, FormSpec, ListSpec, parse_date, parse_int, parse_number, validate
from .common import args_dict, get_or_404, like, ok, paged, render, warn

bp = Blueprint("orders", __name__)
EDIT_ROLES = auth.roles_for("orders.edit")
APPROVE_ROLES = auth.roles_for("orders.approve")
CANCEL_ROLES = auth.roles_for("orders.cancel")
SHIP_ROLES = auth.roles_for("shipments.edit")

ORDER_LIST = ListSpec(
    "orders",
    columns=[
        Column(
            "order_no",
            "Order No.",
            link_endpoint="orders.detail",
            link_param="order_id",
            leads_to="orders.detail",
        ),
        Column("customer", "Customer"),
        Column("order_date", "Order Date", fmt="date"),
        Column("status", "Status", fmt="status"),
        Column("priority", "Priority"),
        Column("po_number", "PO Number"),
        Column("total", "Total", fmt="money", align="num"),
    ],
    filters=[
        Field("q", "Search", size=18),
        Field(
            "status",
            "Status",
            "select",
            options=rules.ORDER_STATUSES,
            placeholder="All",
            autosubmit=True,
        ),
        Field(
            "priority",
            "Priority",
            "select",
            options=rules.PRIORITIES,
            placeholder="All",
            autosubmit=True,
        ),
        Field("from", "From", "date", size=10),
        Field("to", "To", "date", size=10),
    ],
    default_sort="order_date",
    default_dir="desc",
    sort_map={
        "order_no": "o.order_no",
        "customer": "c.name",
        "order_date": "o.order_date",
        "status": "o.status",
        "priority": "o.priority",
        "po_number": "o.po_number",
        "total": "o.total",
    },
)

HOLD_FORM = FormSpec(
    "hold-form",
    [Field("reason", "Reason", "textarea", required=True, rows=2)],
    submit_label="Place on Hold",
)
CANCEL_FORM = FormSpec(
    "cancel-form",
    [Field("reason", "Reason", "textarea", required=True, rows=2)],
    submit_label="Cancel Order",
)
STEP3_FORM = FormSpec(
    "wizard-step3",
    [
        Field("po_number", "PO Number", size=20, maxlength=40),
        Field("priority", "Priority", "select", required=True, options=rules.PRIORITIES),
        Field("requested_date", "Requested Date", "date"),
        Field("notes", "Notes", "textarea", rows=3),
    ],
    submit_label="Confirm Order",
)

CANCELLABLE = rules.ORDER_ACTIONS["cancel"][0]


# ---------------------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------------------
def order_lines(order_id: int):
    return db.query(
        "SELECT l.*, p.part_no, p.description, p.uom FROM order_lines l JOIN parts p ON p.id=l.part_id WHERE l.order_id=? ORDER BY l.line_no",
        (order_id,),
    )


def recompute_totals(order_id: int) -> None:
    lines = db.query("SELECT line_total FROM order_lines WHERE order_id=?", (order_id,))
    tax_rate = float(db.setting("tax_rate", "0.07") or 0.07)
    subtotal, tax, total = rules.order_totals(lines, tax_rate)
    db.execute(
        "UPDATE orders SET subtotal=?, tax=?, total=?, updated_at=? WHERE id=?",
        (subtotal, tax, total, db.now_ts(), order_id),
    )


def can_cancel(order) -> bool:
    if order["status"] not in CANCELLABLE or not auth.can("orders.cancel"):
        return False
    if auth.current_role() == "sales" and order["status"] != "Draft":
        return False
    return True


def active_parts_options() -> list[tuple[str, str]]:
    return [
        (str(r["id"]), f"{r['part_no']} - {r['description']} ({r['unit_price']:,.2f}/{r['uom']})")
        for r in db.query(
            "SELECT id, part_no, description, unit_price, uom FROM parts WHERE status='Active' ORDER BY part_no"
        )
    ]


def _transition(order, action: str) -> str:
    allowed, to = rules.ORDER_ACTIONS[action]
    if order["status"] not in allowed:
        abort(400, f"Order is {order['status']}; cannot {action.replace('_', ' ')}")
    return to


# ---------------------------------------------------------------------------------------
# List
# ---------------------------------------------------------------------------------------
@bp.get("/orders")
@auth.any_role
@mapped(
    "orders.list",
    title="Orders",
    states=[State({}), State({"empty": True}, query={"q": "zzzz-no-such-order"})],
)
def list_():
    a = args_dict()
    where, params = [], []
    if a.get("q"):
        where.append("(o.order_no LIKE ? OR o.po_number LIKE ? OR c.name LIKE ?)")
        params += [like(a["q"])] * 3
    for key in ("status", "priority"):
        if a.get(key):
            where.append(f"o.{key} = ?")
            params.append(a[key])
    for key, op in (("from", ">="), ("to", "<=")):
        if a.get(key):
            try:
                iso = parse_date(a[key])
                if iso:
                    where.append(f"o.order_date {op} ?")
                    params.append(iso)
            except ValueError:
                warn(f"Ignored invalid {key} date (use MM/DD/YYYY).")
    rows, pg, sort, direction = paged(
        "orders o JOIN customers c ON c.id=o.customer_id",
        where,
        params,
        ORDER_LIST,
        select_cols="o.*, c.name AS customer",
        tiebreak="o.id",
    )
    return render(
        "orders/list.html",
        "orders.list",
        {"empty": pg.total == 0},
        spec=ORDER_LIST,
        rows=rows,
        pg=pg,
        sort=sort,
        dir=direction,
        args=a,
    )


# ---------------------------------------------------------------------------------------
# Detail
# ---------------------------------------------------------------------------------------
def _sql_status(status: str, extra: str = "") -> str:
    return f"SELECT o.id AS order_id FROM orders o WHERE o.status='{status}'{extra} ORDER BY o.id"


def _order_states():
    out = [State({"status": s}, fixture_sql=_sql_status(s)) for s in rules.ORDER_STATUSES]
    out.append(
        State(
            {"status": "Submitted", "modal": "approve"},
            query={"modal": "approve"},
            fixture_sql=_sql_status("Submitted"),
            roles=APPROVE_ROLES,
        )
    )
    for s in ("Submitted", "Approved"):
        out.append(
            State(
                {"status": s, "modal": "hold"},
                query={"modal": "hold"},
                fixture_sql=_sql_status(s),
                roles=APPROVE_ROLES,
            )
        )
    for s in CANCELLABLE:
        out.append(
            State(
                {"status": s, "modal": "cancel"},
                query={"modal": "cancel"},
                fixture_sql=_sql_status(s),
                roles=CANCEL_ROLES if s == "Draft" else APPROVE_ROLES,
            )
        )
    out.append(
        State(
            {"status": "Draft", "line_edit": "1"},
            query={"line_edit": "1"},
            fixture_sql=_sql_status(
                "Draft", " AND EXISTS (SELECT 1 FROM order_lines l WHERE l.order_id=o.id)"
            ),
            roles=EDIT_ROLES,
        )
    )
    return out


def _detail_ctx(
    order,
    modal: str | None,
    line_edit: int | None,
    modal_errors=None,
    modal_values=None,
    add_errors=None,
    add_values=None,
    line_errors=None,
    line_values=None,
):
    lines = order_lines(order["id"])
    return {
        "order": order,
        "customer": db.one("SELECT * FROM customers WHERE id=?", (order["customer_id"],)),
        "contact": db.one("SELECT * FROM contacts WHERE id=?", (order["contact_id"],))
        if order["contact_id"]
        else None,
        "ship_to": db.one("SELECT * FROM addresses WHERE id=?", (order["ship_to_address_id"],))
        if order["ship_to_address_id"]
        else None,
        "lines": lines,
        "open_lines": any(ln["qty"] > ln["qty_shipped"] for ln in lines),
        "shipments": db.query(
            "SELECT * FROM shipments WHERE order_id=? ORDER BY id", (order["id"],)
        ),
        "invoices": db.query("SELECT * FROM invoices WHERE order_id=? ORDER BY id", (order["id"],)),
        "approver": db.one("SELECT full_name FROM users WHERE id=?", (order["approved_by"],))
        if order["approved_by"]
        else None,
        "creator": db.one("SELECT full_name FROM users WHERE id=?", (order["created_by"],)),
        "modal": modal,
        "line_edit": line_edit,
        "modal_errors": modal_errors or {},
        "modal_values": modal_values or {},
        "add_errors": add_errors or {},
        "add_values": add_values or {},
        "line_errors": line_errors or {},
        "line_values": line_values or {},
        "hold_form": HOLD_FORM,
        "cancel_form": CANCEL_FORM,
        "part_options": active_parts_options() if order["status"] == "Draft" else [],
        "can_cancel": can_cancel(order),
        "tax_rate": float(db.setting("tax_rate", "0.07") or 0.07),
    }


def _render_detail(order, modal=None, line_edit=None, **kw):
    ctx = _detail_ctx(order, modal, line_edit, **kw)
    # line_edit is a boolean-ish state key: any open inline row edit is "line_edit=1"; the row is a parameter
    state = {"status": order["status"], "modal": modal, "line_edit": "1" if line_edit else None}
    return render("orders/detail.html", "orders.detail", state, **ctx)


@bp.get("/orders/<int:order_id>")
@auth.any_role
@mapped("orders.detail", title="Order", states=_order_states())
def detail(order_id: int):
    order = get_or_404("orders", order_id)
    modal = request.args.get("modal") or None
    st = order["status"]
    if modal == "approve" and not (st == "Submitted" and auth.can("orders.approve")):
        modal = None
    elif modal == "hold" and not (st in ("Submitted", "Approved") and auth.can("orders.approve")):
        modal = None
    elif modal == "cancel" and not can_cancel(order):
        modal = None
    elif modal not in (None, "approve", "hold", "cancel"):
        modal = None
    line_edit = None
    if st == "Draft" and auth.can("orders.edit") and request.args.get("line_edit"):
        try:
            n = int(request.args.get("line_edit"))
        except ValueError:
            n = 0
        if n and db.one("SELECT id FROM order_lines WHERE order_id=? AND line_no=?", (order_id, n)):
            line_edit = n
    return _render_detail(order, modal, line_edit)


# ---- transitions -----------------------------------------------------------------------
@bp.post("/orders/<int:order_id>/submit")
@requires_perm("orders.edit")
@mapped(
    "orders.detail",
    roles=EDIT_ROLES,
    action=True,
    states=[State({}, method="POST", fixture_sql=_sql_status("Draft"), expect=302, emit=False)],
)
def submit(order_id: int):
    order = get_or_404("orders", order_id)
    to = _transition(order, "submit")
    if not db.one("SELECT id FROM order_lines WHERE order_id=?", (order_id,)):
        warn("Add at least one line before submitting the order.")
        return redirect(url_for("orders.detail", order_id=order_id))
    now = db.now_ts()
    db.execute(
        "UPDATE orders SET status=?, submitted_at=?, updated_at=? WHERE id=?",
        (to, now, now, order_id),
    )
    db.audit("order", order_id, "submit", {"from": order["status"], "to": to})
    ok("Order submitted.")
    return redirect(url_for("orders.detail", order_id=order_id))


@bp.post("/orders/<int:order_id>/approve")
@requires_perm("orders.approve")
@mapped(
    "orders.detail",
    roles=APPROVE_ROLES,
    action=True,
    states=[State({}, method="POST", fixture_sql=_sql_status("Submitted"), expect=302, emit=False)],
)
def approve(order_id: int):
    order = get_or_404("orders", order_id)
    to = _transition(order, "approve")
    now = db.now_ts()
    db.execute(
        "UPDATE orders SET status=?, approved_by=?, approved_at=?, updated_at=? WHERE id=?",
        (to, auth.current_user_id(), now, now, order_id),
    )
    db.audit("order", order_id, "approve", {"from": order["status"], "to": to})
    ok("Order approved.")
    return redirect(url_for("orders.detail", order_id=order_id))


@bp.post("/orders/<int:order_id>/hold")
@requires_perm("orders.approve")
@mapped(
    "orders.detail",
    roles=APPROVE_ROLES,
    action=True,
    states=[
        State(
            {},
            method="POST",
            fixture_sql=_sql_status("Submitted"),
            form={"reason": "Credit check"},
            expect=302,
            emit=False,
        )
    ],
)
def hold(order_id: int):
    order = get_or_404("orders", order_id)
    to = _transition(order, "hold")
    reason = (request.form.get("reason") or "").strip()
    if not reason:
        return _render_detail(
            order,
            "hold",
            modal_errors={"reason": "Reason is required"},
            modal_values={"reason": reason},
        )
    now = db.now_ts()
    db.execute(
        "UPDATE orders SET status=?, hold_reason=?, updated_at=? WHERE id=?",
        (to, reason, now, order_id),
    )
    db.audit("order", order_id, "hold", {"from": order["status"], "reason": reason})
    ok("Order placed on hold.")
    return redirect(url_for("orders.detail", order_id=order_id))


@bp.post("/orders/<int:order_id>/release")
@requires_perm("orders.approve")
@mapped(
    "orders.detail",
    roles=APPROVE_ROLES,
    action=True,
    states=[State({}, method="POST", fixture_sql=_sql_status("On Hold"), expect=302, emit=False)],
)
def release(order_id: int):
    order = get_or_404("orders", order_id)
    to = _transition(order, "release")
    now = db.now_ts()
    db.execute(
        "UPDATE orders SET status=?, hold_reason=NULL, updated_at=? WHERE id=?", (to, now, order_id)
    )
    db.audit("order", order_id, "release", {"previous_reason": order["hold_reason"]})
    ok("Hold released; order is Submitted again.")
    return redirect(url_for("orders.detail", order_id=order_id))


@bp.post("/orders/<int:order_id>/cancel")
@requires_perm("orders.cancel")
@mapped(
    "orders.detail",
    roles=CANCEL_ROLES,
    action=True,
    states=[
        State(
            {},
            method="POST",
            fixture_sql=_sql_status("Draft"),
            form={"reason": "Customer request", "confirm_text": "CANCEL"},
            expect=302,
            emit=False,
        )
    ],
)
def cancel(order_id: int):
    order = get_or_404("orders", order_id)
    if auth.current_role() == "sales" and order["status"] != "Draft":
        abort(403)
    to = _transition(order, "cancel")
    reason = (request.form.get("reason") or "").strip()
    confirm = (request.form.get("confirm_text") or "").strip()
    errors = {}
    if not reason:
        errors["reason"] = "Reason is required"
    if confirm != "CANCEL":
        errors["confirm_text"] = "Type CANCEL (in capitals) to confirm"
    if errors:
        return _render_detail(
            order,
            "cancel",
            modal_errors=errors,
            modal_values={"reason": reason, "confirm_text": confirm},
        )
    now = db.now_ts()
    db.execute(
        "UPDATE orders SET status=?, cancel_reason=?, updated_at=? WHERE id=?",
        (to, reason, now, order_id),
    )
    db.audit("order", order_id, "cancel", {"from": order["status"], "reason": reason})
    ok("Order cancelled.")
    return redirect(url_for("orders.detail", order_id=order_id))


@bp.post("/orders/<int:order_id>/start-picking")
@requires_perm("shipments.edit")
@mapped(
    "orders.detail",
    roles=SHIP_ROLES,
    action=True,
    states=[State({}, method="POST", fixture_sql=_sql_status("Approved"), expect=302, emit=False)],
)
def start_picking(order_id: int):
    order = get_or_404("orders", order_id)
    to = _transition(order, "start_picking")
    db.execute("UPDATE orders SET status=?, updated_at=? WHERE id=?", (to, db.now_ts(), order_id))
    db.audit("order", order_id, "start_picking", {"from": order["status"]})
    ok("Order is now Picking.")
    return redirect(url_for("orders.detail", order_id=order_id))


# ---- draft lines -----------------------------------------------------------------------
def _require_draft(order):
    if order["status"] != "Draft":
        abort(400, "Lines can only be changed on Draft orders")


@bp.post("/orders/<int:order_id>/lines/add")
@requires_perm("orders.edit")
@mapped(
    "orders.detail",
    roles=EDIT_ROLES,
    action=True,
    states=[
        State(
            {},
            method="POST",
            fixture_sql=_sql_status("Draft"),
            form={"part_id": "3", "qty": "2"},
            expect=302,
            emit=False,
        )
    ],
)
def line_add(order_id: int):
    order = get_or_404("orders", order_id)
    _require_draft(order)
    errors = {}
    part = None
    try:
        pid = int(request.form.get("part_id") or 0)
        part = db.one("SELECT * FROM parts WHERE id=? AND status='Active'", (pid,))
    except ValueError:
        part = None
    if part is None:
        errors["part_id"] = "Select an active part"
    try:
        qty = parse_int(request.form.get("qty"))
        if qty is None or qty < 1:
            errors["qty"] = "Qty must be at least 1"
    except ValueError:
        qty = None
        errors["qty"] = "Qty must be a whole number"
    if errors:
        return _render_detail(order, add_errors=errors, add_values=dict(request.form))
    line_no = int(
        db.scalar(
            "SELECT COALESCE(MAX(line_no),0)+1 FROM order_lines WHERE order_id=?", (order_id,)
        )
    )
    lid = db.insert(
        "order_lines",
        {
            "order_id": order_id,
            "line_no": line_no,
            "part_id": part["id"],
            "qty": qty,
            "unit_price": part["unit_price"],
            "discount_pct": 0.0,
            "line_total": rules.line_total(qty, part["unit_price"], 0.0),
            "qty_shipped": 0,
        },
    )
    recompute_totals(order_id)
    db.audit("order_line", lid, "create", {"order_id": order_id, "part_id": part["id"], "qty": qty})
    ok(f"Line {line_no} added.")
    return redirect(url_for("orders.detail", order_id=order_id))


@bp.post("/orders/<int:order_id>/lines/<int:line_id>/remove")
@requires_perm("orders.edit")
@mapped(
    "orders.detail",
    roles=EDIT_ROLES,
    action=True,
    states=[
        State(
            {},
            method="POST",
            fixture_sql="SELECT l.order_id AS order_id, l.id AS line_id FROM order_lines l JOIN orders o ON o.id=l.order_id WHERE o.status='Draft' ORDER BY l.id",
            expect=302,
            emit=False,
        )
    ],
)
def line_remove(order_id: int, line_id: int):
    order = get_or_404("orders", order_id)
    _require_draft(order)
    line = db.one("SELECT * FROM order_lines WHERE id=? AND order_id=?", (line_id, order_id))
    if line is None:
        abort(404)
    db.execute("DELETE FROM order_lines WHERE id=?", (line_id,))
    remaining = db.query(
        "SELECT id FROM order_lines WHERE order_id=? ORDER BY line_no", (order_id,)
    )
    db.execute("UPDATE order_lines SET line_no = line_no + 1000 WHERE order_id=?", (order_id,))
    for n, r in enumerate(remaining, start=1):
        db.execute("UPDATE order_lines SET line_no=? WHERE id=?", (n, r["id"]))
    recompute_totals(order_id)
    db.audit("order_line", line_id, "delete", {"order_id": order_id, "line_no": line["line_no"]})
    ok(f"Line {line['line_no']} removed.")
    return redirect(url_for("orders.detail", order_id=order_id))


@bp.post("/orders/<int:order_id>/lines/<int:line_id>/edit")
@requires_perm("orders.edit")
@mapped(
    "orders.detail",
    roles=EDIT_ROLES,
    action=True,
    states=[
        State(
            {},
            method="POST",
            fixture_sql="SELECT l.order_id AS order_id, l.id AS line_id FROM order_lines l JOIN orders o ON o.id=l.order_id WHERE o.status='Draft' ORDER BY l.id",
            form={"qty": "3", "discount_pct": "5"},
            expect=302,
            emit=False,
        )
    ],
)
def line_edit(order_id: int, line_id: int):
    order = get_or_404("orders", order_id)
    _require_draft(order)
    line = db.one("SELECT * FROM order_lines WHERE id=? AND order_id=?", (line_id, order_id))
    if line is None:
        abort(404)
    errors = {}
    try:
        qty = parse_int(request.form.get("qty"))
        if qty is None or qty < 1:
            errors["qty"] = "Qty must be at least 1"
    except ValueError:
        qty = None
        errors["qty"] = "Qty must be a whole number"
    try:
        disc = parse_number(request.form.get("discount_pct"))
        disc = 0.0 if disc is None else float(disc)
        if disc < 0 or disc > 100:
            errors["discount_pct"] = "Discount must be between 0 and 100"
    except ValueError:
        disc = 0.0
        errors["discount_pct"] = "Discount must be a number"
    if errors:
        return _render_detail(
            order, line_edit=line["line_no"], line_errors=errors, line_values=dict(request.form)
        )
    db.execute(
        "UPDATE order_lines SET qty=?, discount_pct=?, line_total=? WHERE id=?",
        (qty, disc, rules.line_total(qty, line["unit_price"], disc), line_id),
    )
    recompute_totals(order_id)
    db.audit(
        "order_line", line_id, "update", {"order_id": order_id, "qty": qty, "discount_pct": disc}
    )
    ok(f"Line {line['line_no']} updated.")
    return redirect(url_for("orders.detail", order_id=order_id))


# ---------------------------------------------------------------------------------------
# Interstitial + print
# ---------------------------------------------------------------------------------------
@bp.get("/orders/<int:order_id>/created")
@requires_perm("orders.edit")
@mapped(
    "orders.created",
    kind="interstitial",
    roles=EDIT_ROLES,
    title="Order Created",
    states=[State({}, fixture_sql=_sql_status("Draft"))],
)
def created(order_id: int):
    order = get_or_404("orders", order_id)
    customer = db.one("SELECT name FROM customers WHERE id=?", (order["customer_id"],))
    return render("orders/created.html", "orders.created", order=order, customer=customer)


@bp.get("/orders/<int:order_id>/print")
@auth.any_role
@mapped(
    "orders.print",
    kind="new-tab",
    title="Print Order",
    states=[State({}, fixture_sql="SELECT id AS order_id FROM orders ORDER BY id")],
)
def print_view(order_id: int):
    order = get_or_404("orders", order_id)
    ctx = _detail_ctx(order, None, None)
    return render("orders/print.html", "orders.print", **ctx)


# ---------------------------------------------------------------------------------------
# Wizard (server-side draft; writes nothing until step 3 is confirmed)
# ---------------------------------------------------------------------------------------
def _drafts() -> dict[str, WizardDraft]:
    return current_app.extensions["meridian"].wizard_drafts


def current_draft() -> WizardDraft | None:
    sid = session.get("sid")
    if not sid or not session.get("uid"):
        return None
    return _drafts().get(sid)


def _get_or_create_draft() -> WizardDraft:
    d = current_draft()
    if d is None:
        d = WizardDraft(token=secrets.token_hex(8))
        _drafts()[session["sid"]] = d
    return d


def _check_wiz(d: WizardDraft) -> None:
    if request.method == "POST" and request.form.get("_wiz") != d.token:
        abort(400, "wizard token mismatch (start the order again)")


def _customer_options() -> list[tuple[str, str]]:
    return [
        (str(r["id"]), f"{r['customer_no']} {r['name']}")
        for r in db.query(
            "SELECT id, customer_no, name FROM customers WHERE status='Active' ORDER BY name"
        )
    ]


def _contact_options(customer_id: int) -> list[tuple[str, str]]:
    return [
        (
            str(r["id"]),
            f"{r['first_name']} {r['last_name']}" + (f" ({r['title']})" if r["title"] else ""),
        )
        for r in db.query(
            "SELECT * FROM contacts WHERE customer_id=? AND active=1 ORDER BY is_primary DESC, last_name",
            (customer_id,),
        )
    ]


def _ship_options(customer_id: int) -> list[tuple[str, str]]:
    return [
        (
            str(r["id"]),
            f"{(r['label'] + ': ') if r['label'] else ''}{r['line1']}, {r['city']}, {r['state']}"
            + (" (default)" if r["is_default"] else ""),
        )
        for r in db.query(
            "SELECT * FROM addresses WHERE customer_id=? AND kind='shipping' AND active=1 ORDER BY is_default DESC, id",
            (customer_id,),
        )
    ]


STEP1_PRELUDE = [
    {
        "method": "POST",
        "url": "/orders/new/step1",
        "form": {
            "_action": "next",
            "customer_id": "1",
            "contact_id": "1",
            "ship_to_address_id": "2",
        },
        "via": "orders.wizard.step1.next",
    }
]
STEP2_ADD = {
    "method": "POST",
    "url": "/orders/new/step2",
    "form": {"_action": "add", "part_id": "3", "qty": "5"},
    "via": "orders.wizard.step2.add_line",
}


@bp.route("/orders/new/step1", methods=["GET", "POST"])
@requires_perm("orders.edit")
@mapped(
    "orders.wizard.step1",
    roles=EDIT_ROLES,
    title="New Order - Step 1",
    states=[
        State({"customer": "unselected"}),
        State(
            {"customer": "selected"},
            method="POST",
            form={"_reload": "1", "customer_id": "1"},
            via="orders.wizard.step1.customer_id",
        ),
        State(
            {"customer": "unselected", "validation": "error"},
            method="POST",
            form={"_action": "next"},
            via="orders.wizard.step1.next",
        ),
        State(
            {"customer": "selected", "validation": "error"},
            method="POST",
            form={"_action": "next", "customer_id": "1"},
            via="orders.wizard.step1.next",
        ),
    ],
)
def wizard_step1():
    d = _get_or_create_draft()
    _check_wiz(d)
    errors: dict = {}
    d.step = 1
    if request.method == "POST":
        cid_raw = request.form.get("customer_id") or ""
        try:
            cid = int(cid_raw) if cid_raw else None
        except ValueError:
            cid = None
        customer = db.one("SELECT * FROM customers WHERE id=?", (cid,)) if cid else None
        if customer is not None and customer["status"] != "Active":
            errors["customer_id"] = (
                f"Customer {customer['name']} is {customer['status']}; orders cannot be entered"
            )
            customer = None
        if is_reload_postback():
            d.customer_id = customer["id"] if customer else None
            d.contact_id = None
            d.ship_to_address_id = None
        else:
            if customer is None:
                errors.setdefault("customer_id", "Customer is required")
                d.customer_id = None
            else:
                d.customer_id = customer["id"]
                contact_id = request.form.get("contact_id") or ""
                ship_id = request.form.get("ship_to_address_id") or ""
                if contact_id and not db.one(
                    "SELECT id FROM contacts WHERE id=? AND customer_id=? AND active=1",
                    (contact_id, customer["id"]),
                ):
                    errors["contact_id"] = "Select a contact of this customer"
                if not ship_id:
                    errors["ship_to_address_id"] = "Ship To is required"
                elif not db.one(
                    "SELECT id FROM addresses WHERE id=? AND customer_id=? AND kind='shipping' AND active=1",
                    (ship_id, customer["id"]),
                ):
                    errors["ship_to_address_id"] = "Select a shipping address of this customer"
                if not errors:
                    d.contact_id = int(contact_id) if contact_id else None
                    d.ship_to_address_id = int(ship_id)
                    d.step = 2
                    return redirect(url_for("orders.wizard_step2"))
    selected = d.customer_id is not None
    ctx = {
        "draft": d,
        "customer_options": _customer_options(),
        "contact_options": _contact_options(d.customer_id) if selected else [],
        "ship_options": _ship_options(d.customer_id) if selected else [],
        "values": {
            "customer_id": str(d.customer_id or ""),
            "contact_id": request.form.get("contact_id") or str(d.contact_id or ""),
            "ship_to_address_id": request.form.get("ship_to_address_id")
            or str(d.ship_to_address_id or ""),
        },
        "errors": errors,
    }
    return render(
        "orders/wizard_step1.html",
        "orders.wizard.step1",
        {
            "customer": "selected" if selected else "unselected",
            "validation": "error" if errors else None,
        },
        **ctx,
    )


@bp.route("/orders/new/step2", methods=["GET", "POST"])
@requires_perm("orders.edit")
@mapped(
    "orders.wizard.step2",
    roles=EDIT_ROLES,
    title="New Order - Step 2",
    states=[
        State({"lines": "0"}, prelude=STEP1_PRELUDE),
        State({"lines": ">0"}, prelude=STEP1_PRELUDE + [STEP2_ADD]),
        State(
            {"lines": "0", "validation": "error"},
            method="POST",
            form={"_action": "next"},
            prelude=STEP1_PRELUDE,
            via="orders.wizard.step2.next",
        ),
        State(
            {"lines": ">0", "validation": "error"},
            method="POST",
            form={"_action": "add", "part_id": "3", "qty": "0"},
            prelude=STEP1_PRELUDE + [STEP2_ADD],
            via="orders.wizard.step2.add_line",
        ),
    ],
)
def wizard_step2():
    d = current_draft()
    if d is None or d.customer_id is None or d.ship_to_address_id is None:
        warn("Select a customer first.")
        return redirect(url_for("orders.wizard_step1"))
    _check_wiz(d)
    d.step = 2
    errors: dict = {}
    values: dict = {}
    if request.method == "POST":
        action = request.form.get("_action") or "add"
        if action == "add":
            values = {
                "part_id": request.form.get("part_id") or "",
                "qty": request.form.get("qty") or "",
            }
            part = None
            try:
                part = (
                    db.one(
                        "SELECT * FROM parts WHERE id=? AND status='Active'",
                        (int(values["part_id"]),),
                    )
                    if values["part_id"]
                    else None
                )
            except ValueError:
                part = None
            if part is None:
                errors["part_id"] = "Select an active part"
            try:
                qty = parse_int(values["qty"])
                if qty is None or qty < 1:
                    errors["qty"] = "Qty must be at least 1"
            except ValueError:
                qty = None
                errors["qty"] = "Qty must be a whole number"
            if not errors:
                d.lines.append(
                    {
                        "part_id": part["id"],
                        "part_no": part["part_no"],
                        "description": part["description"],
                        "uom": part["uom"],
                        "qty": qty,
                        "unit_price": part["unit_price"],
                        "discount_pct": 0.0,
                        "line_total": rules.line_total(qty, part["unit_price"], 0.0),
                    }
                )
                values = {}
        elif action == "remove":
            try:
                idx = int(request.form.get("line_idx") or -1)
            except ValueError:
                idx = -1
            if 0 <= idx < len(d.lines):
                d.lines.pop(idx)
        elif action == "next":
            if not d.lines:
                errors["lines"] = "Add at least one line before continuing"
            else:
                d.step = 3
                return redirect(url_for("orders.wizard_step3"))
        elif action == "back":
            return redirect(url_for("orders.wizard_step1"))
    tax_rate = float(db.setting("tax_rate", "0.07") or 0.07)
    subtotal, tax, total = rules.order_totals(d.lines, tax_rate)
    ctx = {
        "draft": d,
        "part_options": active_parts_options(),
        "values": values,
        "errors": errors,
        "subtotal": subtotal,
        "tax": tax,
        "total": total,
        "tax_rate": tax_rate,
        "customer": db.one("SELECT * FROM customers WHERE id=?", (d.customer_id,)),
    }
    return render(
        "orders/wizard_step2.html",
        "orders.wizard.step2",
        {"lines": ">0" if d.lines else "0", "validation": "error" if errors else None},
        **ctx,
    )


@bp.route("/orders/new/step3", methods=["GET", "POST"])
@requires_perm("orders.edit")
@mapped(
    "orders.wizard.step3",
    roles=EDIT_ROLES,
    title="New Order - Step 3",
    states=[
        State({}, prelude=STEP1_PRELUDE + [STEP2_ADD]),
        State(
            {"validation": "error"},
            method="POST",
            form={"_action": "confirm", "priority": "Normal", "requested_date": "13/45/2026"},
            prelude=STEP1_PRELUDE + [STEP2_ADD],
            via="orders.wizard.step3.confirm",
        ),
    ],
)
def wizard_step3():
    d = current_draft()
    if d is None or d.customer_id is None:
        return redirect(url_for("orders.wizard_step1"))
    if not d.lines:
        warn("Add at least one line first.")
        return redirect(url_for("orders.wizard_step2"))
    _check_wiz(d)
    d.step = 3
    errors: dict = {}
    values = {
        "po_number": d.po_number,
        "priority": d.priority,
        "requested_date": d.requested_date,
        "notes": d.notes,
    }
    if request.method == "POST":
        if request.form.get("_action") == "back":
            return redirect(url_for("orders.wizard_step2"))
        raw, clean, errors = validate(STEP3_FORM, request.form)
        values = raw
        d.po_number, d.priority, d.requested_date, d.notes = (
            raw.get("po_number", ""),
            raw.get("priority") or "Normal",
            raw.get("requested_date", ""),
            raw.get("notes", ""),
        )
        customer = db.one("SELECT * FROM customers WHERE id=?", (d.customer_id,))
        if customer is None or customer["status"] != "Active":
            errors["customer_id"] = "Customer is no longer Active"
        if not errors:
            now = db.now_ts()
            order_no = db.next_number("orders")
            tax_rate = float(db.setting("tax_rate", "0.07") or 0.07)
            subtotal, tax, total = rules.order_totals(d.lines, tax_rate)
            oid = db.insert(
                "orders",
                {
                    "order_no": order_no,
                    "customer_id": d.customer_id,
                    "contact_id": d.contact_id,
                    "ship_to_address_id": d.ship_to_address_id,
                    "status": "Draft",
                    "po_number": clean.get("po_number"),
                    "priority": clean["priority"],
                    "order_date": db.today_iso(),
                    "requested_date": clean.get("requested_date"),
                    "notes": clean.get("notes"),
                    "subtotal": subtotal,
                    "tax": tax,
                    "total": total,
                    "created_by": auth.current_user_id(),
                    "created_at": now,
                    "updated_at": now,
                },
            )
            for n, ln in enumerate(d.lines, start=1):
                db.insert(
                    "order_lines",
                    {
                        "order_id": oid,
                        "line_no": n,
                        "part_id": ln["part_id"],
                        "qty": ln["qty"],
                        "unit_price": ln["unit_price"],
                        "discount_pct": ln["discount_pct"],
                        "line_total": ln["line_total"],
                        "qty_shipped": 0,
                    },
                )
            db.audit(
                "order",
                oid,
                "create",
                {"order_no": order_no, "lines": len(d.lines), "total": total},
            )
            _drafts().pop(session["sid"], None)
            return redirect(url_for("orders.created", order_id=oid))
    tax_rate = float(db.setting("tax_rate", "0.07") or 0.07)
    subtotal, tax, total = rules.order_totals(d.lines, tax_rate)
    ctx = {
        "draft": d,
        "spec": STEP3_FORM,
        "values": values,
        "errors": errors,
        "customer": db.one("SELECT * FROM customers WHERE id=?", (d.customer_id,)),
        "contact": db.one("SELECT * FROM contacts WHERE id=?", (d.contact_id,))
        if d.contact_id
        else None,
        "ship_to": db.one("SELECT * FROM addresses WHERE id=?", (d.ship_to_address_id,)),
        "subtotal": subtotal,
        "tax": tax,
        "total": total,
        "tax_rate": tax_rate,
    }
    return render(
        "orders/wizard_step3.html",
        "orders.wizard.step3",
        {"validation": "error" if errors else None},
        **ctx,
    )


@bp.post("/orders/new/discard")
@requires_perm("orders.edit")
@mapped(
    "orders.wizard.step1",
    roles=EDIT_ROLES,
    action=True,
    states=[State({}, method="POST", expect=302, emit=False)],
)
def wizard_discard():
    _drafts().pop(session.get("sid", ""), None)
    warn("Order entry discarded. Nothing was saved.")
    return redirect(url_for("dashboard.index"))
