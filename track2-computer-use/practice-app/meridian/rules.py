"""Business rules shared by the app and the seed generator (SPEC section 5).

Single source of truth for money rounding, totals, due dates and the state machines so the
seed data and the live app can never disagree.
"""

from __future__ import annotations

from datetime import date, timedelta

ORDER_STATUSES = [
    "Draft",
    "Submitted",
    "Approved",
    "On Hold",
    "Picking",
    "Shipped",
    "Invoiced",
    "Cancelled",
]
SHIPMENT_STATUSES = ["Planned", "Shipped", "Delivered"]
INVOICE_STATUSES = ["Open", "Partially Paid", "Paid", "Void"]
TICKET_STATUSES = ["New", "Assigned", "In Progress", "Waiting Parts", "Resolved", "Closed"]
CUSTOMER_STATUSES = ["Active", "On Hold", "Closed"]
PART_STATUSES = ["Active", "Obsolete", "Superseded"]
PRIORITIES = ["Normal", "Rush", "Critical"]
TICKET_PRIORITIES = ["P1", "P2", "P3", "P4"]
CARRIERS = ["UPS", "FedEx", "DHL", "Freightline", "Customer Pickup"]
PAY_METHODS = ["Check", "ACH", "Card", "Wire"]
ADJUST_REASONS = ["Cycle Count", "Damage", "Receipt", "Return", "Correction"]
UOMS = ["EA", "BOX", "FT", "KIT", "PK"]
CUSTOMER_TYPES = ["OEM", "Distributor", "End User", "Government"]
REGIONS = ["Northeast", "Southeast", "Midwest", "West", "Canada", "LATAM"]
TERMS = ["NET15", "NET30", "NET45", "NET60", "COD"]
TERMS_DAYS = {"NET15": 15, "NET30": 30, "NET45": 45, "NET60": 60, "COD": 0}
ADDRESS_KINDS = ["billing", "shipping"]
ROLES = ["admin", "sales", "sales_mgr", "warehouse", "service", "viewer"]


def round2(x: float) -> float:
    """Money rounding used everywhere (half-up on the second decimal, stable across platforms)."""
    return round(float(x) + 1e-9, 2) if x >= 0 else -round(-float(x) + 1e-9, 2)


def line_total(qty: int, unit_price: float, discount_pct: float) -> float:
    return round2(qty * unit_price * (1 - discount_pct / 100.0))


def order_totals(lines, tax_rate: float) -> tuple[float, float, float]:
    """(subtotal, tax, total) from an iterable of rows/dicts with line_total."""
    subtotal = round2(sum(float(ln["line_total"]) for ln in lines))
    tax = round2(subtotal * tax_rate)
    total = round2(subtotal + tax)
    return subtotal, tax, total


def due_date(issue_iso: str, terms: str) -> str:
    d = date.fromisoformat(issue_iso[:10]) + timedelta(days=TERMS_DAYS.get(terms, 30))
    return d.isoformat()


# Order transitions: action -> (allowed from statuses, resulting status)
ORDER_ACTIONS = {
    "submit": (["Draft"], "Submitted"),
    "approve": (["Submitted"], "Approved"),
    "hold": (["Submitted", "Approved"], "On Hold"),
    "release": (["On Hold"], "Submitted"),
    "start_picking": (["Approved"], "Picking"),
    "cancel": (["Draft", "Submitted", "Approved", "On Hold"], "Cancelled"),
}
SHIPPABLE_STATUSES = ["Approved", "Picking"]
INVOICEABLE_STATUSES = ["Shipped"]

TICKET_ACTIONS = {
    "assign": (["New"], "Assigned"),
    "start": (["Assigned"], "In Progress"),
    "request_parts": (["In Progress"], "Waiting Parts"),
    "parts_received": (["Waiting Parts"], "In Progress"),
    "resolve": (["In Progress"], "Resolved"),
    "close": (["Resolved"], "Closed"),
    "reopen": (["Resolved"], "In Progress"),
}
TICKET_REASSIGNABLE = ["Assigned", "In Progress", "Waiting Parts"]


def can_transition(actions: dict, action: str, status: str) -> bool:
    allowed, _ = actions[action]
    return status in allowed
