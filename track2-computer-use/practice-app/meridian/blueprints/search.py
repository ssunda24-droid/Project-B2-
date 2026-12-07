"""Header quick search."""

from __future__ import annotations

from flask import Blueprint, request

from .. import auth, db
from ..mapmeta import State, mapped
from .common import like, render

bp = Blueprint("search", __name__)


@bp.get("/search")
@auth.any_role
@mapped(
    "search.results",
    title="Search",
    states=[
        State({}, query={"q": "Ashford"}),
        State({"empty": True}, query={"q": "zzzz-no-such-record"}),
    ],
)
def results():
    q = (request.args.get("q") or "").strip()
    groups: dict[str, list] = {}
    if q:
        pat = like(q)
        groups["customers"] = db.query(
            "SELECT id, customer_no, name, status FROM customers WHERE name LIKE ? OR customer_no LIKE ? ORDER BY name LIMIT 20",
            (pat, pat),
        )
        groups["parts"] = db.query(
            "SELECT id, part_no, description, status FROM parts WHERE part_no LIKE ? OR description LIKE ? ORDER BY part_no LIMIT 20",
            (pat, pat),
        )
        groups["orders"] = db.query(
            "SELECT o.id, o.order_no, o.status, c.name AS customer FROM orders o JOIN customers c ON c.id=o.customer_id WHERE o.order_no LIKE ? OR o.po_number LIKE ? OR c.name LIKE ? ORDER BY o.id DESC LIMIT 20",
            (pat, pat, pat),
        )
        groups["invoices"] = db.query(
            "SELECT i.id, i.invoice_no, i.status, c.name AS customer FROM invoices i JOIN customers c ON c.id=i.customer_id WHERE i.invoice_no LIKE ? OR c.name LIKE ? ORDER BY i.id DESC LIMIT 20",
            (pat, pat),
        )
        groups["tickets"] = db.query(
            "SELECT t.id, t.ticket_no, t.status, t.summary, c.name AS customer FROM service_tickets t JOIN customers c ON c.id=t.customer_id WHERE t.ticket_no LIKE ? OR t.summary LIKE ? OR c.name LIKE ? ORDER BY t.id DESC LIMIT 20",
            (pat, pat, pat),
        )
    total = sum(len(v) for v in groups.values())
    empty = bool(q) and total == 0
    return render(
        "search.html", "search.results", {"empty": empty}, q=q, groups=groups, total=total
    )
