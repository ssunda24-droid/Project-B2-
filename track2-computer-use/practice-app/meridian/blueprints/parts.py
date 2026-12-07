"""Parts catalog: list (dependent category filters), detail (tabs, stock-adjust modal), form."""

from __future__ import annotations

from flask import Blueprint, abort, redirect, request, url_for

from .. import auth, db, rules
from ..auth import requires_perm
from ..mapmeta import State, mapped
from ..security import is_reload_postback
from ..specs import Column, Field, FormSpec, ListSpec, parse_int, validate
from .common import args_dict, get_or_404, like, ok, paged, render, warn

bp = Blueprint("parts", __name__)
EDIT_ROLES = auth.roles_for("parts.edit")

PART_FORM = FormSpec(
    "part-form",
    [
        Field("part_no", "Part No.", required=True, size=20, maxlength=30),
        Field("description", "Description", required=True, size=60, maxlength=160),
        Field(
            "category_id",
            "Category",
            "select",
            required=True,
            placeholder="-- select --",
            autosubmit=True,
            leads_to=["parts.form"],
        ),
        Field("subcategory_id", "Subcategory", "select", required=True, placeholder="-- select --"),
        Field(
            "uom", "UOM", "select", required=True, options=rules.UOMS, placeholder="-- select --"
        ),
        Field("unit_price", "Unit Price", "currency", required=True, min=0),
        Field("on_hand_qty", "On Hand", "number", min=0, help="initial quantity (new parts only)"),
        Field("reorder_point", "Reorder Point", "number", min=0),
        Field("status", "Status", "select", required=True, options=rules.PART_STATUSES),
        Field(
            "superseded_by_part_id",
            "Superseded By",
            "select",
            placeholder="-- none --",
            help="required when status is Superseded",
        ),
        Field("hazmat", "Hazmat", "checkbox"),
    ],
    submit_label="Save Part",
)

ADJUST_FORM = FormSpec(
    "adjust-stock-form",
    [
        Field(
            "delta", "Delta", "number", required=True, size=8, help="signed quantity, e.g. -3 or 25"
        ),
        Field(
            "reason",
            "Reason",
            "select",
            required=True,
            options=rules.ADJUST_REASONS,
            placeholder="-- select --",
        ),
        Field("note", "Note", "textarea", rows=2),
    ],
    submit_label="Adjust Stock",
)

PART_LIST = ListSpec(
    "parts",
    columns=[
        Column(
            "part_no",
            "Part No.",
            link_endpoint="parts.detail",
            link_param="part_id",
            leads_to="parts.detail",
        ),
        Column("description", "Description"),
        Column("category", "Category"),
        Column("uom", "UOM"),
        Column("unit_price", "Unit Price", fmt="money", align="num"),
        Column("on_hand_qty", "On Hand", fmt="int", align="num"),
        Column("reorder_point", "Reorder Point", fmt="int", align="num"),
        Column("status", "Status", fmt="status"),
    ],
    filters=[
        Field("q", "Search", size=20),
        Field("category", "Category", "select", placeholder="All", autosubmit=True),
        Field("subcategory", "Subcategory", "select", placeholder="All", autosubmit=True),
        Field(
            "status",
            "Status",
            "select",
            options=rules.PART_STATUSES,
            placeholder="All",
            autosubmit=True,
        ),
    ],
    default_sort="part_no",
    sort_map={
        "part_no": "p.part_no",
        "description": "p.description",
        "category": "pc.name",
        "uom": "p.uom",
        "unit_price": "p.unit_price",
        "on_hand_qty": "p.on_hand_qty",
        "reorder_point": "p.reorder_point",
        "status": "p.status",
    },
)

TABS = ["overview", "stock", "where-used"]


def parent_options() -> list[tuple[str, str]]:
    return [
        (str(r["id"]), r["name"])
        for r in db.query(
            "SELECT id, name FROM part_categories WHERE parent_id IS NULL ORDER BY id"
        )
    ]


def child_options(parent_id: int | None) -> list[tuple[str, str]]:
    if parent_id:
        rows = db.query(
            "SELECT id, name FROM part_categories WHERE parent_id = ? ORDER BY id", (parent_id,)
        )
        return [(str(r["id"]), r["name"]) for r in rows]
    rows = db.query(
        "SELECT c.id, c.name, p.name AS parent FROM part_categories c JOIN part_categories p ON p.id = c.parent_id ORDER BY p.id, c.id"
    )
    return [(str(r["id"]), f"{r['parent']} > {r['name']}") for r in rows]


def _int_arg(name: str) -> int | None:
    try:
        v = int(request.args.get(name) or "")
        return v if v > 0 else None
    except ValueError:
        return None


# ---------------------------------------------------------------------------------------
# List
# ---------------------------------------------------------------------------------------
@bp.get("/parts")
@auth.any_role
@mapped(
    "parts.list",
    title="Parts",
    states=[
        State({}),
        State({"empty": True}, query={"q": "zzzz-no-such-part"}),
        State({"category": "selected"}, query={"category": "1"}),
    ],
)
def list_():
    a = args_dict()
    where, params = [], []
    if a.get("q"):
        where.append("(p.part_no LIKE ? OR p.description LIKE ?)")
        params += [like(a["q"]), like(a["q"])]
    category = _int_arg("category")
    subcategory = _int_arg("subcategory")
    if subcategory:
        where.append("p.category_id = ?")
        params.append(subcategory)
    elif category:
        where.append("pc.parent_id = ?")
        params.append(category)
    if a.get("status"):
        where.append("p.status = ?")
        params.append(a["status"])
    rows, pg, sort, direction = paged(
        "parts p JOIN part_categories pc ON pc.id = p.category_id",
        where,
        params,
        PART_LIST,
        select_cols="p.*, pc.name AS category",
        tiebreak="p.id",
    )
    opts = {"category": parent_options(), "subcategory": child_options(category)}
    return render(
        "parts/list.html",
        "parts.list",
        {"empty": pg.total == 0, "category": "selected" if category else None},
        spec=PART_LIST,
        rows=rows,
        pg=pg,
        sort=sort,
        dir=direction,
        args=a,
        opts=opts,
    )


# ---------------------------------------------------------------------------------------
# Detail
# ---------------------------------------------------------------------------------------
def _part_states():
    out = [
        State(
            {"status": s},
            fixture_sql=f"SELECT id AS part_id FROM parts WHERE status='{s}' ORDER BY id",
        )
        for s in rules.PART_STATUSES
    ]
    for tab in TABS[1:]:
        out.append(
            State(
                {"status": "Active", "tab": tab},
                query={"tab": tab},
                fixture_sql="SELECT id AS part_id FROM parts WHERE status='Active' ORDER BY id",
            )
        )
    out.append(
        State(
            {"status": "Active", "modal": "adjust_stock"},
            query={"modal": "adjust_stock"},
            fixture_sql="SELECT id AS part_id FROM parts WHERE status='Active' ORDER BY id",
            roles=EDIT_ROLES,
        )
    )
    return out


def _detail_ctx(
    part,
    tab: str,
    modal: str | None,
    modal_errors: dict | None = None,
    modal_values: dict | None = None,
):
    ctx = {
        "part": part,
        "tab": tab,
        "tabs": TABS,
        "modal": modal,
        "modal_errors": modal_errors or {},
        "modal_values": modal_values or {},
        "adjust_form": ADJUST_FORM,
        "category": db.one(
            "SELECT c.name AS name, p.name AS parent FROM part_categories c JOIN part_categories p ON p.id=c.parent_id WHERE c.id=?",
            (part["category_id"],),
        ),
        "superseded_by": db.one(
            "SELECT id, part_no, description FROM parts WHERE id=?",
            (part["superseded_by_part_id"],),
        )
        if part["superseded_by_part_id"]
        else None,
    }
    if tab == "stock":
        ctx["adjustments"] = db.query(
            "SELECT a.*, u.full_name AS user FROM stock_adjustments a JOIN users u ON u.id=a.user_id WHERE a.part_id=? ORDER BY a.created_at DESC, a.id DESC LIMIT 50",
            (part["id"],),
        )
    elif tab == "where-used":
        ctx["usage"] = db.query(
            "SELECT o.id, o.order_no, o.status, o.order_date, c.name AS customer, l.qty FROM order_lines l JOIN orders o ON o.id=l.order_id JOIN customers c ON c.id=o.customer_id WHERE l.part_id=? ORDER BY o.order_date DESC, o.id DESC LIMIT 50",
            (part["id"],),
        )
        ctx["ticket_usage"] = db.query(
            "SELECT t.id, t.ticket_no, t.status, tp.qty FROM ticket_parts tp JOIN service_tickets t ON t.id=tp.ticket_id WHERE tp.part_id=? ORDER BY t.id DESC LIMIT 50",
            (part["id"],),
        )
    return ctx


@bp.get("/parts/<int:part_id>")
@auth.any_role
@mapped("parts.detail", title="Part", states=_part_states())
def detail(part_id: int):
    part = get_or_404("parts", part_id)
    tab = request.args.get("tab") or "overview"
    if tab not in TABS:
        tab = "overview"
    modal = request.args.get("modal") or None
    if modal == "adjust_stock" and not (part["status"] == "Active" and auth.can("parts.edit")):
        modal = None
    if modal not in (None, "adjust_stock"):
        modal = None
    return render(
        "parts/detail.html",
        "parts.detail",
        {"status": part["status"], "tab": tab if tab != "overview" else None, "modal": modal},
        **_detail_ctx(part, tab, modal),
    )


@bp.post("/parts/<int:part_id>/adjust-stock")
@requires_perm("parts.edit")
@mapped(
    "parts.detail",
    roles=EDIT_ROLES,
    action=True,
    states=[
        State(
            {},
            method="POST",
            fixture_sql="SELECT id AS part_id FROM parts WHERE status='Active' ORDER BY id",
            form={"delta": "1", "reason": "Receipt"},
            expect=302,
            emit=False,
        )
    ],
)
def adjust_stock(part_id: int):
    part = get_or_404("parts", part_id)
    if part["status"] != "Active":
        abort(400, "Only Active parts can be adjusted")
    raw, clean, errors = validate(ADJUST_FORM, request.form)
    delta = None
    if not errors:
        try:
            delta = parse_int(raw.get("delta"))
        except ValueError:
            errors["delta"] = "Delta: enter a whole number"
    alert = None
    if not errors and delta is not None and part["on_hand_qty"] + delta < 0:
        alert = f"Resulting on-hand quantity would be negative ({part['on_hand_qty'] + delta}). No change made."
        errors["delta"] = alert
    if errors:
        ctx = _detail_ctx(part, "overview", "adjust_stock", errors, raw)
        ctx["alert"] = alert
        return render(
            "parts/detail.html",
            "parts.detail",
            {"status": part["status"], "modal": "adjust_stock"},
            **ctx,
        )
    now = db.now_ts()
    db.insert(
        "stock_adjustments",
        {
            "part_id": part_id,
            "delta": delta,
            "reason": clean["reason"],
            "note": clean.get("note"),
            "user_id": auth.current_user_id(),
            "created_at": now,
        },
    )
    db.execute(
        "UPDATE parts SET on_hand_qty = on_hand_qty + ?, updated_at = ? WHERE id = ?",
        (delta, now, part_id),
    )
    db.audit(
        "stock",
        part_id,
        "adjust_stock",
        {"delta": delta, "reason": clean["reason"], "resulting": part["on_hand_qty"] + delta},
    )
    ok(f"Stock adjusted by {delta:+d}.")
    return redirect(url_for("parts.detail", part_id=part_id))


# ---------------------------------------------------------------------------------------
# Create / edit
# ---------------------------------------------------------------------------------------
def _part_form(part=None):
    mode = "edit" if part else "new"
    errors: dict = {}
    if part:
        cat = db.one(
            "SELECT id, parent_id FROM part_categories WHERE id = ?", (part["category_id"],)
        )
        values = dict(part)
        values["category_id"] = str(cat["parent_id"]) if cat else ""
        values["subcategory_id"] = str(part["category_id"])
        values["unit_price"] = f"{part['unit_price']:,.2f}"
        values["superseded_by_part_id"] = str(part["superseded_by_part_id"] or "")
    else:
        values = {"status": "Active", "uom": "EA", "on_hand_qty": "0", "reorder_point": "0"}
    if request.method == "POST":
        raw, clean, errors = validate(
            PART_FORM, request.form, skip={"on_hand_qty"} if part else set()
        )
        values = raw
        if is_reload_postback():
            errors = {}
        else:
            parent_id = _to_int(raw.get("category_id"))
            sub_id = _to_int(raw.get("subcategory_id"))
            if sub_id and "subcategory_id" not in errors:
                sub = db.one(
                    "SELECT id, parent_id FROM part_categories WHERE id = ? AND parent_id IS NOT NULL",
                    (sub_id,),
                )
                if sub is None or (parent_id and sub["parent_id"] != parent_id):
                    errors["subcategory_id"] = "Subcategory must belong to the selected category"
            if raw.get("status") == "Superseded" and not raw.get("superseded_by_part_id"):
                errors["superseded_by_part_id"] = (
                    "Superseded By is required when status is Superseded"
                )
            sup_id = _to_int(raw.get("superseded_by_part_id"))
            if sup_id and (part and sup_id == part["id"]):
                errors["superseded_by_part_id"] = "A part cannot supersede itself"
            if not errors:
                dup = db.one(
                    "SELECT id FROM parts WHERE part_no = ? AND id <> ?",
                    (clean["part_no"], part["id"] if part else 0),
                )
                if dup:
                    errors["part_no"] = "Part No. already exists"
            if not errors:
                now = db.now_ts()
                data = {
                    "part_no": clean["part_no"],
                    "description": clean["description"],
                    "category_id": sub_id,
                    "uom": clean["uom"],
                    "unit_price": rules.round2(clean["unit_price"]),
                    "reorder_point": int(clean.get("reorder_point") or 0),
                    "status": clean["status"],
                    "superseded_by_part_id": sup_id if clean["status"] == "Superseded" else None,
                    "hazmat": int(clean.get("hazmat") or 0),
                    "updated_at": now,
                }
                if part:
                    db.update("parts", part["id"], data)
                    db.audit(
                        "part",
                        part["id"],
                        "update",
                        {
                            "changed": sorted(
                                k for k in data if k != "updated_at" and data[k] != part[k]
                            )
                        },
                    )
                    ok("Part updated.")
                    return redirect(url_for("parts.detail", part_id=part["id"]))
                data.update({"on_hand_qty": int(clean.get("on_hand_qty") or 0), "created_at": now})
                pid = db.insert("parts", data)
                db.audit("part", pid, "create", {"part_no": data["part_no"]})
                ok(f"Part {data['part_no']} created.")
                return redirect(url_for("parts.detail", part_id=pid))
    parent_id = _to_int(values.get("category_id"))
    opts = {
        "category_id": parent_options(),
        "subcategory_id": child_options(parent_id),
        "superseded_by_part_id": [
            (str(r["id"]), f"{r['part_no']} {r['description']}")
            for r in db.query(
                "SELECT id, part_no, description FROM parts WHERE status='Active' AND id <> ? ORDER BY part_no",
                (part["id"] if part else 0,),
            )
        ],
    }
    return render(
        "parts/form.html",
        "parts.form",
        {"mode": mode, "validation": "error" if errors else None},
        spec=PART_FORM,
        values=values,
        errors=errors,
        mode=mode,
        part=part,
        opts=opts,
    )


def _to_int(v) -> int | None:
    try:
        return int(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


@bp.route("/parts/new", methods=["GET", "POST"])
@requires_perm("parts.edit")
@mapped(
    "parts.form",
    roles=EDIT_ROLES,
    title="Part",
    states=[
        State({"mode": "new"}),
        State(
            {"mode": "new", "validation": "error"},
            method="POST",
            form={"part_no": "", "description": "x", "status": "Active", "uom": "EA"},
            via="parts.form.save",
        ),
    ],
)
def new():
    return _part_form(None)


@bp.route("/parts/<int:part_id>/edit", methods=["GET", "POST"])
@requires_perm("parts.edit")
@mapped(
    "parts.form",
    roles=EDIT_ROLES,
    title="Part",
    states=[
        State(
            {"mode": "edit"},
            fixture_sql="SELECT id AS part_id FROM parts WHERE status='Active' ORDER BY id",
        ),
        State(
            {"mode": "edit", "validation": "error"},
            method="POST",
            fixture_sql="SELECT id AS part_id FROM parts WHERE status='Active' ORDER BY id",
            form={"part_no": "", "description": "x", "status": "Active", "uom": "EA"},
            via="parts.form.save",
        ),
    ],
)
def edit(part_id: int):
    part = get_or_404("parts", part_id)
    if request.method == "GET" and part["status"] != "Active":
        warn("Note: this part is not Active.")
    return _part_form(part)
