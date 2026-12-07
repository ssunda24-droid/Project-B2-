"""Invoices: list, create from a Shipped order, detail (record payment / void modals)."""

from __future__ import annotations

from flask import Blueprint, abort, redirect, request, url_for

from .. import auth, db, rules
from ..auth import requires_perm
from ..mapmeta import State, mapped
from ..specs import Column, Field, FormSpec, ListSpec, fmt_date, validate
from .common import args_dict, get_or_404, like, ok, paged, render, warn

bp = Blueprint("invoices", __name__)
INV_ROLES = auth.roles_for("invoices.edit")

INVOICE_LIST = ListSpec(
    "invoices",
    columns=[
        Column(
            "invoice_no",
            "Invoice No.",
            link_endpoint="invoices.detail",
            link_param="invoice_id",
            leads_to="invoices.detail",
        ),
        Column(
            "order_no",
            "Order No.",
            link_endpoint="orders.detail",
            link_param="order_id",
            link_key="order_id",
            link_mid="order",
            leads_to="orders.detail",
        ),
        Column("customer", "Customer"),
        Column("issue_date", "Issue Date", fmt="date"),
        Column("due_date", "Due Date", fmt="date"),
        Column("amount", "Amount", fmt="money", align="num"),
        Column("balance", "Balance", fmt="money", align="num"),
        Column("status", "Status", fmt="status"),
    ],
    filters=[
        Field("q", "Search", size=18),
        Field(
            "status",
            "Status",
            "select",
            options=rules.INVOICE_STATUSES,
            placeholder="All",
            autosubmit=True,
        ),
        Field("overdue", "Overdue only", "checkbox", autosubmit=True),
    ],
    default_sort="issue_date",
    default_dir="desc",
    sort_map={
        "invoice_no": "i.invoice_no",
        "order_no": "o.order_no",
        "customer": "c.name",
        "issue_date": "i.issue_date",
        "due_date": "i.due_date",
        "amount": "i.amount",
        "balance": "i.balance",
        "status": "i.status",
    },
)

NEW_FORM = FormSpec(
    "invoice-form",
    [Field("issue_date", "Issue Date", "date", required=True)],
    submit_label="Create Invoice",
)
PAYMENT_FORM = FormSpec(
    "payment-form",
    [
        Field("amount", "Amount", "currency", required=True),
        Field(
            "method",
            "Method",
            "select",
            required=True,
            options=rules.PAY_METHODS,
            placeholder="-- select --",
        ),
        Field("paid_on", "Paid On", "date", required=True),
        Field("reference", "Reference", size=24, maxlength=40),
    ],
    submit_label="Record Payment",
)
VOID_FORM = FormSpec(
    "void-form",
    [Field("reason", "Reason", "textarea", required=True, rows=2)],
    submit_label="Void Invoice",
)

NEW_FIXTURE = "SELECT o.id AS order_id FROM orders o WHERE o.status='Shipped' AND NOT EXISTS (SELECT 1 FROM invoices i WHERE i.order_id=o.id AND i.status<>'Void') ORDER BY o.id"


@bp.get("/invoices")
@auth.any_role
@mapped(
    "invoices.list",
    title="Invoices",
    states=[State({}), State({"empty": True}, query={"q": "zzzz-no-such-invoice"})],
)
def list_():
    a = args_dict()
    where, params = [], []
    if a.get("q"):
        where.append("(i.invoice_no LIKE ? OR o.order_no LIKE ? OR c.name LIKE ?)")
        params += [like(a["q"])] * 3
    if a.get("status"):
        where.append("i.status = ?")
        params.append(a["status"])
    if a.get("overdue"):
        where.append("i.status IN ('Open','Partially Paid') AND i.due_date < ?")
        params.append(db.today_iso())
    rows, pg, sort, direction = paged(
        "invoices i JOIN orders o ON o.id=i.order_id JOIN customers c ON c.id=i.customer_id",
        where,
        params,
        INVOICE_LIST,
        select_cols="i.*, o.order_no, c.name AS customer",
        tiebreak="i.id",
    )
    return render(
        "invoices/list.html",
        "invoices.list",
        {"empty": pg.total == 0},
        spec=INVOICE_LIST,
        rows=rows,
        pg=pg,
        sort=sort,
        dir=direction,
        args=a,
    )


@bp.route("/orders/<int:order_id>/invoice/new", methods=["GET", "POST"])
@requires_perm("invoices.edit")
@mapped(
    "invoices.new",
    roles=INV_ROLES,
    title="New Invoice",
    states=[
        State({}, fixture_sql=NEW_FIXTURE),
        State(
            {"validation": "error"},
            method="POST",
            fixture_sql=NEW_FIXTURE,
            form={"issue_date": "not-a-date"},
            via="invoices.new.create",
        ),
    ],
)
def new(order_id: int):
    order = get_or_404("orders", order_id)
    if order["status"] not in rules.INVOICEABLE_STATUSES:
        warn(f"Invoices can only be created for Shipped orders (this order is {order['status']}).")
        return redirect(url_for("orders.detail", order_id=order_id))
    customer = db.one("SELECT * FROM customers WHERE id=?", (order["customer_id"],))
    errors: dict = {}
    values = {"issue_date": fmt_date(db.today_iso())}
    if request.method == "POST":
        raw, clean, errors = validate(NEW_FORM, request.form)
        values = raw
        if not errors:
            issue = clean["issue_date"]
            now = db.now_ts()
            iid = db.insert(
                "invoices",
                {
                    "invoice_no": db.next_number("invoices"),
                    "order_id": order_id,
                    "customer_id": order["customer_id"],
                    "issue_date": issue,
                    "due_date": rules.due_date(issue, customer["payment_terms"]),
                    "amount": order["total"],
                    "balance": order["total"],
                    "status": "Open",
                    "void_reason": None,
                    "created_by": auth.current_user_id(),
                    "created_at": now,
                },
            )
            db.execute(
                "UPDATE orders SET status='Invoiced', updated_at=? WHERE id=?", (now, order_id)
            )
            db.audit("invoice", iid, "create", {"order_id": order_id, "amount": order["total"]})
            ok("Invoice created.")
            return redirect(url_for("invoices.detail", invoice_id=iid))
    try:
        from ..specs import parse_date

        preview_due = rules.due_date(
            parse_date(values.get("issue_date")) or db.today_iso(), customer["payment_terms"]
        )
    except ValueError:
        preview_due = None
    return render(
        "invoices/new.html",
        "invoices.new",
        {"validation": "error" if errors else None},
        order=order,
        customer=customer,
        spec=NEW_FORM,
        values=values,
        errors=errors,
        preview_due=preview_due,
    )


def _inv_states():
    out = [
        State(
            {"status": s},
            fixture_sql=f"SELECT id AS invoice_id FROM invoices WHERE status='{s}' ORDER BY id",
        )
        for s in rules.INVOICE_STATUSES
    ]
    for s in ("Open", "Partially Paid"):
        out.append(
            State(
                {"status": s, "modal": "record_payment"},
                query={"modal": "record_payment"},
                fixture_sql=f"SELECT id AS invoice_id FROM invoices WHERE status='{s}' ORDER BY id",
                roles=INV_ROLES,
            )
        )
    out.append(
        State(
            {"status": "Open", "modal": "void"},
            query={"modal": "void"},
            fixture_sql="SELECT i.id AS invoice_id FROM invoices i WHERE i.status='Open' AND NOT EXISTS (SELECT 1 FROM payments p WHERE p.invoice_id=i.id) ORDER BY i.id",
            roles=INV_ROLES,
        )
    )
    return out


def _detail_ctx(inv, modal, modal_errors=None, modal_values=None):
    payments = db.query(
        "SELECT p.*, u.full_name AS recorded FROM payments p JOIN users u ON u.id=p.recorded_by WHERE p.invoice_id=? ORDER BY p.paid_on, p.id",
        (inv["id"],),
    )
    order = db.one("SELECT * FROM orders WHERE id=?", (inv["order_id"],))
    return {
        "invoice": inv,
        "order": order,
        "customer": db.one("SELECT * FROM customers WHERE id=?", (inv["customer_id"],)),
        "payments": payments,
        "has_payments": bool(payments),
        "overdue": inv["status"] in ("Open", "Partially Paid") and inv["due_date"] < db.today_iso(),
        "modal": modal,
        "modal_errors": modal_errors or {},
        "modal_values": modal_values
        or {
            "amount": f"{inv['balance']:,.2f}",
            "paid_on": fmt_date(db.today_iso()),
            "method": "",
            "reference": "",
        },
        "payment_form": PAYMENT_FORM,
        "void_form": VOID_FORM,
    }


def _can_void(inv, has_payments: bool) -> bool:
    return inv["status"] == "Open" and not has_payments and auth.can("invoices.edit")


@bp.get("/invoices/<int:invoice_id>")
@auth.any_role
@mapped("invoices.detail", title="Invoice", states=_inv_states())
def detail(invoice_id: int):
    inv = get_or_404("invoices", invoice_id)
    modal = request.args.get("modal") or None
    has_payments = bool(db.one("SELECT id FROM payments WHERE invoice_id=?", (invoice_id,)))
    if modal == "record_payment" and not (
        inv["status"] in ("Open", "Partially Paid") and auth.can("invoices.edit")
    ):
        modal = None
    elif modal == "void" and not _can_void(inv, has_payments):
        modal = None
    elif modal not in (None, "record_payment", "void"):
        modal = None
    return render(
        "invoices/detail.html",
        "invoices.detail",
        {"status": inv["status"], "modal": modal},
        **_detail_ctx(inv, modal),
    )


@bp.post("/invoices/<int:invoice_id>/payments")
@requires_perm("invoices.edit")
@mapped(
    "invoices.detail",
    roles=INV_ROLES,
    action=True,
    states=[
        State(
            {},
            method="POST",
            fixture_sql="SELECT id AS invoice_id FROM invoices WHERE status='Open' ORDER BY id",
            form={"amount": "1.00", "method": "Check", "paid_on": "09/01/2026"},
            expect=302,
            emit=False,
        )
    ],
)
def record_payment(invoice_id: int):
    inv = get_or_404("invoices", invoice_id)
    if inv["status"] not in ("Open", "Partially Paid"):
        abort(400, "Invoice does not accept payments")
    raw, clean, errors = validate(PAYMENT_FORM, request.form)
    amount = clean.get("amount")
    if not errors and (
        amount is None or amount <= 0 or amount > rules.round2(inv["balance"]) + 1e-9
    ):
        errors["amount"] = (
            f"Amount must be greater than 0 and at most the balance ({inv['balance']:,.2f})"
        )
    if errors:
        return render(
            "invoices/detail.html",
            "invoices.detail",
            {"status": inv["status"], "modal": "record_payment"},
            **_detail_ctx(inv, "record_payment", errors, raw),
        )
    now = db.now_ts()
    pid = db.insert(
        "payments",
        {
            "invoice_id": invoice_id,
            "amount": rules.round2(amount),
            "method": clean["method"],
            "paid_on": clean["paid_on"],
            "reference": clean.get("reference"),
            "recorded_by": auth.current_user_id(),
            "created_at": now,
        },
    )
    balance = rules.round2(inv["balance"] - amount)
    status = "Paid" if balance == 0 else "Partially Paid"
    db.execute("UPDATE invoices SET balance=?, status=? WHERE id=?", (balance, status, invoice_id))
    db.audit(
        "payment",
        pid,
        "payment",
        {
            "invoice_id": invoice_id,
            "amount": rules.round2(amount),
            "balance": balance,
            "status": status,
        },
    )
    ok(f"Payment of {amount:,.2f} recorded. Invoice is {status}.")
    return redirect(url_for("invoices.detail", invoice_id=invoice_id))


@bp.post("/invoices/<int:invoice_id>/void")
@requires_perm("invoices.edit")
@mapped(
    "invoices.detail",
    roles=INV_ROLES,
    action=True,
    states=[
        State(
            {},
            method="POST",
            fixture_sql="SELECT i.id AS invoice_id FROM invoices i WHERE i.status='Open' AND NOT EXISTS (SELECT 1 FROM payments p WHERE p.invoice_id=i.id) ORDER BY i.id",
            form={"reason": "Duplicate"},
            expect=302,
            emit=False,
        )
    ],
)
def void(invoice_id: int):
    inv = get_or_404("invoices", invoice_id)
    has_payments = bool(db.one("SELECT id FROM payments WHERE invoice_id=?", (invoice_id,)))
    if not _can_void(inv, has_payments):
        abort(400, "Invoice cannot be voided (already paid, voided, or has payments)")
    reason = (request.form.get("reason") or "").strip()
    if not reason:
        return render(
            "invoices/detail.html",
            "invoices.detail",
            {"status": inv["status"], "modal": "void"},
            **_detail_ctx(inv, "void", {"reason": "Reason is required"}, {"reason": reason}),
        )
    now = db.now_ts()
    db.execute("UPDATE invoices SET status='Void', void_reason=? WHERE id=?", (reason, invoice_id))
    db.execute(
        "UPDATE orders SET status='Shipped', updated_at=? WHERE id=? AND status='Invoiced'",
        (now, inv["order_id"]),
    )
    db.audit("invoice", invoice_id, "void", {"reason": reason, "order_id": inv["order_id"]})
    ok("Invoice voided; the order is Shipped again.")
    return redirect(url_for("invoices.detail", invoice_id=invoice_id))
