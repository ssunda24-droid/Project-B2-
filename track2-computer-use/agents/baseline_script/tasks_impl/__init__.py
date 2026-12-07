"""Registry of deterministic Playwright scripts for the script-only baseline (no LLM).

Each entry is ``REGISTRY[task_id] = fn(page, task, counter)`` where ``task`` is the parsed
``task.json`` (``task["inputs"]`` carries the generated values) and ``counter`` counts
scripted steps for ``agent_report.json``.

The scripts are written the way a scripted-RPA engineer would write them against the base
practice app (profile ``none``): fixed URLs, form fields addressed by their visible label
(``get_by_label``), buttons and links by their visible text (``get_by_role``), the one form
that has a stable DOM id by ``#id``, and table rows by the text they contain. They do not
retry, do not read the screen to decide what to do next, and do not know about overlays or
renamed labels. That is deliberate: the baseline is expected to be ~100 % on ``none`` and to
break under the change simulator (``rename_labels``, ``detach_labels``, ``inject_modal_notice``,
``flaky_submit`` ...). Its brittleness matrix is the bar a hybrid agent has to beat.

Implemented set (12 tasks, every category and tier):

======  ===============  ======  ==========
task    category         tier    role
======  ===============  ======  ==========
T-001   create           short   sales
T-004   create           medium  warehouse
T-007   create           medium  sales
T-009   update           short   sales
T-012   update           short   sales_mgr
T-013   update           medium  sales
T-015   multi-entity     medium  warehouse
T-016   multi-entity     medium  sales_mgr
T-018   multi-entity     long    warehouse
T-023   search-and-act   short   service
T-028   undo             short   sales
T-029   undo             medium  sales_mgr
======  ===============  ======  ==========
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any


class StepCounter:
    def __init__(self) -> None:
        self.steps = 0

    def add(self, n: int = 1) -> None:
        self.steps += n


Script = Callable[[Any, dict[str, Any], StepCounter], None]
REGISTRY: dict[str, Script] = {}


def register(task_id: str) -> Callable[[Script], Script]:
    def deco(fn: Script) -> Script:
        REGISTRY[task_id] = fn
        return fn

    return deco


class UI:
    """Thin wrapper over a Playwright page: every UI action is one scripted step.

    ``click`` waits for the document the click leads to (every action in Meridian is a full
    page load); ``select`` uses the visible option label; ``row(text)`` returns the table row
    containing ``text`` so row actions can be addressed without column positions.
    """

    def __init__(self, page: Any, task: dict[str, Any], counter: StepCounter) -> None:
        self.page = page
        self.base = task["app_url"].rstrip("/")
        self.counter = counter

    # navigation ---------------------------------------------------------------------
    def goto(self, path: str) -> None:
        self.page.goto(f"{self.base}{path}")
        self.page.wait_for_load_state("load")
        self.counter.add()

    def click(self, locator: Any) -> None:
        locator.click()
        self.page.wait_for_load_state("load")
        self.counter.add()

    def click_link(self, name: str, scope: Any = None) -> None:
        self.click((scope or self.page).get_by_role("link", name=name, exact=True))

    def click_button(self, name: str, scope: Any = None) -> None:
        self.click((scope or self.page).get_by_role("button", name=name, exact=True))

    def click_tab(self, name: str) -> None:
        self.click(self.page.get_by_role("tab", name=name, exact=True))

    # form fields --------------------------------------------------------------------
    def fill(self, label: str | re.Pattern[str], value: str, scope: Any = None) -> None:
        (scope or self.page).get_by_label(label).fill(str(value))
        self.counter.add()

    def select(self, label: str | re.Pattern[str], option_label: str, scope: Any = None) -> None:
        (scope or self.page).get_by_label(label).select_option(label=option_label)
        self.counter.add()

    def select_reload(self, label: str | re.Pattern[str], option_label: str) -> None:
        """Select on a dependent dropdown that auto-submits the form (``_reload=1``)."""
        with self.page.expect_navigation():
            self.page.get_by_label(label).select_option(label=option_label)
        self.page.wait_for_load_state("load")
        self.counter.add()

    def set_checkbox(self, locator: Any, checked: bool) -> None:
        if locator.is_checked() != checked:
            locator.set_checked(checked)
            self.counter.add()

    # lookups -------------------------------------------------------------------------
    def row(self, text: str) -> Any:
        # The page chrome is itself a <table>, so restrict to innermost rows (no nested <tr>).
        rows = self.page.locator("tr", has_text=text)
        return rows.filter(has_not=self.page.locator("tr"))

    def text_after(self, prefix: str) -> str:
        """Return the text following ``prefix`` in the element that contains it."""
        el = self.page.get_by_text(prefix).first
        txt = el.inner_text()
        self.counter.add()
        return txt.split(prefix, 1)[1].strip()


# --------------------------------------------------------------------------- create ----


@register("T-001")
def t_001_add_contact(page: Any, task: dict[str, Any], counter: StepCounter) -> None:
    """Add a non-primary contact to customer C-10001 (Ashford Fabrication LLC)."""
    ui = UI(page, task, counter)
    c = task["inputs"]["contact"]
    ui.goto("/customers/1?tab=contacts")
    ui.click_link("New Contact")
    ui.fill("First Name", c["first_name"])
    ui.fill("Last Name", c["last_name"])
    ui.fill("Title", c["title"])
    ui.fill("Email", c["email"])
    ui.fill("Phone", c["phone"])
    ui.set_checkbox(page.get_by_label("Primary contact"), False)
    ui.click_button("Save Contact")


@register("T-004")
def t_004_create_part(page: Any, task: dict[str, Any], counter: StepCounter) -> None:
    """Create a part in Controls & Power > Relays & I/O (dependent category dropdown)."""
    ui = UI(page, task, counter)
    p = task["inputs"]["part"]
    ui.goto("/parts/new")
    ui.fill("Part No.", p["part_no"])
    ui.fill("Description", p["description"])
    # "Category" would also match "Subcategory" as a substring; anchor it.
    ui.select_reload(re.compile(r"^Category"), "Controls & Power")
    ui.select("Subcategory", "Relays & I/O")
    ui.select("UOM", "EA")
    ui.fill("Unit Price", p["unit_price_text"])
    ui.fill("On Hand", "0")
    ui.fill("Reorder Point", str(p["reorder_point"]))
    ui.select("Status", "Active")
    ui.set_checkbox(page.get_by_label("Hazmat"), False)
    ui.click_button("Save Part")


@register("T-007")
def t_007_customer_with_billing_address(
    page: Any, task: dict[str, Any], counter: StepCounter
) -> None:
    """Create a customer, then add a billing address from its Addresses tab."""
    ui = UI(page, task, counter)
    c = task["inputs"]["customer"]
    a = task["inputs"]["address"]
    ui.goto("/customers/new")
    ui.fill("Name", c["name"])
    ui.select("Type", "Distributor")
    ui.select("Region", c["region"])
    ui.select("Payment Terms", "NET45")
    ui.fill("Credit Limit", c["credit_limit_text"])
    ui.click_button("Save Customer")  # lands on the new customer's detail page
    ui.click_tab("Addresses")
    ui.click_link("New Address")
    ui.select("Kind", "Billing")
    ui.fill("Address Line 1", a["line1"])
    ui.fill("City", a["city"])
    ui.fill("State", a["state"])
    ui.fill("Postal Code", a["postal_code"])
    ui.fill("Country", "USA")
    ui.click_button("Save Address")


# --------------------------------------------------------------------------- update ----


@register("T-009")
def t_009_update_contact_phone(page: Any, task: dict[str, Any], counter: StepCounter) -> None:
    """Edit Priya Natarajan (C-10002) from the Contacts tab and change the phone."""
    ui = UI(page, task, counter)
    ui.goto("/customers/2?tab=contacts")
    ui.click_link("Edit", scope=ui.row("Priya Natarajan"))
    ui.fill("Phone", task["inputs"]["contact"]["phone"])
    ui.click_button("Save Contact")


@register("T-012")
def t_012_approve_order(page: Any, task: dict[str, Any], counter: StepCounter) -> None:
    """Approve SO-2026-00002 through the Approve modal."""
    ui = UI(page, task, counter)
    ui.goto("/orders/2")
    ui.click_link("Approve")
    ui.click_button("Approve")


@register("T-013")
def t_013_inline_line_edit(page: Any, task: dict[str, Any], counter: StepCounter) -> None:
    """Change the TC-2001-K line quantity on draft SO-2026-00001 with the inline editor."""
    ui = UI(page, task, counter)
    ui.goto("/orders/1")
    ui.click_link("Edit", scope=ui.row("TC-2001-K"))
    form = page.locator("#form-line-edit-form")  # the inline editor has a stable id
    ui.fill("Qty", str(task["inputs"]["line"]["qty"]), scope=form)
    ui.click_button("Save", scope=form)


# --------------------------------------------------------------------- multi-entity ----


def _mark_shipped(ui: UI, carrier: str, tracking_no: str, ship_date: str) -> None:
    ui.click_link("Mark Shipped")
    ui.select("Carrier", carrier)
    ui.fill("Tracking No.", tracking_no)
    ui.fill("Ship Date", ship_date)
    ui.click_button("Mark Shipped")


@register("T-015")
def t_015_pick_and_ship_full(page: Any, task: dict[str, Any], counter: StepCounter) -> None:
    """Start picking SO-2026-00003, ship both lines in one shipment, mark it shipped."""
    ui = UI(page, task, counter)
    s = task["inputs"]["shipment"]
    ui.goto("/orders/3")
    ui.click_button("Start Picking")
    ui.click_link("New Shipment")
    for part_no, qty in (("HX-1001-A", "1"), ("FM-4001-N", "1")):
        row = ui.row(part_no)
        ui.set_checkbox(row.locator("input[type=checkbox]"), True)
        row.locator("input[type=text]").fill(qty)
        counter.add()
    ui.select("Carrier", s["carrier"])
    ui.click_button("Create Shipment")  # lands on the Planned shipment
    _mark_shipped(ui, s["carrier"], s["tracking_no"], s["ship_date"])


@register("T-016")
def t_016_pay_remaining_balance(page: Any, task: dict[str, Any], counter: StepCounter) -> None:
    """Record one payment for the balance shown on INV-2026-00002."""
    ui = UI(page, task, counter)
    p = task["inputs"]["payment"]
    ui.goto("/invoices/2")
    ui.click_link("Record Payment")
    balance = ui.text_after("Balance due:")  # e.g. "$1,241.40" as displayed in the modal
    ui.fill("Amount", balance)
    ui.select("Method", p["method"])
    ui.fill("Paid On", p["paid_on"])
    ui.fill("Reference", p["reference"])
    ui.click_button("Record Payment")


@register("T-018")
def t_018_partial_shipment(page: Any, task: dict[str, Any], counter: StepCounter) -> None:
    """Ship HX-1001-A x3 and CK-9001-H x1 of SO-2026-00009; leave RM-3001-D open."""
    ui = UI(page, task, counter)
    s = task["inputs"]["shipment"]
    ui.goto("/orders/9")
    ui.click_button("Start Picking")
    ui.click_link("New Shipment")
    for part_no, qty in (("HX-1001-A", "3"), ("CK-9001-H", "1")):
        row = ui.row(part_no)
        ui.set_checkbox(row.locator("input[type=checkbox]"), True)
        row.locator("input[type=text]").fill(qty)
        counter.add()
    ui.set_checkbox(ui.row("RM-3001-D").locator("input[type=checkbox]"), False)
    ui.select("Carrier", "Freightline")
    ui.click_button("Create Shipment")
    _mark_shipped(ui, "Freightline", s["tracking_no"], s["ship_date"])


# ------------------------------------------------------------------- search-and-act ----


@register("T-023")
def t_023_assign_telemetry_ticket(page: Any, task: dict[str, Any], counter: StepCounter) -> None:
    """Filter the ticket list by the summary, open Lakeshore's hit, assign it to Sol Service."""
    ui = UI(page, task, counter)
    summary = "Pump station telemetry dropout"
    ui.goto("/tickets")
    ui.fill("Search", summary)
    ui.click_button("Filter")
    # Several tickets share the summary; the customer column pins the one we want.
    row = ui.row(summary).filter(has_text="Lakeshore Water District")
    ui.click(row.get_by_role("link").first)  # the ticket number link
    ui.click_link("Assign")
    ui.select("Assignee", "Sol Service (svc2)")  # options read "Full Name (username)"
    ui.click_button("Assign")


# ----------------------------------------------------------------------------- undo ----


@register("T-028")
def t_028_restore_contact_title(page: Any, task: dict[str, Any], counter: StepCounter) -> None:
    """Put Dana Whitcomb's title back to Purchasing Manager."""
    ui = UI(page, task, counter)
    ui.goto("/customers/1?tab=contacts")
    ui.click_link("Edit", scope=ui.row("Dana Whitcomb"))
    ui.fill("Title", "Purchasing Manager")
    ui.click_button("Save Contact")


@register("T-029")
def t_029_release_and_reapprove(page: Any, task: dict[str, Any], counter: StepCounter) -> None:
    """Release the accidental hold on SO-2026-00003 and approve it again."""
    ui = UI(page, task, counter)
    ui.goto("/orders/3")
    ui.click_button("Release Hold")  # On Hold -> Submitted
    ui.click_link("Approve")
    ui.click_button("Approve")
