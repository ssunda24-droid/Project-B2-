"""Reports: index, sales by region (iframe results), stock below reorder (CSV via POST), invoice aging."""

from __future__ import annotations

import csv
import io
from datetime import date

from flask import Blueprint, Response, request, url_for

from .. import auth, db, rules
from ..mapmeta import State, mapped
from ..specs import Field, FormSpec, fmt_date, parse_date, validate
from .common import render

bp = Blueprint("reports", __name__)

REGION_FORM = FormSpec(
    "sales-by-region-form",
    [
        Field("from", "From", "date", required=True),
        Field("to", "To", "date", required=True),
        Field("region", "Region", "select", options=rules.REGIONS, placeholder="All"),
    ],
    submit_label="Run Report",
)


@bp.get("/reports")
@auth.any_role
@mapped("reports.index", title="Reports", states=[State({})])
def index():
    return render("reports/index.html", "reports.index")


@bp.route("/reports/sales-by-region", methods=["GET", "POST"])
@auth.any_role
@mapped(
    "reports.sales_by_region",
    title="Sales by Region",
    states=[
        State({}),
        State(
            {"results": True},
            method="POST",
            form={"from": "06/01/2026", "to": "09/01/2026", "region": ""},
            via="reports.sales_by_region.run",
        ),
    ],
)
def sales_by_region():
    errors: dict = {}
    values = {"from": fmt_date("2026-06-01"), "to": fmt_date(db.today_iso()), "region": ""}
    frame_url = None
    if request.method == "POST":
        raw, clean, errors = validate(REGION_FORM, request.form)
        values = raw
        if not errors and clean["from"] > clean["to"]:
            errors["to"] = "To must be on or after From"
        if not errors:
            frame_url = url_for(
                "reports.frame_sales_by_region",
                **{"from": clean["from"], "to": clean["to"], "region": clean.get("region") or ""},
            )
    return render(
        "reports/sales_by_region.html",
        "reports.sales_by_region",
        {"results": frame_url is not None},
        spec=REGION_FORM,
        values=values,
        errors=errors,
        frame_url=frame_url,
    )


@bp.get("/reports/frame/sales-by-region")
@auth.any_role
@mapped(
    "reports.frame.sales_by_region",
    kind="frame",
    title="Sales by Region (results)",
    states=[State({}, query={"from": "2026-06-01", "to": "2026-09-01", "region": ""})],
)
def frame_sales_by_region():
    try:
        d_from = parse_date(request.args.get("from")) or "2026-01-01"
        d_to = parse_date(request.args.get("to")) or db.today_iso()
    except ValueError:
        d_from, d_to = "2026-01-01", db.today_iso()
    region = request.args.get("region") or ""
    where = "o.status NOT IN ('Draft','Cancelled') AND o.order_date BETWEEN ? AND ?"
    params: list = [d_from, d_to]
    if region in rules.REGIONS:
        where += " AND c.region = ?"
        params.append(region)
    rows = db.query(
        f"SELECT c.region, COUNT(*) AS orders, COUNT(DISTINCT o.customer_id) AS customers, SUM(o.total) AS total FROM orders o JOIN customers c ON c.id=o.customer_id WHERE {where} GROUP BY c.region ORDER BY total DESC",
        params,
    )
    grand = sum(r["total"] or 0 for r in rows)
    return render(
        "reports/frame_sales_by_region.html",
        "reports.frame.sales_by_region",
        rows=rows,
        grand=grand,
        d_from=d_from,
        d_to=d_to,
        region=region,
    )


def _below_reorder():
    return db.query(
        "SELECT p.id, p.part_no, p.description, pc.name AS category, p.uom, p.on_hand_qty, p.reorder_point, (p.reorder_point - p.on_hand_qty) AS shortfall, p.unit_price FROM parts p JOIN part_categories pc ON pc.id=p.category_id WHERE p.status='Active' AND p.on_hand_qty < p.reorder_point ORDER BY shortfall DESC, p.part_no"
    )


@bp.get("/reports/stock-below-reorder")
@auth.any_role
@mapped("reports.stock_below_reorder", title="Stock Below Reorder Point", states=[State({})])
def stock_below_reorder():
    return render(
        "reports/stock_below_reorder.html", "reports.stock_below_reorder", rows=_below_reorder()
    )


@bp.post("/reports/stock-below-reorder/export")
@auth.any_role
@mapped(
    "reports.stock_below_reorder.export",
    kind="download",
    title="Stock Below Reorder (CSV)",
    states=[State({}, method="POST", expect=200, note="CSV attachment")],
)
def stock_below_reorder_export():
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(
        [
            "part_no",
            "description",
            "category",
            "uom",
            "on_hand_qty",
            "reorder_point",
            "shortfall",
            "unit_price",
        ]
    )
    for r in _below_reorder():
        w.writerow(
            [
                r["part_no"],
                r["description"],
                r["category"],
                r["uom"],
                r["on_hand_qty"],
                r["reorder_point"],
                r["shortfall"],
                f"{r['unit_price']:.2f}",
            ]
        )
    return Response(
        buf.getvalue(),
        mimetype="text/csv",
        headers={
            "Content-Disposition": f"attachment; filename=stock-below-reorder-{db.today_iso()}.csv"
        },
    )


@bp.get("/reports/invoice-aging")
@auth.any_role
@mapped("reports.invoice_aging", title="Invoice Aging", states=[State({})])
def invoice_aging():
    today = date.fromisoformat(db.today_iso())
    rows = db.query(
        "SELECT i.*, c.name AS customer, c.customer_no FROM invoices i JOIN customers c ON c.id=i.customer_id WHERE i.status IN ('Open','Partially Paid') ORDER BY c.name, i.due_date"
    )
    buckets = ["current", "1-30", "31-60", "61-90", "90+"]
    per_customer: dict[int, dict] = {}
    totals = {b: 0.0 for b in buckets}
    totals["total"] = 0.0
    for r in rows:
        due = date.fromisoformat(r["due_date"])
        days = (today - due).days
        b = (
            "current"
            if days <= 0
            else "1-30"
            if days <= 30
            else "31-60"
            if days <= 60
            else "61-90"
            if days <= 90
            else "90+"
        )
        entry = per_customer.setdefault(
            r["customer_id"],
            {
                "customer": r["customer"],
                "customer_no": r["customer_no"],
                "id": r["customer_id"],
                **{k: 0.0 for k in buckets},
                "total": 0.0,
                "count": 0,
            },
        )
        entry[b] = rules.round2(entry[b] + r["balance"])
        entry["total"] = rules.round2(entry["total"] + r["balance"])
        entry["count"] += 1
        totals[b] = rules.round2(totals[b] + r["balance"])
        totals["total"] = rules.round2(totals["total"] + r["balance"])
    lines = sorted(per_customer.values(), key=lambda e: -e["total"])
    return render(
        "reports/invoice_aging.html",
        "reports.invoice_aging",
        lines=lines,
        totals=totals,
        buckets=buckets,
        today=today.isoformat(),
    )
