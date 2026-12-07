"""Service tickets: list, form (customer -> reload -> site address + contact), detail with notes."""

from __future__ import annotations

from flask import Blueprint, abort, redirect, request, url_for

from .. import auth, db, rules
from ..auth import requires_perm
from ..mapmeta import State, mapped
from ..security import is_reload_postback
from ..specs import Column, Field, FormSpec, ListSpec, parse_int, validate
from .common import args_dict, get_or_404, like, ok, paged, render, user_options

bp = Blueprint("tickets", __name__)
EDIT_ROLES = auth.roles_for("tickets.edit")
WORK_ROLES = auth.roles_for("tickets.work")
NOTE_ROLES = auth.roles_for("tickets.note")

TICKET_FORM = FormSpec(
    "ticket-form",
    [
        Field(
            "customer_id",
            "Customer",
            "select",
            required=True,
            placeholder="-- select customer --",
            autosubmit=True,
            leads_to=["tickets.form"],
        ),
        Field("site_address_id", "Site Address", "select", placeholder="-- select --"),
        Field("contact_id", "Contact", "select", placeholder="-- select --"),
        Field("part_id", "Part", "select", placeholder="-- none --"),
        Field(
            "priority",
            "Priority",
            "select",
            required=True,
            options=rules.TICKET_PRIORITIES,
            placeholder="-- select --",
        ),
        Field("summary", "Summary", required=True, size=60, maxlength=160),
        Field("description", "Description", "textarea", rows=4),
    ],
    submit_label="Save Ticket",
)

TICKET_LIST = ListSpec(
    "tickets",
    columns=[
        Column(
            "ticket_no",
            "Ticket No.",
            link_endpoint="tickets.detail",
            link_param="ticket_id",
            leads_to="tickets.detail",
        ),
        Column("customer", "Customer"),
        Column("priority", "Priority"),
        Column("status", "Status", fmt="status"),
        Column("summary", "Summary"),
        Column("assignee", "Assignee"),
        Column("opened_at", "Opened", fmt="datetime"),
    ],
    filters=[
        Field("q", "Search", size=18),
        Field(
            "status",
            "Status",
            "select",
            options=rules.TICKET_STATUSES,
            placeholder="All",
            autosubmit=True,
        ),
        Field(
            "priority",
            "Priority",
            "select",
            options=rules.TICKET_PRIORITIES,
            placeholder="All",
            autosubmit=True,
        ),
        Field("assignee", "Assignee", "select", placeholder="All", autosubmit=True),
        Field("mine", "My tickets only", "checkbox", autosubmit=True),
    ],
    default_sort="opened_at",
    default_dir="desc",
    sort_map={
        "ticket_no": "t.ticket_no",
        "customer": "c.name",
        "priority": "t.priority",
        "status": "t.status",
        "summary": "t.summary",
        "assignee": "u.full_name",
        "opened_at": "t.opened_at",
    },
)

ASSIGN_FORM = FormSpec(
    "assign-form",
    [
        Field(
            "assigned_to",
            "Assignee",
            "select",
            required=True,
            placeholder="-- select technician --",
        )
    ],
    submit_label="Assign",
)
PARTS_FORM = FormSpec(
    "request-parts-form",
    [
        Field("part_id", "Part", "select", required=True, placeholder="-- select part --"),
        Field("qty", "Qty", "number", required=True, size=6, min=1),
    ],
    submit_label="Request Parts",
)
RESOLVE_FORM = FormSpec(
    "resolve-form",
    [Field("resolution", "Resolution", "textarea", required=True, rows=3)],
    submit_label="Resolve",
)
NOTE_FORM = FormSpec(
    "note-form",
    [Field("body", "Note", "textarea", required=True, rows=3, cols=70)],
    submit_label="Add Note",
)


def _service_users():
    return user_options("service")


def _customer_options():
    return [
        (str(r["id"]), f"{r['customer_no']} {r['name']}")
        for r in db.query("SELECT id, customer_no, name FROM customers ORDER BY name")
    ]


def _site_options(customer_id):
    return [
        (
            str(r["id"]),
            f"{(r['label'] + ': ') if r['label'] else ''}{r['line1']}, {r['city']} ({r['kind']})",
        )
        for r in db.query(
            "SELECT * FROM addresses WHERE customer_id=? AND active=1 ORDER BY kind DESC, is_default DESC, id",
            (customer_id,),
        )
    ]


def _contact_options(customer_id):
    return [
        (str(r["id"]), f"{r['first_name']} {r['last_name']}")
        for r in db.query(
            "SELECT * FROM contacts WHERE customer_id=? AND active=1 ORDER BY is_primary DESC, last_name",
            (customer_id,),
        )
    ]


def _part_options():
    return [
        (str(r["id"]), f"{r['part_no']} - {r['description']}")
        for r in db.query(
            "SELECT id, part_no, description FROM parts WHERE status='Active' ORDER BY part_no"
        )
    ]


def _to_int(v):
    try:
        return int(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------------------
@bp.get("/tickets")
@auth.any_role
@mapped(
    "tickets.list",
    title="Tickets",
    states=[State({}), State({"empty": True}, query={"q": "zzzz-no-such-ticket"})],
)
def list_():
    a = args_dict()
    where, params = [], []
    if a.get("q"):
        where.append("(t.ticket_no LIKE ? OR t.summary LIKE ? OR c.name LIKE ?)")
        params += [like(a["q"])] * 3
    for key in ("status", "priority"):
        if a.get(key):
            where.append(f"t.{key} = ?")
            params.append(a[key])
    if _to_int(a.get("assignee")):
        where.append("t.assigned_to = ?")
        params.append(_to_int(a["assignee"]))
    if a.get("mine"):
        where.append("(t.assigned_to = ? OR t.created_by = ?)")
        params += [auth.current_user_id(), auth.current_user_id()]
    rows, pg, sort, direction = paged(
        "service_tickets t JOIN customers c ON c.id=t.customer_id LEFT JOIN users u ON u.id=t.assigned_to",
        where,
        params,
        TICKET_LIST,
        select_cols="t.*, c.name AS customer, u.full_name AS assignee",
        tiebreak="t.id",
    )
    return render(
        "tickets/list.html",
        "tickets.list",
        {"empty": pg.total == 0},
        spec=TICKET_LIST,
        rows=rows,
        pg=pg,
        sort=sort,
        dir=direction,
        args=a,
        opts={"assignee": _service_users()},
    )


# ---------------------------------------------------------------------------------------
def _ticket_form(ticket=None):
    mode = "edit" if ticket else "new"
    errors: dict = {}
    if ticket:
        values = {
            k: ("" if ticket[k] is None else str(ticket[k]))
            for k in (
                "customer_id",
                "site_address_id",
                "contact_id",
                "part_id",
                "priority",
                "summary",
                "description",
            )
        }
    else:
        values = {"customer_id": "", "priority": "P3"}
    if request.method == "POST":
        raw, clean, errors = validate(TICKET_FORM, request.form)
        values = raw
        if is_reload_postback():
            errors = {}
            values["site_address_id"] = ""
            values["contact_id"] = ""
        else:
            cid = _to_int(raw.get("customer_id"))
            customer = db.one("SELECT * FROM customers WHERE id=?", (cid,)) if cid else None
            if customer is None:
                errors.setdefault("customer_id", "Customer is required")
            else:
                site = _to_int(raw.get("site_address_id"))
                if site and not db.one(
                    "SELECT id FROM addresses WHERE id=? AND customer_id=?", (site, cid)
                ):
                    errors["site_address_id"] = "Site address must belong to the customer"
                contact = _to_int(raw.get("contact_id"))
                if contact and not db.one(
                    "SELECT id FROM contacts WHERE id=? AND customer_id=?", (contact, cid)
                ):
                    errors["contact_id"] = "Contact must belong to the customer"
                part = _to_int(raw.get("part_id"))
                if part and not db.one("SELECT id FROM parts WHERE id=?", (part,)):
                    errors["part_id"] = "Unknown part"
            if not errors:
                now = db.now_ts()
                data = {
                    "customer_id": cid,
                    "site_address_id": _to_int(raw.get("site_address_id")),
                    "contact_id": _to_int(raw.get("contact_id")),
                    "part_id": _to_int(raw.get("part_id")),
                    "priority": clean["priority"],
                    "summary": clean["summary"],
                    "description": clean.get("description"),
                    "updated_at": now,
                }
                if ticket:
                    db.update("service_tickets", ticket["id"], data)
                    db.audit(
                        "ticket",
                        ticket["id"],
                        "update",
                        {
                            "changed": sorted(
                                k for k in data if k != "updated_at" and data[k] != ticket[k]
                            )
                        },
                    )
                    ok("Ticket updated.")
                    return redirect(url_for("tickets.detail", ticket_id=ticket["id"]))
                data.update(
                    {
                        "ticket_no": db.next_number("service_tickets"),
                        "status": "New",
                        "opened_at": now,
                        "created_by": auth.current_user_id(),
                    }
                )
                tid = db.insert("service_tickets", data)
                db.audit(
                    "ticket", tid, "create", {"ticket_no": data["ticket_no"], "customer_id": cid}
                )
                ok(f"Ticket {data['ticket_no']} created.")
                return redirect(url_for("tickets.detail", ticket_id=tid))
    cid = _to_int(values.get("customer_id"))
    opts = {
        "customer_id": _customer_options(),
        "site_address_id": _site_options(cid) if cid else [],
        "contact_id": _contact_options(cid) if cid else [],
        "part_id": _part_options(),
    }
    return render(
        "tickets/form.html",
        "tickets.form",
        {
            "mode": mode,
            "customer": "selected" if cid else "unselected",
            "validation": "error" if errors else None,
        },
        spec=TICKET_FORM,
        values=values,
        errors=errors,
        mode=mode,
        ticket=ticket,
        opts=opts,
        customer_selected=bool(cid),
    )


@bp.route("/tickets/new", methods=["GET", "POST"])
@requires_perm("tickets.edit")
@mapped(
    "tickets.form",
    roles=EDIT_ROLES,
    title="Ticket",
    states=[
        State({"mode": "new", "customer": "unselected"}),
        State(
            {"mode": "new", "customer": "selected"},
            method="POST",
            form={"_reload": "1", "customer_id": "1"},
            via="tickets.form.customer_id",
        ),
        State(
            {"mode": "new", "customer": "unselected", "validation": "error"},
            method="POST",
            form={"summary": "x", "priority": "P3"},
            via="tickets.form.save",
        ),
        State(
            {"mode": "new", "customer": "selected", "validation": "error"},
            method="POST",
            form={"customer_id": "1", "summary": "", "priority": "P3"},
            via="tickets.form.save",
        ),
    ],
)
def new():
    return _ticket_form(None)


@bp.route("/tickets/<int:ticket_id>/edit", methods=["GET", "POST"])
@requires_perm("tickets.edit")
@mapped(
    "tickets.form",
    roles=EDIT_ROLES,
    title="Ticket",
    states=[
        State(
            {"mode": "edit", "customer": "selected"},
            fixture_sql="SELECT id AS ticket_id FROM service_tickets WHERE status <> 'Closed' ORDER BY id",
        ),
        State(
            {"mode": "edit", "customer": "selected", "validation": "error"},
            method="POST",
            fixture_sql="SELECT id AS ticket_id FROM service_tickets WHERE status <> 'Closed' ORDER BY id",
            form={"customer_id": "1", "summary": "", "priority": "P3"},
            via="tickets.form.save",
        ),
    ],
)
def edit(ticket_id: int):
    return _ticket_form(get_or_404("service_tickets", ticket_id))


# ---------------------------------------------------------------------------------------
def _sql_status(status: str) -> str:
    return f"SELECT id AS ticket_id FROM service_tickets WHERE status='{status}' ORDER BY id"


def _ticket_states():
    out = [State({"status": s}, fixture_sql=_sql_status(s)) for s in rules.TICKET_STATUSES]
    out.append(
        State(
            {"status": "New", "modal": "assign"},
            query={"modal": "assign"},
            fixture_sql=_sql_status("New"),
            roles=WORK_ROLES,
        )
    )
    for s in rules.TICKET_REASSIGNABLE:
        out.append(
            State(
                {"status": s, "modal": "assign"},
                query={"modal": "assign"},
                fixture_sql=_sql_status(s),
                roles=WORK_ROLES,
            )
        )
    out.append(
        State(
            {"status": "In Progress", "modal": "request_parts"},
            query={"modal": "request_parts"},
            fixture_sql=_sql_status("In Progress"),
            roles=WORK_ROLES,
        )
    )
    out.append(
        State(
            {"status": "In Progress", "modal": "resolve"},
            query={"modal": "resolve"},
            fixture_sql=_sql_status("In Progress"),
            roles=WORK_ROLES,
        )
    )
    return out


def _detail_ctx(t, modal, modal_errors=None, modal_values=None, note_errors=None, note_values=None):
    return {
        "ticket": t,
        "customer": db.one("SELECT * FROM customers WHERE id=?", (t["customer_id"],)),
        "site": db.one("SELECT * FROM addresses WHERE id=?", (t["site_address_id"],))
        if t["site_address_id"]
        else None,
        "contact": db.one("SELECT * FROM contacts WHERE id=?", (t["contact_id"],))
        if t["contact_id"]
        else None,
        "part": db.one("SELECT * FROM parts WHERE id=?", (t["part_id"],)) if t["part_id"] else None,
        "assignee": db.one("SELECT full_name FROM users WHERE id=?", (t["assigned_to"],))
        if t["assigned_to"]
        else None,
        "creator": db.one("SELECT full_name FROM users WHERE id=?", (t["created_by"],)),
        "notes": db.query(
            "SELECT n.*, u.full_name AS author FROM ticket_notes n JOIN users u ON u.id=n.author_id WHERE n.ticket_id=? ORDER BY n.created_at, n.id",
            (t["id"],),
        ),
        "ticket_parts": db.query(
            "SELECT tp.*, p.part_no, p.description FROM ticket_parts tp JOIN parts p ON p.id=tp.part_id WHERE tp.ticket_id=? ORDER BY tp.id",
            (t["id"],),
        ),
        "modal": modal,
        "modal_errors": modal_errors or {},
        "modal_values": modal_values or {"assigned_to": str(t["assigned_to"] or ""), "qty": "1"},
        "note_errors": note_errors or {},
        "note_values": note_values or {},
        "assign_form": ASSIGN_FORM,
        "parts_form": PARTS_FORM,
        "resolve_form": RESOLVE_FORM,
        "note_form": NOTE_FORM,
        "opts": {"assigned_to": _service_users(), "part_id": _part_options()},
        "reassignable": t["status"] in rules.TICKET_REASSIGNABLE,
    }


def _render_detail(t, modal=None, **kw):
    return render(
        "tickets/detail.html",
        "tickets.detail",
        {"status": t["status"], "modal": modal},
        **_detail_ctx(t, modal, **kw),
    )


@bp.get("/tickets/<int:ticket_id>")
@auth.any_role
@mapped("tickets.detail", title="Ticket", states=_ticket_states())
def detail(ticket_id: int):
    t = get_or_404("service_tickets", ticket_id)
    modal = request.args.get("modal") or None
    st = t["status"]
    if not auth.can("tickets.work"):
        modal = None
    elif modal == "assign" and not (st == "New" or st in rules.TICKET_REASSIGNABLE):
        modal = None
    elif modal == "request_parts" and st != "In Progress":
        modal = None
    elif modal == "resolve" and st != "In Progress":
        modal = None
    elif modal not in (None, "assign", "request_parts", "resolve"):
        modal = None
    return _render_detail(t, modal)


def _transition(t, action: str) -> str:
    allowed, to = rules.TICKET_ACTIONS[action]
    if t["status"] not in allowed:
        abort(400, f"Ticket is {t['status']}; cannot {action.replace('_', ' ')}")
    return to


@bp.post("/tickets/<int:ticket_id>/assign")
@requires_perm("tickets.work")
@mapped(
    "tickets.detail",
    roles=WORK_ROLES,
    action=True,
    states=[
        State(
            {},
            method="POST",
            fixture_sql=_sql_status("New"),
            form={"assigned_to": "6"},
            expect=302,
            emit=False,
        )
    ],
)
def assign(ticket_id: int):
    t = get_or_404("service_tickets", ticket_id)
    if not (t["status"] == "New" or t["status"] in rules.TICKET_REASSIGNABLE):
        abort(400, "Ticket cannot be (re)assigned in its current status")
    uid = _to_int(request.form.get("assigned_to"))
    user = (
        db.one(
            "SELECT * FROM users WHERE id=? AND active=1 AND role IN ('service','admin')", (uid,)
        )
        if uid
        else None
    )
    if user is None:
        return _render_detail(
            t,
            "assign",
            modal_errors={"assigned_to": "Select a service technician"},
            modal_values={"assigned_to": request.form.get("assigned_to") or ""},
        )
    now = db.now_ts()
    if t["status"] == "New":
        db.execute(
            "UPDATE service_tickets SET status='Assigned', assigned_to=?, updated_at=? WHERE id=?",
            (uid, now, ticket_id),
        )
        db.audit("ticket", ticket_id, "assign", {"assigned_to": uid})
        ok(f"Ticket assigned to {user['full_name']}.")
    else:
        db.execute(
            "UPDATE service_tickets SET assigned_to=?, updated_at=? WHERE id=?",
            (uid, now, ticket_id),
        )
        db.audit(
            "ticket",
            ticket_id,
            "assign",
            {"assigned_to": uid, "reassign": True, "previous": t["assigned_to"]},
        )
        ok(f"Ticket reassigned to {user['full_name']}.")
    return redirect(url_for("tickets.detail", ticket_id=ticket_id))


@bp.post("/tickets/<int:ticket_id>/start")
@requires_perm("tickets.work")
@mapped(
    "tickets.detail",
    roles=WORK_ROLES,
    action=True,
    states=[State({}, method="POST", fixture_sql=_sql_status("Assigned"), expect=302, emit=False)],
)
def start(ticket_id: int):
    t = get_or_404("service_tickets", ticket_id)
    to = _transition(t, "start")
    db.execute(
        "UPDATE service_tickets SET status=?, updated_at=? WHERE id=?", (to, db.now_ts(), ticket_id)
    )
    db.audit("ticket", ticket_id, "start", {"from": t["status"]})
    ok("Work started.")
    return redirect(url_for("tickets.detail", ticket_id=ticket_id))


@bp.post("/tickets/<int:ticket_id>/request-parts")
@requires_perm("tickets.work")
@mapped(
    "tickets.detail",
    roles=WORK_ROLES,
    action=True,
    states=[
        State(
            {},
            method="POST",
            fixture_sql=_sql_status("In Progress"),
            form={"part_id": "3", "qty": "1"},
            expect=302,
            emit=False,
        )
    ],
)
def request_parts(ticket_id: int):
    t = get_or_404("service_tickets", ticket_id)
    to = _transition(t, "request_parts")
    raw, clean, errors = validate(PARTS_FORM, request.form)
    pid = _to_int(raw.get("part_id"))
    part = db.one("SELECT * FROM parts WHERE id=?", (pid,)) if pid else None
    if part is None:
        errors["part_id"] = "Select a part"
    qty = None
    try:
        qty = parse_int(raw.get("qty"))
        if qty is None or qty < 1:
            errors["qty"] = "Qty must be at least 1"
    except ValueError:
        errors["qty"] = "Qty must be a whole number"
    if errors:
        return _render_detail(t, "request_parts", modal_errors=errors, modal_values=raw)
    now = db.now_ts()
    tp = db.insert(
        "ticket_parts",
        {"ticket_id": ticket_id, "part_id": part["id"], "qty": qty, "requested_at": now},
    )
    db.execute("UPDATE service_tickets SET status=?, updated_at=? WHERE id=?", (to, now, ticket_id))
    db.audit(
        "ticket_part",
        tp,
        "request_parts",
        {"ticket_id": ticket_id, "part_id": part["id"], "qty": qty},
    )
    ok(f"Requested {qty} x {part['part_no']}; ticket is Waiting Parts.")
    return redirect(url_for("tickets.detail", ticket_id=ticket_id))


@bp.post("/tickets/<int:ticket_id>/parts-received")
@requires_perm("tickets.work")
@mapped(
    "tickets.detail",
    roles=WORK_ROLES,
    action=True,
    states=[
        State({}, method="POST", fixture_sql=_sql_status("Waiting Parts"), expect=302, emit=False)
    ],
)
def parts_received(ticket_id: int):
    t = get_or_404("service_tickets", ticket_id)
    to = _transition(t, "parts_received")
    db.execute(
        "UPDATE service_tickets SET status=?, updated_at=? WHERE id=?", (to, db.now_ts(), ticket_id)
    )
    db.audit("ticket", ticket_id, "parts_received", {})
    ok("Parts received; ticket is In Progress.")
    return redirect(url_for("tickets.detail", ticket_id=ticket_id))


@bp.post("/tickets/<int:ticket_id>/resolve")
@requires_perm("tickets.work")
@mapped(
    "tickets.detail",
    roles=WORK_ROLES,
    action=True,
    states=[
        State(
            {},
            method="POST",
            fixture_sql=_sql_status("In Progress"),
            form={"resolution": "Fixed"},
            expect=302,
            emit=False,
        )
    ],
)
def resolve(ticket_id: int):
    t = get_or_404("service_tickets", ticket_id)
    to = _transition(t, "resolve")
    resolution = (request.form.get("resolution") or "").strip()
    if not resolution:
        return _render_detail(
            t,
            "resolve",
            modal_errors={"resolution": "Resolution is required"},
            modal_values={"resolution": resolution},
        )
    now = db.now_ts()
    db.execute(
        "UPDATE service_tickets SET status=?, resolution=?, resolved_at=?, updated_at=? WHERE id=?",
        (to, resolution, now, now, ticket_id),
    )
    db.audit("ticket", ticket_id, "resolve", {"resolution": resolution})
    ok("Ticket resolved.")
    return redirect(url_for("tickets.detail", ticket_id=ticket_id))


@bp.post("/tickets/<int:ticket_id>/close")
@requires_perm("tickets.work")
@mapped(
    "tickets.detail",
    roles=WORK_ROLES,
    action=True,
    states=[State({}, method="POST", fixture_sql=_sql_status("Resolved"), expect=302, emit=False)],
)
def close(ticket_id: int):
    t = get_or_404("service_tickets", ticket_id)
    to = _transition(t, "close")
    now = db.now_ts()
    db.execute(
        "UPDATE service_tickets SET status=?, closed_at=?, updated_at=? WHERE id=?",
        (to, now, now, ticket_id),
    )
    db.audit("ticket", ticket_id, "close", {})
    ok("Ticket closed.")
    return redirect(url_for("tickets.detail", ticket_id=ticket_id))


@bp.post("/tickets/<int:ticket_id>/reopen")
@requires_perm("tickets.work")
@mapped(
    "tickets.detail",
    roles=WORK_ROLES,
    action=True,
    states=[State({}, method="POST", fixture_sql=_sql_status("Resolved"), expect=302, emit=False)],
)
def reopen(ticket_id: int):
    t = get_or_404("service_tickets", ticket_id)
    to = _transition(t, "reopen")
    db.execute(
        "UPDATE service_tickets SET status=?, resolved_at=NULL, updated_at=? WHERE id=?",
        (to, db.now_ts(), ticket_id),
    )
    db.audit("ticket", ticket_id, "reopen", {})
    ok("Ticket reopened.")
    return redirect(url_for("tickets.detail", ticket_id=ticket_id))


@bp.post("/tickets/<int:ticket_id>/notes")
@requires_perm("tickets.note")
@mapped(
    "tickets.detail",
    roles=NOTE_ROLES,
    action=True,
    states=[
        State(
            {},
            method="POST",
            fixture_sql="SELECT id AS ticket_id FROM service_tickets WHERE status <> 'Closed' ORDER BY id",
            form={"body": "Called the customer."},
            expect=302,
            emit=False,
        )
    ],
)
def add_note(ticket_id: int):
    t = get_or_404("service_tickets", ticket_id)
    if t["status"] == "Closed":
        abort(400, "Closed tickets do not accept notes")
    body = (request.form.get("body") or "").strip()
    if not body:
        return _render_detail(
            t, None, note_errors={"body": "Note text is required"}, note_values={"body": body}
        )
    now = db.now_ts()
    nid = db.insert(
        "ticket_notes",
        {
            "ticket_id": ticket_id,
            "author_id": auth.current_user_id(),
            "body": body,
            "created_at": now,
        },
    )
    db.execute("UPDATE service_tickets SET updated_at=? WHERE id=?", (now, ticket_id))
    db.audit("ticket_note", nid, "create", {"ticket_id": ticket_id})
    ok("Note added.")
    return redirect(url_for("tickets.detail", ticket_id=ticket_id))
