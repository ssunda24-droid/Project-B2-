"""Admin: users, settings, audit log (admin role only)."""

from __future__ import annotations

from flask import Blueprint, abort, redirect, request, url_for

from .. import auth, db, rules
from ..auth import hash_password, requires_perm
from ..mapmeta import State, mapped
from ..specs import Column, Field, FormSpec, ListSpec, parse_date, validate
from .common import args_dict, get_or_404, ok, paged, render, user_options, warn

bp = Blueprint("admin", __name__)
ADMIN = ["admin"]

USER_FORM = FormSpec(
    "user-form",
    [
        Field("username", "Username", required=True, size=20, maxlength=30),
        Field("full_name", "Full Name", required=True, size=40, maxlength=80),
        Field("email", "Email", "email", required=True, size=40, maxlength=120),
        Field(
            "role", "Role", "select", required=True, options=rules.ROLES, placeholder="-- select --"
        ),
        Field("active", "Active", "checkbox"),
        Field("password", "Password", "password", required=True, help="new users only"),
    ],
    submit_label="Save User",
)
RESET_FORM = FormSpec(
    "reset-password-form",
    [Field("new_password", "New Password", "password", required=True)],
    submit_label="Reset Password",
)

SETTINGS_FORM = FormSpec(
    "settings-form",
    [
        Field("company_name", "Company Name", required=True, size=40, maxlength=80),
        Field(
            "tax_rate",
            "Tax Rate",
            "number",
            required=True,
            min=0,
            max=1,
            size=8,
            help="fraction, e.g. 0.07",
        ),
        Field(
            "session_timeout_min",
            "Session Timeout (min)",
            "number",
            required=True,
            min=1,
            max=120,
            size=6,
        ),
        Field("business_date", "Business Date", "date", required=True),
        Field(
            "rows_per_page",
            "Rows per page",
            "select",
            required=True,
            options=[("10", "10"), ("25", "25"), ("50", "50")],
        ),
        Field("banner_text", "Banner Text", size=60, maxlength=200),
    ],
    submit_label="Save Settings",
)

AUDIT_ENTITIES = [
    "customer",
    "contact",
    "address",
    "part",
    "stock",
    "order",
    "order_line",
    "shipment",
    "invoice",
    "payment",
    "ticket",
    "ticket_note",
    "ticket_part",
    "user",
    "settings",
    "session",
]

AUDIT_LIST = ListSpec(
    "audit",
    columns=[
        Column("at", "When", fmt="datetime"),
        Column("user", "User"),
        Column("entity", "Entity"),
        Column("entity_id", "Entity ID", fmt="int"),
        Column("action", "Action"),
        Column("details", "Details", sortable=False),
    ],
    filters=[
        Field(
            "entity", "Entity", "select", options=AUDIT_ENTITIES, placeholder="All", autosubmit=True
        ),
        Field("user", "User", "select", placeholder="All", autosubmit=True),
        Field("from", "From", "date", size=10),
        Field("to", "To", "date", size=10),
    ],
    default_sort="at",
    default_dir="desc",
    sort_map={
        "at": "a.at",
        "user": "u.username",
        "entity": "a.entity",
        "entity_id": "a.entity_id",
        "action": "a.action",
    },
)


@bp.get("/admin/users")
@requires_perm("admin")
@mapped("admin.users.list", roles=ADMIN, title="Users", states=[State({})])
def users():
    rows = db.query("SELECT * FROM users ORDER BY username")
    return render("admin/users.html", "admin.users.list", rows=rows)


def _user_form(user=None):
    mode = "edit" if user else "new"
    errors: dict = {}
    values = dict(user) if user else {"active": 1, "role": ""}
    skip = {"password"} if user else set()
    if request.method == "POST":
        raw, clean, errors = validate(USER_FORM, request.form, skip=skip)
        values = raw
        if not errors:
            dup = db.one(
                "SELECT id FROM users WHERE username = ? AND id <> ?",
                (clean["username"], user["id"] if user else 0),
            )
            if dup:
                errors["username"] = "Username already exists"
        if not errors:
            data = {
                "username": clean["username"],
                "full_name": clean["full_name"],
                "email": clean["email"],
                "role": clean["role"],
                "active": int(clean.get("active") or 0),
            }
            if user:
                if user["id"] == auth.current_user_id() and not data["active"]:
                    errors["active"] = "You cannot deactivate your own account"
                else:
                    db.update("users", user["id"], data)
                    db.audit(
                        "user",
                        user["id"],
                        "update",
                        {"changed": sorted(k for k in data if data[k] != user[k])},
                    )
                    ok("User updated.")
                    return redirect(url_for("admin.users"))
            else:
                data.update(
                    {"password_hash": hash_password(raw["password"]), "created_at": db.now_ts()}
                )
                uid = db.insert("users", data)
                db.audit(
                    "user", uid, "create", {"username": data["username"], "role": data["role"]}
                )
                ok(f"User {data['username']} created.")
                return redirect(url_for("admin.users"))
    return render(
        "admin/user_form.html",
        "admin.users.form",
        {"mode": mode, "validation": "error" if errors else None},
        spec=USER_FORM,
        reset_form=RESET_FORM,
        values=values,
        errors=errors,
        mode=mode,
        edit_user=user,
    )


@bp.route("/admin/users/new", methods=["GET", "POST"])
@requires_perm("admin")
@mapped(
    "admin.users.form",
    roles=ADMIN,
    title="User",
    states=[
        State({"mode": "new"}),
        State(
            {"mode": "new", "validation": "error"},
            method="POST",
            form={"username": "", "full_name": "x", "role": "viewer"},
            via="admin.users.form.save",
        ),
    ],
)
def user_new():
    return _user_form(None)


@bp.route("/admin/users/<int:user_id>/edit", methods=["GET", "POST"])
@requires_perm("admin")
@mapped(
    "admin.users.form",
    roles=ADMIN,
    title="User",
    states=[
        State(
            {"mode": "edit"},
            fixture_sql="SELECT id AS user_id FROM users WHERE id <> 1 ORDER BY id",
        ),
        State(
            {"mode": "edit", "validation": "error"},
            method="POST",
            fixture_sql="SELECT id AS user_id FROM users WHERE id <> 1 ORDER BY id",
            form={"username": "", "full_name": "x", "role": "viewer"},
            via="admin.users.form.save",
        ),
    ],
)
def user_edit(user_id: int):
    return _user_form(get_or_404("users", user_id))


@bp.post("/admin/users/<int:user_id>/reset-password")
@requires_perm("admin")
@mapped(
    "admin.users.form",
    roles=ADMIN,
    action=True,
    states=[
        State(
            {},
            method="POST",
            fixture_sql="SELECT id AS user_id FROM users WHERE id <> 1 ORDER BY id",
            form={"new_password": "newpass123"},
            expect=302,
            emit=False,
        )
    ],
)
def user_reset_password(user_id: int):
    user = get_or_404("users", user_id)
    pw = request.form.get("new_password") or ""
    if len(pw) < 6:
        warn("Password must be at least 6 characters.")
        return redirect(url_for("admin.user_edit", user_id=user_id))
    db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(pw), user_id))
    db.audit("user", user_id, "reset_password", {"username": user["username"]})
    ok("Password reset.")
    return redirect(url_for("admin.user_edit", user_id=user_id))


@bp.post("/admin/users/<int:user_id>/toggle-active")
@requires_perm("admin")
@mapped(
    "admin.users.form",
    roles=ADMIN,
    action=True,
    states=[
        State(
            {},
            method="POST",
            fixture_sql="SELECT id AS user_id FROM users WHERE id <> 1 ORDER BY id",
            expect=302,
            emit=False,
        )
    ],
)
def user_toggle_active(user_id: int):
    user = get_or_404("users", user_id)
    if user["id"] == auth.current_user_id():
        abort(400, "You cannot deactivate your own account")
    new_active = 0 if user["active"] else 1
    db.execute("UPDATE users SET active = ? WHERE id = ?", (new_active, user_id))
    db.audit("user", user_id, "update", {"active": new_active})
    ok("User " + ("activated." if new_active else "deactivated."))
    return redirect(url_for("admin.user_edit", user_id=user_id))


@bp.route("/admin/settings", methods=["GET", "POST"])
@requires_perm("admin")
@mapped(
    "admin.settings",
    roles=ADMIN,
    title="Settings",
    states=[State({}), State({"saved": True}, query={"saved": "1"})],
)
def settings():
    current = db.all_settings()
    errors: dict = {}
    values = {
        "company_name": current.get("company_name", ""),
        "tax_rate": current.get("tax_rate", "0.07"),
        "session_timeout_min": current.get("session_timeout_min", "30"),
        "business_date": _fmt(current.get("business_date", "2026-09-01")),
        "rows_per_page": current.get("rows_per_page", "25"),
        "banner_text": current.get("banner_text", ""),
    }
    if request.method == "POST":
        raw, clean, errors = validate(SETTINGS_FORM, request.form)
        values = raw
        if not errors:
            changed = []
            new_values = {
                "company_name": clean["company_name"],
                "tax_rate": f"{float(clean['tax_rate']):g}",
                "session_timeout_min": str(int(clean["session_timeout_min"])),
                "business_date": clean["business_date"],
                "rows_per_page": clean["rows_per_page"],
                "banner_text": clean.get("banner_text") or "",
            }
            for k, v in new_values.items():
                if current.get(k) != v:
                    changed.append(k)
                db.set_setting(k, v)
            db.audit("settings", None, "update", {"changed": changed})
            return redirect(url_for("admin.settings", saved=1))
    saved = request.args.get("saved") == "1" and request.method == "GET"
    return render(
        "admin/settings.html",
        "admin.settings",
        {"saved": saved},
        spec=SETTINGS_FORM,
        values=values,
        errors=errors,
        saved=saved,
    )


def _fmt(iso: str) -> str:
    from ..specs import fmt_date

    return fmt_date(iso)


@bp.get("/admin/audit")
@requires_perm("admin")
@mapped("admin.audit", roles=ADMIN, title="Audit Log", states=[State({})])
def audit():
    a = args_dict()
    where, params = [], []
    if a.get("entity"):
        where.append("a.entity = ?")
        params.append(a["entity"])
    if a.get("user"):
        where.append("a.user_id = ?")
        params.append(a["user"])
    for key, op in (("from", ">="), ("to", "<")):
        if a.get(key):
            try:
                iso = parse_date(a[key])
                if iso:
                    where.append(f"a.at {op} ?")
                    params.append(iso + (" 23:59:59" if op == "<" else ""))
            except ValueError:
                warn(f"Ignored invalid {key} date (use MM/DD/YYYY).")
    rows, pg, sort, direction = paged(
        "audit_log a LEFT JOIN users u ON u.id = a.user_id",
        where,
        params,
        AUDIT_LIST,
        select_cols="a.*, u.username AS user",
        tiebreak="a.id",
    )
    return render(
        "admin/audit.html",
        "admin.audit",
        spec=AUDIT_LIST,
        rows=rows,
        pg=pg,
        sort=sort,
        dir=direction,
        args=a,
        opts={"user": user_options()},
    )
