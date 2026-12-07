"""B2 workflows with LLM-assisted UI recovery."""

from __future__ import annotations

import json
import os
import re
import time
import traceback
from pathlib import Path
from typing import Any

from llm_client import (
    choose_form_fields,
    choose_dialog_button,
    choose_login_controls,
    choose_phone_field,
    configured_model,
    estimate_cost_usd,
    llm_is_configured,
)


class Counts:
    def __init__(self) -> None:
        self.scripted = 0
        self.llm = 0
        self.llm_calls = 0
        self.model = "none"
        self.token_usage = {"input_tokens": 0, "output_tokens": 0}
        self.cost_usd: float | None = None
        self.llm_recoveries: list[str] = []
        self.maintenance_notices = 0

    def record_llm_usage(self, usage: dict[str, int]) -> None:
        for key in self.token_usage:
            self.token_usage[key] += usage[key]
        self.cost_usd = estimate_cost_usd(self.token_usage)


def write_report(run_dir: Path, counts: Counts, model: str, notes: str) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "actions": counts.scripted + counts.llm,
        "llm_calls": counts.llm_calls,
        "llm_steps": counts.llm,
        "llm_recoveries": counts.llm_recoveries,
        "scripted_steps": counts.scripted,
        "maintenance_notices_dismissed": counts.maintenance_notices,
        "model": model,
        "notes": notes,
    }
    if counts.cost_usd is not None:
        report["cost_usd"] = counts.cost_usd
    (run_dir / "agent_report.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )


def launch_browser(playwright: Any, *, headless: bool) -> Any:
    """Prefer the harness browser helper, with Playwright's normal launch as fallback."""
    slow_mo = 0 if headless else int(os.environ.get("T2_SLOW_MO_MS", "0"))
    try:
        from t2harness.crawler.dom import launch_chromium
    except ImportError:
        return playwright.chromium.launch(headless=headless, slow_mo=slow_mo)
    return launch_chromium(playwright, headless=headless, slow_mo=slow_mo)


def visible_control_descriptions(page: Any) -> list[dict[str, Any]]:
    """Read visible login-control metadata without reading input values."""
    return page.locator("input:visible, button:visible").evaluate_all(
        """elements => elements.map((el, index) => ({
            index,
            tag: el.tagName.toLowerCase(),
            type: (el.getAttribute('type') || '').toLowerCase(),
            label: el.labels ? Array.from(el.labels).map(x => x.innerText.trim()).join(' ') : '',
            aria_label: el.getAttribute('aria-label') || '',
            placeholder: el.getAttribute('placeholder') || '',
            name: el.getAttribute('name') || '',
            id: el.getAttribute('id') || '',
            text: el.tagName.toLowerCase() === 'button' ? el.innerText.trim() : '',
            disabled: Boolean(el.disabled)
        }))"""
    )


def validate_login_decision(
    decision: dict[str, int], candidates: list[dict[str, Any]]
) -> None:
    """Restrict model choices to plausible, visible form controls."""
    indexes = [decision["username_index"], decision["password_index"], decision["submit_index"]]
    if len(set(indexes)) != 3 or any(index < 0 or index >= len(candidates) for index in indexes):
        raise RuntimeError("LLM selected invalid or repeated login-control indexes")

    username = candidates[decision["username_index"]]
    password = candidates[decision["password_index"]]
    submit = candidates[decision["submit_index"]]
    username_type = username["type"] or "text"
    submit_type = submit["type"]

    if username["tag"] != "input" or username_type not in {"text", "email", "search"}:
        raise RuntimeError("LLM did not select a text-like username input")
    if password["tag"] != "input" or password["type"] != "password":
        raise RuntimeError("LLM did not select a password input")
    if submit["tag"] != "button" and not (
        submit["tag"] == "input" and submit_type in {"submit", "button"}
    ):
        raise RuntimeError("LLM did not select a submit control")
    if any(candidates[index]["disabled"] for index in indexes):
        raise RuntimeError("LLM selected a disabled login control")


def fill_and_submit_login(
    page: Any, username: str, password: str, counts: Counts
) -> bool:
    """Use known labels first; ask the model only when a known login control is missing."""
    username_by_label = page.get_by_label(re.compile(r"^Username(?:\s*\*)?$"))
    password_by_label = page.get_by_label(re.compile(r"^Password(?:\s*\*)?$"))
    submit_by_name = page.get_by_role("button", name="Sign In", exact=True)

    if username_by_label.count() and password_by_label.count() and submit_by_name.count():
        username_by_label.fill(username)
        counts.scripted += 1
        password_by_label.fill(password)
        counts.scripted += 1
        submit_by_name.click()
        counts.scripted += 1
        page.wait_for_load_state("load")
        return False

    # Validate configuration before counting this as an API call.
    if not llm_is_configured():
        raise RuntimeError(
            "LLM login recovery requires OPENAI_API_KEY and OPENAI_BASE_URL "
            "(or their T2_LLM_* fallbacks)"
        )

    candidates = visible_control_descriptions(page)
    counts.model = configured_model()
    counts.llm_calls += 1
    decision, usage = choose_login_controls(candidates)
    counts.record_llm_usage(usage)
    validate_login_decision(decision, candidates)
    counts.llm += 1
    counts.llm_recoveries.append("login")

    controls = page.locator("input:visible, button:visible")
    controls.nth(decision["username_index"]).fill(username)
    counts.scripted += 1
    controls.nth(decision["password_index"]).fill(password)
    counts.scripted += 1
    controls.nth(decision["submit_index"]).click()
    counts.scripted += 1
    page.wait_for_load_state("load")
    return True


def run_t001(page: Any, task: dict[str, Any], counts: Counts) -> None:
    """Add the requested non-primary contact to Ashford Fabrication."""
    base_url = os.environ["T2_APP_URL"].rstrip("/")
    contact = task["inputs"]["contact"]

    customer_path = "/customers/1"
    contacts_url = f"{base_url}{customer_path}?tab=contacts"
    new_contact_path = f"{customer_path}/contacts/new"
    page.goto(contacts_url)
    counts.scripted += 1
    if page.url != contacts_url:
        raise RuntimeError("Navigation did not reach the expected customer Contacts tab")
    page.locator(f'a[href="{new_contact_path}"]').click()
    counts.scripted += 1

    form = page.locator(f'form[action="{new_contact_path}"]')
    text_fields = ("first_name", "last_name", "title", "email", "phone")
    # Resolve every control before changing any field on the form.
    fields = resolve_form_fields(
        form,
        {
            "first_name": {"text"}, "last_name": {"text"}, "title": {"text"},
            "email": {"text", "email"}, "phone": {"text", "tel"}, "is_primary": {"checkbox"},
        },
        counts,
        recovery="contact_create",
        form_context="new-contact form",
    )
    for key in text_fields:
        fields[key].fill(str(contact[key]))
        counts.scripted += 1

    # Preserve the task's explicit requirement that the new contact is not primary.
    fields["is_primary"].uncheck()
    counts.scripted += 1
    form.locator('button[type="submit"]').click()
    counts.scripted += 1

    # This is a UI-level sanity check, not the authoritative task grade.
    page.get_by_text(contact["email"], exact=True).wait_for(state="visible")


def describe_form_inputs(form: Any, selector: str) -> tuple[list[Any], list[dict[str, Any]]]:
    controls = [
        control
        for control in form.locator(selector).element_handles()
        if control.is_editable()
    ]
    # Read labels from the surrounding row so detached labels still provide context.
    # Collect control metadata only and leave field values out of the model request.
    candidates = [
        {
            "index": index,
            **control.evaluate("""field => {
                const previous = field.previousElementSibling;
                const label = field.labels?.[0]
                    ?? (previous?.matches('label, span') ? previous : null)
                    ?? field.closest('tr')?.querySelector('th');
                return {
                    label: label?.innerText.trim() ?? '',
                    name: field.name,
                    type: field.type,
                    ...(field instanceof HTMLSelectElement ? {
                        option_labels: Array.from(field.options).slice(0, 6).map(
                            option => option.label
                        )
                    } : {})
                };
            }"""),
        }
        for index, control in enumerate(controls)
    ]
    return controls, candidates


def validate_form_input(field: Any, form_element: Any) -> None:
    if not field.evaluate("(input, form) => input.isConnected && input.form === form", form_element):
        raise RuntimeError("Selected input is no longer in the expected form")
    if not field.is_visible() or not field.is_editable():
        raise RuntimeError("Selected input is no longer visible and editable")


def resolve_form_fields(
    form: Any,
    allowed_types: dict[str, set[str]],
    counts: Counts,
    *,
    recovery: str,
    form_context: str,
) -> dict[str, Any]:
    """Find fields by name and ask the model about missing controls."""
    form.wait_for(state="visible")
    form_element = form.element_handle()
    controls, candidates = describe_form_inputs(
        form, 'input:is([type="text"], [type="email"], [type="tel"], [type="checkbox"]):visible,'
        'select:visible, textarea:visible'
    )
    selected: dict[str, int] = {}
    for key in allowed_types:
        matches = [
            candidate["index"] for candidate in candidates
            if candidate["name"] == key and candidate["type"] in allowed_types[key]
        ]
        if len(matches) == 1:
            selected[key] = matches[0]

    missing = [key for key in allowed_types if key not in selected]
    compatible = {
        key: [
            candidate["index"] for candidate in candidates
            if candidate["index"] not in selected.values()
            and candidate["type"] in allowed_types[key]
        ]
        for key in missing
    }
    # Use a type match only if one control fits this field and no other missing field.
    for key, indexes in compatible.items():
        if len(indexes) == 1 and sum(indexes[0] in other for other in compatible.values()) == 1:
            selected[key] = indexes[0]
    missing = [key for key in missing if key not in selected]

    if missing:
        # Reserve controls already matched by name and resolve the rest in one call.
        used = set(selected.values())
        available = [candidate for candidate in candidates if candidate["index"] not in used]
        if len(available) < len(missing):
            raise RuntimeError(f"The {form_context} has too few editable inputs")
        if not llm_is_configured():
            raise RuntimeError(f"LLM recovery for the {form_context} requires model configuration")
        counts.model = configured_model()
        counts.llm_calls += 1
        decision, usage = choose_form_fields(available, missing, form_context)
        counts.record_llm_usage(usage)
        for key in missing:
            index = decision[key]
            if index is None or not 0 <= index < len(controls) or index in used:
                raise RuntimeError(f"LLM did not identify distinct fields in the {form_context}")
            if candidates[index]["type"] not in allowed_types[key]:
                raise RuntimeError(f"LLM selected an unexpected field type in the {form_context}")
            selected[key] = index
            used.add(index)

    # Confirm the matched controls still belong to this form before filling them.
    fields = {key: controls[index] for key, index in selected.items()}
    for field in fields.values():
        validate_form_input(field, form_element)
    if missing:
        counts.llm += 1
        counts.llm_recoveries.append(recovery)
    return fields


def recover_phone_field(form: Any, counts: Counts) -> Any:
    """Ask the model to select a visible input from the contact edit form."""
    form_element = form.element_handle()
    controls, candidates = describe_form_inputs(
        form, 'input:is([type="text"], [type="tel"]):visible'
    )
    if not controls:
        raise RuntimeError("No visible editable phone-field candidates")
    if not llm_is_configured():
        raise RuntimeError("LLM phone-field recovery requires model configuration")
    counts.model = configured_model()
    counts.llm_calls += 1
    index, usage = choose_phone_field(candidates)
    counts.record_llm_usage(usage)
    if index is None or not 0 <= index < len(controls):
        raise RuntimeError("LLM did not identify a valid phone-field candidate")
    field = controls[index]
    validate_form_input(field, form_element)
    counts.llm += 1
    counts.llm_recoveries.append("contact_phone")
    return field


def run_t009(page: Any, task: dict[str, Any], counts: Counts) -> None:
    """Update Priya Natarajan's phone number at Brightwater Controls."""
    base_url = os.environ["T2_APP_URL"].rstrip("/")
    contacts_url = f"{base_url}/customers/2?tab=contacts"
    phone = str(task["inputs"]["contact"]["phone"])

    page.goto(contacts_url)
    counts.scripted += 1
    page.wait_for_url(contacts_url)

    contact_row = page.get_by_role("row").filter(
        has=page.get_by_role("cell", name="Priya Natarajan", exact=True)
    )
    contact_row.locator('a[href^="/contacts/"][href$="/edit"]').click()
    counts.scripted += 1
    form = page.locator('form[action^="/contacts/"][action$="/edit"]')
    phone_field = form.get_by_label("Phone", exact=True)

    form.wait_for(state="visible")
    if phone_field.count() != 1 or not phone_field.is_visible() or not phone_field.is_editable():
        phone_field = recover_phone_field(form, counts)

    phone_field.fill(phone)
    counts.scripted += 1
    form.locator('button[type="submit"]').click()
    counts.scripted += 1

    page.wait_for_url(contacts_url)
    contact_row.get_by_role("cell", name=phone, exact=True).wait_for(
        state="visible"
    )


def dismiss_maintenance_notice(page: Any, counts: Counts) -> None:
    """Ask the model how to dismiss the maintenance notice and validate its choice."""
    notice = page.get_by_role("alertdialog").filter(has_text="scheduled maintenance")
    if not notice.is_visible():
        return

    dialog = notice.element_handle()
    buttons = [button for button in notice.get_by_role("button").element_handles() if button.is_visible()]
    if not buttons:
        raise RuntimeError("Maintenance notice has no visible buttons")
    candidates = [
        {"index": index, "label": button.inner_text().strip()}
        for index, button in enumerate(buttons)
    ]
    if not llm_is_configured():
        raise RuntimeError("LLM maintenance-dialog recovery requires model configuration")
    counts.model = configured_model()
    counts.llm_calls += 1
    index, usage = choose_dialog_button(dialog.inner_text().strip(), candidates)
    counts.record_llm_usage(usage)
    if index is None or not 0 <= index < len(buttons):
        raise RuntimeError("LLM did not identify a valid maintenance dialog button")

    # Only allow the original notice's visible and enabled OK button.
    button = buttons[index]
    if (
        not button.evaluate("(button, dialog) => button.isConnected && dialog.contains(button)", dialog)
        or not button.is_visible()
        or not button.is_enabled()
        or button.inner_text().strip() != "OK"
    ):
        raise RuntimeError("LLM did not choose the allowed maintenance dismissal button")
    button.click()
    notice.wait_for(state="hidden")
    counts.scripted += 1
    counts.maintenance_notices += 1
    counts.llm += 1
    counts.llm_recoveries.append("maintenance_dialog")


def run_t015(page: Any, task: dict[str, Any], counts: Counts) -> None:
    """Pick SO-2026-00003 and ship both lines in one shipment."""
    from playwright.sync_api import expect

    shipment = task["inputs"]["shipment"]
    base_url = os.environ["T2_APP_URL"].rstrip("/")
    order_number = "SO-2026-00003"
    order_path = "/orders/3"
    create_path = f"{order_path}/shipments/new"

    def detail(label: str) -> Any:
        return page.get_by_role("rowheader", name=label, exact=True).locator(
            "xpath=following-sibling::td"
        )

    def submit(form: Any) -> None:
        form.locator('button[type="submit"]:visible').click()
        counts.scripted += 1

    page.goto(f"{base_url}{order_path}")
    counts.scripted += 1
    expect(detail("Order No.")).to_have_text(order_number)
    expect(detail("Status")).to_have_text("Approved")
    submit(page.locator(f'form[action="{order_path}/start-picking"]'))
    expect(detail("Status")).to_have_text("Picking")

    page.locator(f'a[href="{create_path}"]:visible').click()
    counts.scripted += 1
    expect(page.get_by_role("heading", name=f"New Shipment for {order_number}")).to_be_visible()
    create_form = page.locator(f'form[action="{create_path}"]')
    expect(create_form.locator('input[type="checkbox"]:visible')).to_have_count(2)
    for part_number in ("HX-1001-A", "FM-4001-N"):
        row = create_form.get_by_role("row").filter(
            has=page.get_by_role("cell", name=part_number, exact=True)
        )
        quantity = row.locator('input[type="text"]:visible')
        expect(quantity).to_have_value(re.compile(r"^1(?:\.0+)?$"))
        row.get_by_role("checkbox").check()
        counts.scripted += 1
        quantity.fill("1")
        counts.scripted += 1
    create_form.locator("select:visible").select_option(label=shipment["carrier"])
    counts.scripted += 1
    submit(create_form)

    expect(page).to_have_url(re.compile(rf"^{re.escape(base_url)}/shipments/\d+$"))
    shipment_path = page.url.removeprefix(base_url)
    expect(detail("Status")).to_have_text("Planned")
    expect(page.get_by_role("link", name=order_number, exact=True)).to_have_attribute(
        "href", order_path
    )
    page.locator(f'a[href="{shipment_path}?modal=mark_shipped"]:visible').click()
    counts.scripted += 1
    ship_form = page.locator(f'form[action="{shipment_path}/ship"]')
    fields = resolve_form_fields(
        ship_form,
        {"carrier": {"select-one"}, "tracking_no": {"text"}, "ship_date": {"text"}},
        counts,
        recovery="shipment_fields",
        form_context="mark shipment as shipped form",
    )
    fields["carrier"].select_option(label=shipment["carrier"])
    fields["tracking_no"].fill(shipment["tracking_no"])
    fields["ship_date"].fill(shipment["ship_date"])
    counts.scripted += 3
    submit(ship_form)
    expect(detail("Status")).to_have_text("Shipped")
    expect(detail("Tracking No.")).to_have_text(shipment["tracking_no"])
    expect(detail("Carrier")).to_have_text(shipment["carrier"])
    expect(detail("Ship Date")).to_have_text(shipment["ship_date"])
    page.locator(f'a[href="{order_path}"]:visible').first.click()
    counts.scripted += 1
    expect(detail("Order No.")).to_have_text(order_number)
    expect(detail("Status")).to_have_text("Shipped")


def run_t017(page: Any, task: dict[str, Any], counts: Counts) -> None:
    """Assign ST-00001 to Sky Service and start work on it."""
    from playwright.sync_api import expect

    base_url = os.environ["T2_APP_URL"].rstrip("/")
    ticket_number = "ST-00001"
    assignee = "Sky Service"
    page.goto(f"{base_url}/tickets?q={ticket_number}")
    counts.scripted += 1
    dismiss_maintenance_notice(page, counts)
    ticket_link = page.locator('a[href^="/tickets/"]').and_(
        page.get_by_role("link", name=ticket_number, exact=True)
    )
    ticket_link.click()
    counts.scripted += 1
    dismiss_maintenance_notice(page, counts)

    # Read each summary value from the cell next to its heading.
    def detail_cell(heading: str) -> Any:
        return page.get_by_role("rowheader", name=heading, exact=True).or_(
            page.get_by_role("columnheader", name=heading, exact=True)
        ).locator("xpath=following-sibling::td")

    expect(detail_cell("Ticket No.")).to_have_text(ticket_number)
    expect(detail_cell("Status")).to_have_text("New")
    expect(detail_cell("Assignee")).to_be_empty()

    ticket_path = page.url.removeprefix(base_url)
    page.locator(f'a[href="{ticket_path}?modal=assign"]').click()
    counts.scripted += 1
    dismiss_maintenance_notice(page, counts)
    assign_form = page.locator(f'form[action="{ticket_path}/assign"]')
    assignee_select = assign_form.locator("select")
    # Meridian displays the full name followed by the username in parentheses.
    assignee_option = assignee_select.get_by_role(
        "option", name=re.compile(rf"^{re.escape(assignee)} \([^)]+\)$")
    )
    assignee_select.select_option(label=assignee_option.inner_text())
    counts.scripted += 1
    assign_form.locator('button[type="submit"]').click()
    counts.scripted += 1
    dismiss_maintenance_notice(page, counts)

    # Verify the assignment before advancing the ticket to the next status.
    expect(detail_cell("Ticket No.")).to_have_text(ticket_number)
    expect(detail_cell("Status")).to_have_text("Assigned")
    expect(detail_cell("Assignee")).to_have_text(assignee)
    page.locator(f'form[action="{ticket_path}/start"] button[type="submit"]').click()
    counts.scripted += 1
    expect(detail_cell("Ticket No.")).to_have_text(ticket_number)
    expect(detail_cell("Status")).to_have_text("In Progress")
    expect(detail_cell("Assignee")).to_have_text(assignee)
def run_t023(page: Any, task: dict[str, Any], counts: Counts) -> None:
    """Find the telemetry ticket and assign it to Sol Service."""
    from urllib.parse import urlencode

    from playwright.sync_api import expect

    base_url = os.environ["T2_APP_URL"].rstrip("/")
    summary = "Pump station telemetry dropout"
    customer = "Lakeshore Water District"
    assignee = "Sol Service"

    query = urlencode({"q": summary, "status": "New"})
    page.goto(f"{base_url}/tickets?{query}")
    counts.scripted += 1
    dismiss_maintenance_notice(page, counts)

    # Start from the summary cell's own row to skip the outer layout table.
    summary_cell = page.get_by_role("cell", name=summary, exact=True)
    ticket_row = summary_cell.locator("xpath=parent::tr").filter(
        has=page.get_by_role("cell", name=customer, exact=True)
    )
    expect(ticket_row).to_have_count(1)
    ticket_row.locator('a[href^="/tickets/"]').click()
    counts.scripted += 1
    dismiss_maintenance_notice(page, counts)

    def detail_cell(heading: str) -> Any:
        return page.get_by_role("rowheader", name=heading, exact=True).or_(
            page.get_by_role("columnheader", name=heading, exact=True)
        ).locator("xpath=following-sibling::td")

    expect(detail_cell("Summary")).to_have_text(summary)
    expect(detail_cell("Status")).to_have_text("New")
    expect(detail_cell("Assignee")).to_be_empty()

    ticket_path = page.url.removeprefix(base_url)
    page.locator(f'a[href="{ticket_path}?modal=assign"]').click()
    counts.scripted += 1
    dismiss_maintenance_notice(page, counts)

    assign_form = page.locator(f'form[action="{ticket_path}/assign"]')
    assignee_select = assign_form.locator("select")
    # The visible option includes the username in parentheses.
    assignee_option = assignee_select.get_by_role(
        "option", name=re.compile(rf"^{re.escape(assignee)} \([^)]+\)$")
    )
    assignee_select.select_option(label=assignee_option.inner_text())
    counts.scripted += 1
    assign_form.locator('button[type="submit"]').click()
    counts.scripted += 1
    dismiss_maintenance_notice(page, counts)

    expect(detail_cell("Summary")).to_have_text(summary)
    expect(detail_cell("Status")).to_have_text("Assigned")
    expect(detail_cell("Assignee")).to_have_text(assignee)


def run_t006(page: Any, task: dict[str, Any], counts: Counts) -> None:
    """Create a draft through the three-step order wizard."""
    from playwright.sync_api import expect

    base_url = os.environ["T2_APP_URL"].rstrip("/")
    wizard_path = "/orders/new/step"
    customer = "C-10011 Kestrel Aerospace Components"
    order = task["inputs"]["order"]
    lines = (("HX-1001-A", "2"), ("RM-3001-D", "5"))

    def select_option(select: Any, pattern: re.Pattern[str]) -> None:
        labels = select.evaluate("field => Array.from(field.options, option => option.label)")
        matches = [label for label in labels if pattern.search(label)]
        if len(matches) != 1:
            raise RuntimeError(f"Expected one wizard option matching {pattern.pattern}")
        select.select_option(label=matches[0])
        counts.scripted += 1

    page.goto(f"{base_url}{wizard_path}1")
    counts.scripted += 1
    dismiss_maintenance_notice(page, counts)
    customer_form = page.locator(f'form[action="{wizard_path}1"]')
    customer_field = resolve_form_fields(
        customer_form, {"customer_id": {"select-one"}}, counts,
        recovery="order_customer", form_context="order wizard customer selection",
    )["customer_id"]
    customer_field.select_option(label=customer)
    counts.scripted += 1

    # Selecting the customer reloads the form with its contacts and addresses.
    expect(customer_form.locator("select:visible")).to_have_count(3)
    dismiss_maintenance_notice(page, counts)
    # The option text identifies each dropdown even when its label and name change.
    contact_option = re.compile(r"^Grace Yamamoto(?: \([^)]+\))?$")
    default_address_option = re.compile(r" \(default\)$")
    for option in (contact_option, default_address_option):
        dropdown = customer_form.locator("select:visible").filter(
            has=page.locator("option").filter(has_text=option)
        )
        expect(dropdown).to_have_count(1)
        select_option(dropdown, option)
    customer_form.locator('button[value="next"]').click()
    counts.scripted += 1
    page.wait_for_url(f"{base_url}{wizard_path}2")

    # The Add Line button distinguishes this form from the row removal forms.
    line_form = page.locator(f'form[action="{wizard_path}2"]').filter(
        has=page.locator('button[value="add"]')
    )
    dismiss_maintenance_notice(page, counts)
    line_fields = resolve_form_fields(
        line_form, {"part_id": {"select-one"}, "qty": {"text"}}, counts,
        recovery="order_lines", form_context="order wizard add-line form",
    )
    # Adding a line reloads the page. Reuse the names observed on this form with fresh locators.
    part_name = json.dumps(line_fields["part_id"].get_attribute("name"))
    quantity_name = json.dumps(line_fields["qty"].get_attribute("name"))
    part_select = line_form.locator(f"select[name={part_name}]")
    quantity_input = line_form.locator(f"input[name={quantity_name}]")
    for part, quantity in lines:
        dismiss_maintenance_notice(page, counts)
        select_option(part_select, re.compile(rf"^{re.escape(part)}\b"))
        quantity_input.fill(quantity)
        line_form.locator('button[value="add"]').click()
        counts.scripted += 2
        expect(page.get_by_role("cell", name=part, exact=True)).to_have_count(1)

    dismiss_maintenance_notice(page, counts)
    line_form.locator('button[value="next"]').click()
    counts.scripted += 1
    page.wait_for_url(f"{base_url}{wizard_path}3")
    dismiss_maintenance_notice(page, counts)
    expect(page.get_by_text(customer, exact=True)).to_be_visible()
    expect(page.get_by_text("Grace Yamamoto", exact=True)).to_be_visible()
    for part, quantity in lines:
        row = page.get_by_role("cell", name=part, exact=True).locator("xpath=parent::tr")
        expect(row.get_by_role("cell", name=quantity, exact=True)).to_be_visible()

    review_form = page.locator(f'form[action="{wizard_path}3"]')
    review_fields = resolve_form_fields(
        review_form,
        {"po_number": {"text"}, "priority": {"select-one"}, "requested_date": {"text"},
         "notes": {"textarea"}},
        counts, recovery="order_review", form_context="order wizard review form",
    )
    review_fields["po_number"].fill(str(order["po_number"]))
    review_fields["priority"].select_option(label="Normal")
    review_fields["requested_date"].fill(str(order["requested_date"]))
    if review_fields["notes"].input_value() != "":
        raise RuntimeError("Expected the order notes to be empty")
    counts.scripted += 3

    # Confirm saves the draft. The confirmation screen ends the task.
    review_form.locator('button[value="confirm"]').click()
    counts.scripted += 1
    page.wait_for_url(re.compile(r"/orders/\d+/created$"))
    expect(page.get_by_text("for Kestrel Aerospace Components was created as a Draft")).to_be_visible()


def main() -> int:
    task_path = Path(os.environ["T2_TASK_FILE"])
    run_dir = Path(os.environ.get("T2_RUN_DIR", "."))
    task = json.loads(task_path.read_text(encoding="utf-8"))
    creds = task.get("credentials") or {}
    username = os.environ.get("T2_USERNAME") or creds.get("username", "")
    password = os.environ.get("T2_PASSWORD") or creds.get("password", "")
    counts = Counts()
    workflows = {
        "T-001": run_t001,
        "T-006": run_t006,
        "T-009": run_t009,
        "T-015": run_t015,
        "T-017": run_t017,
        "T-023": run_t023,
    }
    task_id = task.get("task_id")
    notes = f"not_implemented: supported tasks are {', '.join(workflows)}"
    started = time.monotonic()

    if task_id not in workflows:
        write_report(run_dir, counts, counts.model, notes)
        return 0

    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            browser = launch_browser(playwright, headless=os.environ.get("T2_HEADED") != "1")
            try:
                page = browser.new_page()
                page.set_default_timeout(15_000)
                page.goto(f"{os.environ['T2_APP_URL'].rstrip('/')}/login")
                counts.scripted += 1
                dismiss_maintenance_notice(page, counts)
                used_llm_recovery = fill_and_submit_login(page, username, password, counts)

                workflows[task_id](page, task, counts)

                notes = f"{task_id} submitted"
                if used_llm_recovery:
                    notes += "; LLM-assisted login control selection"
            finally:
                browser.close()
    except Exception as exc:
        notes = f"stopped safely: {type(exc).__name__}: {exc}"
        traceback.print_exc()
    finally:
        if counts.token_usage["input_tokens"] or counts.token_usage["output_tokens"]:
            notes += (
                f"; llm_input_tokens={counts.token_usage['input_tokens']}"
                f"; llm_output_tokens={counts.token_usage['output_tokens']}"
            )
        notes += f"; elapsed_s={time.monotonic() - started:.2f}"
        write_report(run_dir, counts, counts.model, notes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
