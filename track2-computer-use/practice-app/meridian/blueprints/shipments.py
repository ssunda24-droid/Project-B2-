"""Shipments: list, new (checkbox table of open lines), detail (mark shipped modal, delivered)."""

from __future__ import annotations

from flask import Blueprint, abort, redirect, request, url_for

from .. import auth, db, rules
from ..auth import requires_perm
from ..mapmeta import State, mapped
from ..specs import Column, Field, FormSpec, ListSpec, parse_date, parse_int, validate
from .common import args_dict, get_or_404, like, ok, paged, render, warn

bp = Blueprint("shipments", __name__)
SHIP_ROLES = auth.roles_for("shipments.edit")

SHIPMENT_LIST = ListSpec(
    "shipments",
    columns=[
        Column(
            "shipment_no",
            "Shipment No.",
            link_endpoint="shipments.detail",
            link_param="shipment_id",
            leads_to="shipments.detail",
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
        Column("carrier", "Carrier"),
        Column("status", "Status", fmt="status"),
        Column("ship_date", "Ship Date", fmt="date"),
        Column("created_at", "Created", fmt="datetime"),
    ],
    filters=[
        Field("q", "Search", size=18),
        Field(
            "status",
            "Status",
            "select",
            options=rules.SHIPMENT_STATUSES,
            placeholder="All",
            autosubmit=True,
        ),
    ],
    default_sort="created_at",
    default_dir="desc",
    sort_map={
        "shipment_no": "s.shipment_no",
        "order_no": "o.order_no",
        "customer": "c.name",
        "carrier": "s.carrier",
        "status": "s.status",
        "ship_date": "s.ship_date",
        "created_at": "s.created_at",
    },
)

NEW_FORM = FormSpec(
    "shipment-form",
    [
        Field(
            "carrier",
            "Carrier",
            "select",
            required=True,
            options=rules.CARRIERS,
            placeholder="-- select --",
        ),
        Field("notes", "Notes", "textarea", rows=2),
    ],
    submit_label="Create Shipment",
)

SHIP_FORM = FormSpec(
    "mark-shipped-form",
    [
        Field(
            "carrier",
            "Carrier",
            "select",
            required=True,
            options=rules.CARRIERS,
            placeholder="-- select --",
        ),
        Field("tracking_no", "Tracking No.", size=24, maxlength=40),
        Field("ship_date", "Ship Date", "date", required=True),
    ],
    submit_label="Mark Shipped",
)


def open_lines(order_id: int):
    return db.query(
        "SELECT l.*, p.part_no, p.description, p.uom, (l.qty - l.qty_shipped) AS remaining FROM order_lines l JOIN parts p ON p.id=l.part_id WHERE l.order_id=? AND l.qty > l.qty_shipped ORDER BY l.line_no",
        (order_id,),
    )


def refresh_order_after_ship(order_id: int) -> bool:
    """Order becomes Shipped when every line is fully covered by Shipped/Delivered shipments."""
    order = db.one("SELECT * FROM orders WHERE id=?", (order_id,))
    if order is None or order["status"] not in ("Approved", "Picking"):
        return False
    rows = db.query(
        "SELECT l.id, l.qty, COALESCE((SELECT SUM(sl.qty) FROM shipment_lines sl JOIN shipments s ON s.id=sl.shipment_id WHERE sl.order_line_id=l.id AND s.status IN ('Shipped','Delivered')), 0) AS covered FROM order_lines l WHERE l.order_id=?",
        (order_id,),
    )
    if rows and all(r["covered"] >= r["qty"] for r in rows):
        now = db.now_ts()
        db.execute(
            "UPDATE orders SET status='Shipped', shipped_at=?, updated_at=? WHERE id=?",
            (now, now, order_id),
        )
        return True
    return False


# ---------------------------------------------------------------------------------------
@bp.get("/shipments")
@auth.any_role
@mapped(
    "shipments.list",
    title="Shipments",
    states=[State({}), State({"empty": True}, query={"q": "zzzz-no-such-shipment"})],
)
def list_():
    a = args_dict()
    where, params = [], []
    if a.get("q"):
        where.append(
            "(s.shipment_no LIKE ? OR o.order_no LIKE ? OR c.name LIKE ? OR s.tracking_no LIKE ?)"
        )
        params += [like(a["q"])] * 4
    if a.get("status"):
        where.append("s.status = ?")
        params.append(a["status"])
    rows, pg, sort, direction = paged(
        "shipments s JOIN orders o ON o.id=s.order_id JOIN customers c ON c.id=o.customer_id",
        where,
        params,
        SHIPMENT_LIST,
        select_cols="s.*, o.order_no, c.name AS customer",
        tiebreak="s.id",
    )
    return render(
        "shipments/list.html",
        "shipments.list",
        {"empty": pg.total == 0},
        spec=SHIPMENT_LIST,
        rows=rows,
        pg=pg,
        sort=sort,
        dir=direction,
        args=a,
    )


NEW_FIXTURE = "SELECT o.id AS order_id FROM orders o WHERE o.status IN ('Approved','Picking') AND EXISTS (SELECT 1 FROM order_lines l WHERE l.order_id=o.id AND l.qty > l.qty_shipped) ORDER BY o.id"


@bp.route("/orders/<int:order_id>/shipments/new", methods=["GET", "POST"])
@requires_perm("shipments.edit")
@mapped(
    "shipments.new",
    roles=SHIP_ROLES,
    title="New Shipment",
    states=[
        State({}, fixture_sql=NEW_FIXTURE),
        State(
            {"validation": "error"},
            method="POST",
            fixture_sql=NEW_FIXTURE,
            form={"carrier": "UPS"},
            via="shipments.new.create",
            note="no lines selected",
        ),
    ],
)
def new(order_id: int):
    order = get_or_404("orders", order_id)
    if order["status"] not in rules.SHIPPABLE_STATUSES:
        warn(
            f"Shipments can only be created for Approved or Picking orders (this order is {order['status']})."
        )
        return redirect(url_for("orders.detail", order_id=order_id))
    lines = open_lines(order_id)
    if not lines:
        warn("All lines of this order are already covered by shipments.")
        return redirect(url_for("orders.detail", order_id=order_id))
    customer = db.one("SELECT * FROM customers WHERE id=?", (order["customer_id"],))
    errors: dict = {}
    values: dict = {"carrier": "", "notes": ""}
    selected: dict[int, str] = {}
    if request.method == "POST":
        raw, clean, errors = validate(NEW_FORM, request.form)
        values = raw
        picked: list[tuple] = []
        for ln in lines:
            if request.form.get(f"line_{ln['id']}"):
                qty_raw = request.form.get(f"qty_{ln['id']}") or ""
                selected[ln["id"]] = qty_raw
                try:
                    qty = parse_int(qty_raw)
                except ValueError:
                    qty = None
                if qty is None or qty < 1 or qty > ln["remaining"]:
                    errors[f"qty_{ln['id']}"] = (
                        f"Line {ln['line_no']}: qty must be between 1 and {ln['remaining']}"
                    )
                else:
                    picked.append((ln, qty))
        if not picked and not any(k.startswith("qty_") for k in errors):
            errors["lines"] = "Select at least one line to ship"
        if not errors:
            now = db.now_ts()
            sid = db.insert(
                "shipments",
                {
                    "shipment_no": db.next_number("shipments"),
                    "order_id": order_id,
                    "carrier": clean["carrier"],
                    "tracking_no": None,
                    "status": "Planned",
                    "ship_date": None,
                    "notes": clean.get("notes"),
                    "created_by": auth.current_user_id(),
                    "created_at": now,
                },
            )
            for ln, qty in picked:
                db.insert(
                    "shipment_lines", {"shipment_id": sid, "order_line_id": ln["id"], "qty": qty}
                )
                db.execute(
                    "UPDATE order_lines SET qty_shipped = qty_shipped + ? WHERE id = ?",
                    (qty, ln["id"]),
                )
            if order["status"] == "Approved":
                db.execute(
                    "UPDATE orders SET status='Picking', updated_at=? WHERE id=?", (now, order_id)
                )
            else:
                db.execute("UPDATE orders SET updated_at=? WHERE id=?", (now, order_id))
            db.audit(
                "shipment",
                sid,
                "create",
                {"order_id": order_id, "lines": [[ln["id"], qty] for ln, qty in picked]},
            )
            ok("Shipment created (Planned).")
            return redirect(url_for("shipments.detail", shipment_id=sid))
    return render(
        "shipments/new.html",
        "shipments.new",
        {"validation": "error" if errors else None},
        order=order,
        customer=customer,
        lines=lines,
        spec=NEW_FORM,
        values=values,
        errors=errors,
        selected=selected,
    )


def _ship_states():
    out = [
        State(
            {"status": s},
            fixture_sql=f"SELECT id AS shipment_id FROM shipments WHERE status='{s}' ORDER BY id",
        )
        for s in rules.SHIPMENT_STATUSES
    ]
    out.append(
        State(
            {"status": "Planned", "modal": "mark_shipped"},
            query={"modal": "mark_shipped"},
            fixture_sql="SELECT id AS shipment_id FROM shipments WHERE status='Planned' ORDER BY id",
            roles=SHIP_ROLES,
        )
    )
    return out


def _detail_ctx(sh, modal, modal_errors=None, modal_values=None):
    order = db.one("SELECT * FROM orders WHERE id=?", (sh["order_id"],))
    return {
        "shipment": sh,
        "order": order,
        "customer": db.one("SELECT * FROM customers WHERE id=?", (order["customer_id"],)),
        "ship_to": db.one("SELECT * FROM addresses WHERE id=?", (order["ship_to_address_id"],))
        if order["ship_to_address_id"]
        else None,
        "lines": db.query(
            "SELECT sl.qty, l.line_no, p.part_no, p.description, p.uom FROM shipment_lines sl JOIN order_lines l ON l.id=sl.order_line_id JOIN parts p ON p.id=l.part_id WHERE sl.shipment_id=? ORDER BY l.line_no",
            (sh["id"],),
        ),
        "creator": db.one("SELECT full_name FROM users WHERE id=?", (sh["created_by"],)),
        "modal": modal,
        "modal_errors": modal_errors or {},
        "modal_values": modal_values
        or {"carrier": sh["carrier"], "tracking_no": sh["tracking_no"] or "", "ship_date": ""},
        "ship_form": SHIP_FORM,
    }


@bp.get("/shipments/<int:shipment_id>")
@auth.any_role
@mapped("shipments.detail", title="Shipment", states=_ship_states())
def detail(shipment_id: int):
    sh = get_or_404("shipments", shipment_id)
    modal = request.args.get("modal") or None
    if modal == "mark_shipped" and not (sh["status"] == "Planned" and auth.can("shipments.edit")):
        modal = None
    if modal not in (None, "mark_shipped"):
        modal = None
    ctx = _detail_ctx(sh, modal)
    if modal:
        ctx["modal_values"]["ship_date"] = _fmt_today()
    return render(
        "shipments/detail.html", "shipments.detail", {"status": sh["status"], "modal": modal}, **ctx
    )


def _fmt_today() -> str:
    from ..specs import fmt_date

    return fmt_date(db.today_iso())


@bp.post("/shipments/<int:shipment_id>/ship")
@requires_perm("shipments.edit")
@mapped(
    "shipments.detail",
    roles=SHIP_ROLES,
    action=True,
    states=[
        State(
            {},
            method="POST",
            fixture_sql="SELECT id AS shipment_id FROM shipments WHERE status='Planned' ORDER BY id",
            form={"carrier": "UPS", "tracking_no": "1Z999", "ship_date": "09/01/2026"},
            expect=302,
            emit=False,
        )
    ],
)
def ship(shipment_id: int):
    sh = get_or_404("shipments", shipment_id)
    if sh["status"] != "Planned":
        abort(400, "Shipment is not Planned")
    raw, clean, errors = validate(SHIP_FORM, request.form)
    if errors:
        return render(
            "shipments/detail.html",
            "shipments.detail",
            {"status": sh["status"], "modal": "mark_shipped"},
            **_detail_ctx(sh, "mark_shipped", errors, raw),
        )
    ship_date = clean["ship_date"] or parse_date(_fmt_today())
    db.execute(
        "UPDATE shipments SET status='Shipped', carrier=?, tracking_no=?, ship_date=? WHERE id=?",
        (clean["carrier"], clean.get("tracking_no"), ship_date, shipment_id),
    )
    order_shipped = refresh_order_after_ship(sh["order_id"])
    db.audit(
        "shipment",
        shipment_id,
        "ship",
        {"order_id": sh["order_id"], "carrier": clean["carrier"], "order_shipped": order_shipped},
    )
    ok("Shipment marked as Shipped." + (" The order is now Shipped." if order_shipped else ""))
    return redirect(url_for("shipments.detail", shipment_id=shipment_id))


@bp.post("/shipments/<int:shipment_id>/deliver")
@requires_perm("shipments.edit")
@mapped(
    "shipments.detail",
    roles=SHIP_ROLES,
    action=True,
    states=[
        State(
            {},
            method="POST",
            fixture_sql="SELECT id AS shipment_id FROM shipments WHERE status='Shipped' ORDER BY id",
            expect=302,
            emit=False,
        )
    ],
)
def deliver(shipment_id: int):
    sh = get_or_404("shipments", shipment_id)
    if sh["status"] != "Shipped":
        abort(400, "Shipment is not Shipped")
    db.execute("UPDATE shipments SET status='Delivered' WHERE id=?", (shipment_id,))
    db.audit("shipment", shipment_id, "update", {"status": "Delivered"})
    ok("Shipment marked as Delivered.")
    return redirect(url_for("shipments.detail", shipment_id=shipment_id))
