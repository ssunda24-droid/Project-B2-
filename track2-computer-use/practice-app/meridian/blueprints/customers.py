"""Customers, contacts, addresses."""

from __future__ import annotations

from flask import Blueprint, abort, redirect, request, url_for

from .. import auth, db, rules
from ..auth import requires_perm
from ..mapmeta import ALL, State, mapped
from ..specs import Column, Field, FormSpec, ListSpec, validate
from .common import args_dict, get_or_404, like, ok, paged, render

bp = Blueprint("customers", __name__)

CUSTOMER_FORM = FormSpec(
    "customer-form",
    [
        Field("name", "Name", required=True, size=50, maxlength=120),
        Field(
            "type",
            "Type",
            "select",
            required=True,
            options=rules.CUSTOMER_TYPES,
            placeholder="-- select --",
        ),
        Field(
            "region",
            "Region",
            "select",
            required=True,
            options=rules.REGIONS,
            placeholder="-- select --",
        ),
        Field(
            "payment_terms",
            "Payment Terms",
            "select",
            required=True,
            options=rules.TERMS,
            placeholder="-- select --",
        ),
        Field("credit_limit", "Credit Limit", "currency", min=0),
        Field("notes", "Notes", "textarea"),
    ],
    submit_label="Save Customer",
)

CONTACT_FORM = FormSpec(
    "contact-form",
    [
        Field("first_name", "First Name", required=True, size=30, maxlength=60),
        Field("last_name", "Last Name", required=True, size=30, maxlength=60),
        Field("title", "Title", size=40, maxlength=80),
        Field("email", "Email", "email", size=40, maxlength=120),
        Field("phone", "Phone", size=20, maxlength=30),
        Field("is_primary", "Primary contact", "checkbox"),
    ],
    submit_label="Save Contact",
)

ADDRESS_FORM = FormSpec(
    "address-form",
    [
        Field(
            "kind",
            "Kind",
            "select",
            required=True,
            options=[("billing", "Billing"), ("shipping", "Shipping")],
            placeholder="-- select --",
        ),
        Field("label", "Label", size=30, maxlength=60, help="e.g. Main Plant"),
        Field("line1", "Address Line 1", required=True, size=50, maxlength=120),
        Field("line2", "Address Line 2", size=50, maxlength=120),
        Field("city", "City", required=True, size=30, maxlength=80),
        Field("state", "State", required=True, size=12, maxlength=40),
        Field("postal_code", "Postal Code", required=True, size=12, maxlength=20),
        Field("country", "Country", required=True, size=20, maxlength=40),
        Field("is_default", "Default", "checkbox"),
    ],
    submit_label="Save Address",
)

CUSTOMER_LIST = ListSpec(
    "customers",
    columns=[
        Column(
            "customer_no",
            "Customer No.",
            link_endpoint="customers.detail",
            link_param="customer_id",
            leads_to="customers.detail",
        ),
        Column("name", "Name"),
        Column("type", "Type"),
        Column("region", "Region"),
        Column("status", "Status", fmt="status"),
        Column("payment_terms", "Terms"),
        Column("credit_limit", "Credit Limit", fmt="money", align="num"),
    ],
    filters=[
        Field("q", "Search", size=20),
        Field(
            "status",
            "Status",
            "select",
            options=rules.CUSTOMER_STATUSES,
            placeholder="All",
            autosubmit=True,
        ),
        Field(
            "type",
            "Type",
            "select",
            options=rules.CUSTOMER_TYPES,
            placeholder="All",
            autosubmit=True,
        ),
        Field(
            "region", "Region", "select", options=rules.REGIONS, placeholder="All", autosubmit=True
        ),
    ],
    default_sort="name",
)

TABS = ["overview", "contacts", "addresses", "orders", "tickets"]
HOLD_FORM = FormSpec(
    "hold-form",
    [Field("reason", "Reason", "textarea", required=True, rows=2)],
    submit_label="Place on Hold",
)
EDIT_ROLES = auth.roles_for("customers.edit")


# ---------------------------------------------------------------------------------------
# List
# ---------------------------------------------------------------------------------------
@bp.get("/customers")
@auth.any_role
@mapped(
    "customers.list",
    title="Customers",
    states=[State({}), State({"empty": True}, query={"q": "zzzz-no-such-customer"})],
)
def list_():
    a = args_dict()
    where, params = [], []
    if a.get("q"):
        where.append("(name LIKE ? OR customer_no LIKE ?)")
        params += [like(a["q"]), like(a["q"])]
    for key in ("status", "type", "region"):
        if a.get(key):
            where.append(f"{key} = ?")
            params.append(a[key])
    rows, pg, sort, direction = paged("customers", where, params, CUSTOMER_LIST)
    return render(
        "customers/list.html",
        "customers.list",
        {"empty": pg.total == 0},
        spec=CUSTOMER_LIST,
        rows=rows,
        pg=pg,
        sort=sort,
        dir=direction,
        args=a,
    )


# ---------------------------------------------------------------------------------------
# Create / edit
# ---------------------------------------------------------------------------------------
def _customer_form(customer=None):
    mode = "edit" if customer else "new"
    values = dict(customer) if customer else {"country": "USA"}
    if customer:
        values["credit_limit"] = f"{customer['credit_limit']:,.2f}"
    errors: dict = {}
    if request.method == "POST":
        raw, clean, errors = validate(CUSTOMER_FORM, request.form)
        values = raw
        if not errors:
            now = db.now_ts()
            data = {
                "name": clean["name"],
                "type": clean["type"],
                "region": clean["region"],
                "payment_terms": clean["payment_terms"],
                "credit_limit": float(clean.get("credit_limit") or 0),
                "notes": clean.get("notes"),
                "updated_at": now,
            }
            if customer:
                db.update("customers", customer["id"], data)
                db.audit(
                    "customer",
                    customer["id"],
                    "update",
                    {
                        "changed": sorted(
                            k for k in data if k != "updated_at" and data[k] != customer[k]
                        )
                    },
                )
                ok("Customer updated.")
                return redirect(url_for("customers.detail", customer_id=customer["id"]))
            data.update(
                {"customer_no": db.next_number("customers"), "status": "Active", "created_at": now}
            )
            cid = db.insert("customers", data)
            db.audit(
                "customer",
                cid,
                "create",
                {"customer_no": data["customer_no"], "name": data["name"]},
            )
            ok(f"Customer {data['customer_no']} created.")
            return redirect(url_for("customers.detail", customer_id=cid))
    return render(
        "customers/form.html",
        "customers.form",
        {"mode": mode, "validation": "error" if errors else None},
        spec=CUSTOMER_FORM,
        values=values,
        errors=errors,
        mode=mode,
        customer=customer,
    )


@bp.route("/customers/new", methods=["GET", "POST"])
@requires_perm("customers.edit")
@mapped(
    "customers.form",
    roles=EDIT_ROLES,
    title="Customer",
    states=[
        State({"mode": "new"}),
        State(
            {"mode": "new", "validation": "error"},
            method="POST",
            form={"name": "", "type": "OEM"},
            via="customers.form.save",
        ),
    ],
)
def new():
    return _customer_form(None)


@bp.route("/customers/<int:customer_id>/edit", methods=["GET", "POST"])
@requires_perm("customers.edit")
@mapped(
    "customers.form",
    roles=EDIT_ROLES,
    title="Customer",
    states=[
        State(
            {"mode": "edit"},
            fixture_sql="SELECT id AS customer_id FROM customers WHERE status='Active' ORDER BY id",
        ),
        State(
            {"mode": "edit", "validation": "error"},
            method="POST",
            fixture_sql="SELECT id AS customer_id FROM customers WHERE status='Active' ORDER BY id",
            form={"name": "", "type": "OEM"},
            via="customers.form.save",
        ),
    ],
)
def edit(customer_id: int):
    return _customer_form(get_or_404("customers", customer_id))


# ---------------------------------------------------------------------------------------
# Detail (tabs + modals)
# ---------------------------------------------------------------------------------------
def _cust_states():
    out = []
    for st in rules.CUSTOMER_STATUSES:
        out.append(
            State(
                {"status": st},
                fixture_sql=f"SELECT id AS customer_id FROM customers WHERE status='{st}' ORDER BY id",
            )
        )
    for tab in TABS[1:]:
        out.append(
            State(
                {"status": "Active", "tab": tab},
                query={"tab": tab},
                fixture_sql="SELECT id AS customer_id FROM customers WHERE status='Active' ORDER BY id",
            )
        )
    hold_roles = auth.roles_for("customers.hold")
    out.append(
        State(
            {"status": "Active", "modal": "hold"},
            query={"modal": "hold"},
            fixture_sql="SELECT id AS customer_id FROM customers WHERE status='Active' ORDER BY id",
            roles=hold_roles,
        )
    )
    out.append(
        State(
            {"status": "On Hold", "modal": "release"},
            query={"modal": "release"},
            fixture_sql="SELECT id AS customer_id FROM customers WHERE status='On Hold' ORDER BY id",
            roles=hold_roles,
        )
    )
    return out


@bp.get("/customers/<int:customer_id>")
@auth.any_role
@mapped("customers.detail", title="Customer", states=_cust_states())
def detail(customer_id: int):
    c = get_or_404("customers", customer_id)
    tab = request.args.get("tab") or "overview"
    if tab not in TABS:
        tab = "overview"
    modal = request.args.get("modal") or None
    if modal == "hold" and not (c["status"] == "Active" and auth.can("customers.hold")):
        modal = None
    if modal == "release" and not (c["status"] == "On Hold" and auth.can("customers.hold")):
        modal = None
    ctx = {
        "customer": c,
        "tab": tab,
        "modal": modal,
        "tabs": TABS,
        "modal_errors": {},
        "hold_form": HOLD_FORM,
    }
    if tab == "overview":
        ctx["billing"] = db.one(
            "SELECT * FROM addresses WHERE customer_id=? AND kind='billing' AND active=1 ORDER BY is_default DESC, id LIMIT 1",
            (customer_id,),
        )
        ctx["shipping"] = db.one(
            "SELECT * FROM addresses WHERE customer_id=? AND kind='shipping' AND active=1 ORDER BY is_default DESC, id LIMIT 1",
            (customer_id,),
        )
        ctx["primary"] = db.one(
            "SELECT * FROM contacts WHERE customer_id=? AND is_primary=1 AND active=1 LIMIT 1",
            (customer_id,),
        )
        ctx["stats"] = {
            "orders": db.scalar("SELECT COUNT(*) FROM orders WHERE customer_id=?", (customer_id,)),
            "open_balance": db.scalar(
                "SELECT COALESCE(SUM(balance),0) FROM invoices WHERE customer_id=? AND status IN ('Open','Partially Paid')",
                (customer_id,),
            ),
            "tickets": db.scalar(
                "SELECT COUNT(*) FROM service_tickets WHERE customer_id=? AND status NOT IN ('Closed')",
                (customer_id,),
            ),
        }
    elif tab == "contacts":
        ctx["contacts"] = db.query(
            "SELECT * FROM contacts WHERE customer_id=? AND active=1 ORDER BY is_primary DESC, last_name, first_name",
            (customer_id,),
        )
    elif tab == "addresses":
        ctx["addresses"] = db.query(
            "SELECT * FROM addresses WHERE customer_id=? AND active=1 ORDER BY kind, is_default DESC, id",
            (customer_id,),
        )
    elif tab == "orders":
        ctx["orders"] = db.query(
            "SELECT * FROM orders WHERE customer_id=? ORDER BY order_date DESC, id DESC LIMIT 50",
            (customer_id,),
        )
    elif tab == "tickets":
        ctx["tickets"] = db.query(
            "SELECT t.*, u.full_name AS assignee FROM service_tickets t LEFT JOIN users u ON u.id=t.assigned_to WHERE t.customer_id=? ORDER BY t.opened_at DESC LIMIT 50",
            (customer_id,),
        )
    return render(
        "customers/detail.html",
        "customers.detail",
        {"status": c["status"], "tab": tab if tab != "overview" else None, "modal": modal},
        **ctx,
    )


def _hold_fixture(status: str) -> str:
    return f"SELECT id AS customer_id FROM customers WHERE status='{status}' ORDER BY id"


@bp.post("/customers/<int:customer_id>/hold")
@requires_perm("customers.hold")
@mapped(
    "customers.detail",
    roles=auth.roles_for("customers.hold"),
    action=True,
    states=[
        State(
            {},
            method="POST",
            fixture_sql=_hold_fixture("Active"),
            form={"reason": "Credit review"},
            expect=302,
            emit=False,
        )
    ],
)
def hold(customer_id: int):
    c = get_or_404("customers", customer_id)
    if c["status"] != "Active":
        abort(400, "Customer is not Active")
    reason = (request.form.get("reason") or "").strip()
    if not reason:
        # re-render the modal with the error (same state id)
        return detail_with_modal_error(c, "hold", {"reason": "Reason is required"})
    db.update(
        "customers",
        customer_id,
        {"status": "On Hold", "hold_reason": reason, "updated_at": db.now_ts()},
    )
    db.audit("customer", customer_id, "hold", {"reason": reason})
    ok("Customer placed on hold.")
    return redirect(url_for("customers.detail", customer_id=customer_id))


def detail_with_modal_error(c, modal: str, errors: dict):
    """Re-render the detail page with the modal open and inline errors (no state change)."""
    ctx = {
        "customer": c,
        "tab": "overview",
        "modal": modal,
        "tabs": TABS,
        "modal_errors": errors,
        "hold_form": HOLD_FORM,
    }
    ctx["billing"] = db.one(
        "SELECT * FROM addresses WHERE customer_id=? AND kind='billing' AND active=1 ORDER BY is_default DESC, id LIMIT 1",
        (c["id"],),
    )
    ctx["shipping"] = db.one(
        "SELECT * FROM addresses WHERE customer_id=? AND kind='shipping' AND active=1 ORDER BY is_default DESC, id LIMIT 1",
        (c["id"],),
    )
    ctx["primary"] = db.one(
        "SELECT * FROM contacts WHERE customer_id=? AND is_primary=1 AND active=1 LIMIT 1",
        (c["id"],),
    )
    ctx["stats"] = {"orders": 0, "open_balance": 0, "tickets": 0}
    return render(
        "customers/detail.html", "customers.detail", {"status": c["status"], "modal": modal}, **ctx
    )


@bp.post("/customers/<int:customer_id>/release")
@requires_perm("customers.hold")
@mapped(
    "customers.detail",
    roles=auth.roles_for("customers.hold"),
    action=True,
    states=[State({}, method="POST", fixture_sql=_hold_fixture("On Hold"), expect=302, emit=False)],
)
def release(customer_id: int):
    c = get_or_404("customers", customer_id)
    if c["status"] != "On Hold":
        abort(400, "Customer is not On Hold")
    db.update(
        "customers",
        customer_id,
        {"status": "Active", "hold_reason": None, "updated_at": db.now_ts()},
    )
    db.audit("customer", customer_id, "release", {"previous_reason": c["hold_reason"]})
    ok("Hold released.")
    return redirect(url_for("customers.detail", customer_id=customer_id))


@bp.post("/customers/<int:customer_id>/close")
@requires_perm("customers.hold")
@mapped(
    "customers.detail",
    roles=auth.roles_for("customers.hold"),
    action=True,
    states=[State({}, method="POST", fixture_sql=_hold_fixture("Active"), expect=302, emit=False)],
)
def close(customer_id: int):
    c = get_or_404("customers", customer_id)
    if c["status"] == "Closed":
        abort(400, "Customer is already Closed")
    db.update(
        "customers",
        customer_id,
        {"status": "Closed", "hold_reason": None, "updated_at": db.now_ts()},
    )
    db.audit("customer", customer_id, "close", {"previous_status": c["status"]})
    ok("Customer closed.")
    return redirect(url_for("customers.detail", customer_id=customer_id))


# ---------------------------------------------------------------------------------------
# Contacts
# ---------------------------------------------------------------------------------------
def _contact_form(customer, contact=None):
    mode = "edit" if contact else "new"
    values = dict(contact) if contact else {}
    errors: dict = {}
    if request.method == "POST":
        raw, clean, errors = validate(CONTACT_FORM, request.form)
        values = raw
        if not errors:
            data = {
                "first_name": clean["first_name"],
                "last_name": clean["last_name"],
                "title": clean.get("title"),
                "email": clean.get("email"),
                "phone": clean.get("phone"),
                "is_primary": int(clean.get("is_primary") or 0),
            }
            if data["is_primary"]:
                db.execute(
                    "UPDATE contacts SET is_primary = 0 WHERE customer_id = ?", (customer["id"],)
                )
            if contact:
                db.update("contacts", contact["id"], data)
                db.audit("contact", contact["id"], "update", {"customer_id": customer["id"]})
                ok("Contact updated.")
            else:
                data.update({"customer_id": customer["id"], "active": 1})
                new_id = db.insert("contacts", data)
                db.audit("contact", new_id, "create", {"customer_id": customer["id"]})
                ok("Contact added.")
            return redirect(url_for("customers.detail", customer_id=customer["id"], tab="contacts"))
    return render(
        "customers/contact_form.html",
        "contacts.form",
        {"mode": mode, "validation": "error" if errors else None},
        spec=CONTACT_FORM,
        values=values,
        errors=errors,
        mode=mode,
        customer=customer,
        contact=contact,
    )


@bp.route("/customers/<int:customer_id>/contacts/new", methods=["GET", "POST"])
@requires_perm("customers.edit")
@mapped(
    "contacts.form",
    roles=EDIT_ROLES,
    title="Contact",
    states=[
        State(
            {"mode": "new"},
            fixture_sql="SELECT id AS customer_id FROM customers WHERE status='Active' ORDER BY id",
        ),
        State(
            {"mode": "new", "validation": "error"},
            method="POST",
            fixture_sql="SELECT id AS customer_id FROM customers WHERE status='Active' ORDER BY id",
            form={"first_name": "", "last_name": "Test"},
            via="contacts.form.save",
        ),
    ],
)
def contact_new(customer_id: int):
    return _contact_form(get_or_404("customers", customer_id))


@bp.route("/contacts/<int:contact_id>/edit", methods=["GET", "POST"])
@requires_perm("customers.edit")
@mapped(
    "contacts.form",
    roles=EDIT_ROLES,
    title="Contact",
    states=[
        State(
            {"mode": "edit"},
            fixture_sql="SELECT c.id AS contact_id FROM contacts c JOIN customers cu ON cu.id=c.customer_id WHERE c.active=1 AND cu.status='Active' ORDER BY c.id",
        ),
        State(
            {"mode": "edit", "validation": "error"},
            method="POST",
            fixture_sql="SELECT c.id AS contact_id FROM contacts c JOIN customers cu ON cu.id=c.customer_id WHERE c.active=1 AND cu.status='Active' ORDER BY c.id",
            form={"first_name": "", "last_name": "Test"},
            via="contacts.form.save",
        ),
    ],
)
def contact_edit(contact_id: int):
    contact = get_or_404("contacts", contact_id, " AND active = 1")
    return _contact_form(get_or_404("customers", contact["customer_id"]), contact)


@bp.post("/contacts/<int:contact_id>/make-primary")
@requires_perm("customers.edit")
@mapped(
    "customers.detail",
    roles=EDIT_ROLES,
    action=True,
    states=[
        State(
            {},
            method="POST",
            fixture_sql="SELECT id AS contact_id FROM contacts WHERE active=1 AND is_primary=0 ORDER BY id",
            expect=302,
            emit=False,
        )
    ],
)
def contact_make_primary(contact_id: int):
    contact = get_or_404("contacts", contact_id, " AND active = 1")
    db.execute(
        "UPDATE contacts SET is_primary = 0 WHERE customer_id = ?", (contact["customer_id"],)
    )
    db.execute("UPDATE contacts SET is_primary = 1 WHERE id = ?", (contact_id,))
    db.audit("contact", contact_id, "update", {"is_primary": 1})
    ok("Primary contact updated.")
    return redirect(url_for("customers.detail", customer_id=contact["customer_id"], tab="contacts"))


@bp.post("/contacts/<int:contact_id>/delete")
@requires_perm("customers.edit")
@mapped(
    "customers.detail",
    roles=EDIT_ROLES,
    action=True,
    states=[
        State(
            {},
            method="POST",
            fixture_sql="SELECT id AS contact_id FROM contacts WHERE active=1 AND is_primary=0 ORDER BY id",
            expect=302,
            emit=False,
        )
    ],
)
def contact_delete(contact_id: int):
    contact = get_or_404("contacts", contact_id, " AND active = 1")
    db.execute("UPDATE contacts SET active = 0, is_primary = 0 WHERE id = ?", (contact_id,))
    db.audit("contact", contact_id, "delete", {"customer_id": contact["customer_id"]})
    ok("Contact deleted.")
    return redirect(url_for("customers.detail", customer_id=contact["customer_id"], tab="contacts"))


# ---------------------------------------------------------------------------------------
# Addresses
# ---------------------------------------------------------------------------------------
def _address_form(customer, address=None):
    mode = "edit" if address else "new"
    values = dict(address) if address else {"country": "USA", "kind": "shipping"}
    errors: dict = {}
    if request.method == "POST":
        raw, clean, errors = validate(ADDRESS_FORM, request.form)
        values = raw
        if not errors:
            data = {
                "kind": clean["kind"],
                "label": clean.get("label"),
                "line1": clean["line1"],
                "line2": clean.get("line2"),
                "city": clean["city"],
                "state": clean["state"],
                "postal_code": clean["postal_code"],
                "country": clean["country"],
                "is_default": int(clean.get("is_default") or 0),
            }
            if data["is_default"]:
                db.execute(
                    "UPDATE addresses SET is_default = 0 WHERE customer_id = ? AND kind = ?",
                    (customer["id"], data["kind"]),
                )
            if address:
                db.update("addresses", address["id"], data)
                db.audit("address", address["id"], "update", {"customer_id": customer["id"]})
                ok("Address updated.")
            else:
                data.update({"customer_id": customer["id"], "active": 1})
                new_id = db.insert("addresses", data)
                db.audit(
                    "address",
                    new_id,
                    "create",
                    {"customer_id": customer["id"], "kind": data["kind"]},
                )
                ok("Address added.")
            return redirect(
                url_for("customers.detail", customer_id=customer["id"], tab="addresses")
            )
    return render(
        "customers/address_form.html",
        "addresses.form",
        {"mode": mode, "validation": "error" if errors else None},
        spec=ADDRESS_FORM,
        values=values,
        errors=errors,
        mode=mode,
        customer=customer,
        address=address,
    )


@bp.route("/customers/<int:customer_id>/addresses/new", methods=["GET", "POST"])
@requires_perm("customers.edit")
@mapped(
    "addresses.form",
    roles=EDIT_ROLES,
    title="Address",
    states=[
        State(
            {"mode": "new"},
            fixture_sql="SELECT id AS customer_id FROM customers WHERE status='Active' ORDER BY id",
        ),
        State(
            {"mode": "new", "validation": "error"},
            method="POST",
            fixture_sql="SELECT id AS customer_id FROM customers WHERE status='Active' ORDER BY id",
            form={"kind": "shipping", "line1": ""},
            via="addresses.form.save",
        ),
    ],
)
def address_new(customer_id: int):
    return _address_form(get_or_404("customers", customer_id))


@bp.route("/addresses/<int:address_id>/edit", methods=["GET", "POST"])
@requires_perm("customers.edit")
@mapped(
    "addresses.form",
    roles=EDIT_ROLES,
    title="Address",
    states=[
        State(
            {"mode": "edit"},
            fixture_sql="SELECT a.id AS address_id FROM addresses a JOIN customers cu ON cu.id=a.customer_id WHERE a.active=1 AND cu.status='Active' ORDER BY a.id",
        ),
        State(
            {"mode": "edit", "validation": "error"},
            method="POST",
            fixture_sql="SELECT a.id AS address_id FROM addresses a JOIN customers cu ON cu.id=a.customer_id WHERE a.active=1 AND cu.status='Active' ORDER BY a.id",
            form={"kind": "shipping", "line1": ""},
            via="addresses.form.save",
        ),
    ],
)
def address_edit(address_id: int):
    address = get_or_404("addresses", address_id, " AND active = 1")
    return _address_form(get_or_404("customers", address["customer_id"]), address)


@bp.post("/addresses/<int:address_id>/set-default")
@requires_perm("customers.edit")
@mapped(
    "customers.detail",
    roles=EDIT_ROLES,
    action=True,
    states=[
        State(
            {},
            method="POST",
            fixture_sql="SELECT id AS address_id FROM addresses WHERE active=1 AND is_default=0 ORDER BY id",
            expect=302,
            emit=False,
        )
    ],
)
def address_set_default(address_id: int):
    address = get_or_404("addresses", address_id, " AND active = 1")
    db.execute(
        "UPDATE addresses SET is_default = 0 WHERE customer_id = ? AND kind = ?",
        (address["customer_id"], address["kind"]),
    )
    db.execute("UPDATE addresses SET is_default = 1 WHERE id = ?", (address_id,))
    db.audit("address", address_id, "update", {"is_default": 1})
    ok("Default address updated.")
    return redirect(
        url_for("customers.detail", customer_id=address["customer_id"], tab="addresses")
    )


@bp.post("/addresses/<int:address_id>/delete")
@requires_perm("customers.edit")
@mapped(
    "customers.detail",
    roles=EDIT_ROLES,
    action=True,
    states=[
        State(
            {},
            method="POST",
            fixture_sql="SELECT id AS address_id FROM addresses WHERE active=1 AND is_default=0 ORDER BY id",
            expect=302,
            emit=False,
        )
    ],
)
def address_delete(address_id: int):
    address = get_or_404("addresses", address_id, " AND active = 1")
    db.execute("UPDATE addresses SET active = 0, is_default = 0 WHERE id = ?", (address_id,))
    db.audit("address", address_id, "delete", {"customer_id": address["customer_id"]})
    ok("Address deleted.")
    return redirect(
        url_for("customers.detail", customer_id=address["customer_id"], tab="addresses")
    )


ALL_ROLES = ALL
