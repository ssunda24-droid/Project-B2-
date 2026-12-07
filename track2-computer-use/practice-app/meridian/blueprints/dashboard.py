"""Dashboard (home page after login)."""

from __future__ import annotations

from flask import Blueprint, redirect, url_for

from .. import auth, db
from ..mapmeta import State, mapped
from .common import render

bp = Blueprint("dashboard", __name__)


@bp.get("/")
@mapped("dashboard", states=[State({}, expect=302, emit=False)])
def root():
    return redirect(url_for("dashboard.index"))


@bp.get("/dashboard")
@auth.any_role
@mapped("dashboard", title="Dashboard", states=[State({})])
def index():
    today = db.today_iso()
    kpis = {
        "open_orders": db.scalar(
            "SELECT COUNT(*) FROM orders WHERE status IN ('Submitted','Approved','On Hold','Picking')"
        ),
        "open_tickets": db.scalar(
            "SELECT COUNT(*) FROM service_tickets WHERE status NOT IN ('Resolved','Closed')"
        ),
        "overdue_invoices": db.scalar(
            "SELECT COUNT(*) FROM invoices WHERE status IN ('Open','Partially Paid') AND due_date < ?",
            (today,),
        ),
        "below_reorder": db.scalar(
            "SELECT COUNT(*) FROM parts WHERE status='Active' AND on_hand_qty < reorder_point"
        ),
    }
    recent_orders = db.query(
        "SELECT o.id, o.order_no, o.status, o.order_date, o.total, c.name AS customer FROM orders o JOIN customers c ON c.id=o.customer_id ORDER BY o.order_date DESC, o.id DESC LIMIT 8"
    )
    uid = auth.current_user_id()
    my_tickets = db.query(
        "SELECT t.id, t.ticket_no, t.priority, t.status, t.summary, c.name AS customer FROM service_tickets t JOIN customers c ON c.id=t.customer_id WHERE t.status NOT IN ('Closed') AND (t.assigned_to = ? OR t.created_by = ?) ORDER BY t.priority, t.opened_at DESC LIMIT 8",
        (uid, uid),
    )
    if not my_tickets:
        my_tickets = db.query(
            "SELECT t.id, t.ticket_no, t.priority, t.status, t.summary, c.name AS customer FROM service_tickets t JOIN customers c ON c.id=t.customer_id WHERE t.status = 'New' ORDER BY t.priority, t.opened_at DESC LIMIT 8"
        )
    return render(
        "dashboard.html",
        "dashboard",
        kpis=kpis,
        recent_orders=recent_orders,
        my_tickets=my_tickets,
        today=today,
    )
