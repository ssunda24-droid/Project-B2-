"""Build a synthetic ``base.sqlite`` from ``practice-app/meridian/schema.sql`` and the fixture
rows of SPEC-practice-app.md section 4 (no Faker fill).

Used by the harness tests, ``tasks/verify.py`` and ``t2 tasks lint`` when the practice app's
committed snapshot is not available. Everything is deterministic; ids match the SPEC so the
task oracles can be linted against it exactly as against the real base snapshot.

    python make_base_db.py out/base.sqlite
"""

from __future__ import annotations

import hashlib
import sqlite3
import sys
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCHEMA_SQL = HERE.parent.parent.parent / "practice-app" / "meridian" / "schema.sql"
TAX_RATE = Decimal("0.07")
TS = "2026-08-01 09:00:00"
TERMS_DAYS = {"NET15": 15, "NET30": 30, "NET45": 45, "NET60": 60, "COD": 0}

USERS = [
    (1, "admin", "admin123", "Alex Admin", "admin"),
    (2, "sales1", "sales123", "Sam Seller", "sales"),
    (3, "sales2", "sales123", "Sasha Sellers", "sales"),
    (4, "mgr1", "mgr123", "Morgan Manager", "sales_mgr"),
    (5, "wh1", "wh123", "Whitney Warehouse", "warehouse"),
    (6, "svc1", "svc123", "Sky Service", "service"),
    (7, "svc2", "svc123", "Sol Service", "service"),
    (8, "viewer", "view123", "Val Viewer", "viewer"),
]

# id, customer_no, name, type, status, hold_reason, region, terms, credit_limit
CUSTOMERS = [
    (1, "C-10001", "Ashford Fabrication LLC", "OEM", "Active", None, "Midwest", "NET30", 50000),
    (
        2,
        "C-10002",
        "Brightwater Controls",
        "Distributor",
        "Active",
        None,
        "Northeast",
        "NET45",
        120000,
    ),
    (
        3,
        "C-10003",
        "Coldbrook Refining Services",
        "End User",
        "On Hold",
        "Past due invoices",
        "Southeast",
        "NET30",
        25000,
    ),
    (4, "C-10004", "Delmar Process Systems", "End User", "Active", None, "West", "NET60", 80000),
    (5, "C-10005", "Eastgate Gas & Chemical", "OEM", "Active", None, "Canada", "NET30", 60000),
    (6, "C-10006", "Fairhaven Automation", "Distributor", "Closed", None, "Midwest", "NET15", 0),
    (
        7,
        "C-10007",
        "Granite Ridge Municipal Utility",
        "Government",
        "Active",
        None,
        "West",
        "NET45",
        200000,
    ),
    (8, "C-10008", "Harlow Marine Fabrication", "OEM", "Active", None, "Northeast", "NET30", 45000),
    (9, "C-10009", "Ironwood Packaging Co", "End User", "Active", None, "Southeast", "COD", 5000),
    (10, "C-10010", "Juniper Valley Foods", "End User", "Active", None, "LATAM", "NET30", 30000),
    (
        11,
        "C-10011",
        "Kestrel Aerospace Components",
        "OEM",
        "Active",
        None,
        "Midwest",
        "NET60",
        150000,
    ),
    (
        12,
        "C-10012",
        "Lakeshore Water District",
        "Government",
        "Active",
        None,
        "Midwest",
        "NET45",
        75000,
    ),
]

# id, customer_id, first, last, title
CONTACTS = [
    (1, 1, "Dana", "Whitcomb", "Purchasing Manager"),
    (2, 2, "Priya", "Natarajan", "Buyer"),
    (3, 3, "Miguel", "Serrano", "Plant Manager"),
    (4, 4, "Hannah", "Okafor", "Controls Engineer"),
    (5, 5, "Liam", "Gallagher-Reyes", "Procurement Lead"),
    (6, 6, "Ruth", "Feldman", "Owner"),
    (7, 7, "Tom", "Bradshaw", "Utility Superintendent"),
    (8, 8, "Nia", "Castellano", "Operations Manager"),
    (9, 9, "Omar", "Haddad", "Maintenance Lead"),
    (10, 10, "Sofia", "Lindqvist", "Plant Engineer"),
    (11, 11, "Grace", "Yamamoto", "Supply Chain Analyst"),
    (12, 12, "Ezra", "Whitfield", "Facilities Director"),
]
EXTRA_CONTACTS = [(13, 1, "Lee", "Ashford", "Owner")]

CATEGORIES = [
    (1, "SENS", "Sensors & Transmitters", None),
    (2, "CTRL", "Controls & Power", None),
    (3, "WIRE", "Wiring & Connectivity", None),
    (4, "SVC", "Service Supplies", None),
    (5, "PRES", "Pressure", 1),
    (6, "TEMP", "Temperature", 1),
    (7, "FLOW", "Flow", 1),
    (8, "GAS", "Gas Detection", 1),
    (9, "RELAY", "Relays & I/O", 2),
    (10, "VALVE", "Valves & Actuators", 2),
    (11, "PWR", "Power Supplies", 2),
    (12, "CABLE", "Cable", 3),
    (13, "CONN", "Connectors", 3),
    (14, "CALIB", "Calibration", 4),
]
CAT_ID = {code: cid for cid, code, _, _ in CATEGORIES}

# id, part_no, description, cat, uom, price, on_hand, reorder, status, superseded_by, hazmat
PARTS = [
    (
        1,
        "HX-1001-A",
        "Pressure Transmitter, 0-100 psi",
        "PRES",
        "EA",
        "425.00",
        40,
        10,
        "Active",
        None,
        0,
    ),
    (
        2,
        "HX-1002-A",
        "Pressure Transmitter, 0-500 psi",
        "PRES",
        "EA",
        "465.00",
        8,
        10,
        "Active",
        None,
        0,
    ),
    (
        3,
        "TC-2001-K",
        "Thermocouple Type K, 12 in",
        "TEMP",
        "EA",
        "38.50",
        250,
        50,
        "Active",
        None,
        0,
    ),
    (
        4,
        "RM-3001-D",
        "Relay Module 24 VDC, 4-channel",
        "RELAY",
        "EA",
        "112.00",
        60,
        20,
        "Active",
        None,
        0,
    ),
    (5, "FM-4001-N", "Flow Meter DN50, Flanged", "FLOW", "EA", "1890.00", 5, 4, "Active", None, 0),
    (
        6,
        "VL-5001-S",
        "Solenoid Valve 1/2 in NPT, 24 VDC",
        "VALVE",
        "EA",
        "148.00",
        0,
        12,
        "Active",
        None,
        0,
    ),
    (
        7,
        "GD-6001-M",
        "Gas Detector, Methane, Fixed Mount",
        "GAS",
        "EA",
        "980.00",
        22,
        5,
        "Active",
        None,
        0,
    ),
    (
        8,
        "CB-7001-B",
        "Control Cable, 18 AWG, 4-conductor",
        "CABLE",
        "FT",
        "1.85",
        5000,
        1000,
        "Active",
        None,
        0,
    ),
    (
        9,
        "PS-8001-R",
        "Power Supply 24 VDC 10 A, DIN Rail",
        "PWR",
        "EA",
        "215.00",
        30,
        8,
        "Active",
        None,
        0,
    ),
    (
        10,
        "HX-1001-Z",
        "Pressure Transmitter, 0-100 psi (legacy)",
        "PRES",
        "EA",
        "399.00",
        3,
        0,
        "Superseded",
        1,
        0,
    ),
    (
        11,
        "TC-2002-J",
        "Thermocouple Type J, 6 in",
        "TEMP",
        "EA",
        "31.00",
        0,
        0,
        "Obsolete",
        None,
        0,
    ),
    (
        12,
        "CK-9001-H",
        "Calibration Kit, Hazmat Solvent",
        "CALIB",
        "KIT",
        "320.00",
        6,
        2,
        "Active",
        None,
        1,
    ),
]
PART_PRICE = {p[0]: Decimal(p[5]) for p in PARTS}

# id, order_no, customer, status, lines [(part, qty)], extras
ORDERS = [
    (1, "SO-2026-00001", 1, "Draft", [(1, 2), (3, 10)], {}),
    (
        2,
        "SO-2026-00002",
        2,
        "Submitted",
        [(4, 5), (9, 2), (8, 200)],
        {"submitted_at": "2026-08-12 10:15:00"},
    ),
    (
        3,
        "SO-2026-00003",
        4,
        "Approved",
        [(1, 1), (5, 1)],
        {
            "submitted_at": "2026-08-13 09:00:00",
            "approved_by": 4,
            "approved_at": "2026-08-13 14:30:00",
        },
    ),
    (
        4,
        "SO-2026-00004",
        3,
        "On Hold",
        [(7, 2)],
        {"submitted_at": "2026-08-14 09:00:00", "hold_reason": "Credit hold"},
    ),
    (
        5,
        "SO-2026-00005",
        5,
        "Picking",
        [(3, 40), (4, 4)],
        {
            "submitted_at": "2026-08-15 09:00:00",
            "approved_by": 4,
            "approved_at": "2026-08-15 11:00:00",
        },
    ),
    (
        6,
        "SO-2026-00006",
        7,
        "Shipped",
        [(9, 3), (8, 500)],
        {
            "submitted_at": "2026-08-16 09:00:00",
            "approved_by": 4,
            "approved_at": "2026-08-16 11:00:00",
            "shipped_at": "2026-08-19 16:00:00",
        },
    ),
    (
        7,
        "SO-2026-00007",
        8,
        "Invoiced",
        [(1, 4)],
        {
            "submitted_at": "2026-08-17 09:00:00",
            "approved_by": 4,
            "approved_at": "2026-08-17 11:00:00",
            "shipped_at": "2026-08-20 16:00:00",
        },
    ),
    (8, "SO-2026-00008", 9, "Cancelled", [(6, 2)], {"cancel_reason": "Customer request"}),
    (
        9,
        "SO-2026-00009",
        1,
        "Approved",
        [(1, 3), (4, 6), (12, 1)],
        {
            "submitted_at": "2026-08-21 09:00:00",
            "approved_by": 4,
            "approved_at": "2026-08-21 11:00:00",
            "po_number": "PO-77821",
        },
    ),
    (10, "SO-2026-00010", 11, "Draft", [(5, 2)], {"priority": "Rush"}),
    (
        11,
        "SO-2026-00011",
        4,
        "Invoiced",
        [(7, 3)],
        {
            "submitted_at": "2026-08-22 09:00:00",
            "approved_by": 4,
            "approved_at": "2026-08-22 11:00:00",
            "shipped_at": "2026-08-24 16:00:00",
        },
    ),
    (
        12,
        "SO-2026-00012",
        2,
        "Invoiced",
        [(4, 10)],
        {
            "submitted_at": "2026-08-23 09:00:00",
            "approved_by": 4,
            "approved_at": "2026-08-23 11:00:00",
            "shipped_at": "2026-08-25 16:00:00",
        },
    ),
    (
        13,
        "SO-2026-00013",
        8,
        "Shipped",
        [(3, 20)],
        {
            "submitted_at": "2026-08-24 09:00:00",
            "approved_by": 4,
            "approved_at": "2026-08-24 11:00:00",
            "shipped_at": "2026-08-27 16:00:00",
        },
    ),
]
# orders whose lines are fully shipped (qty_shipped = qty)
FULLY_SHIPPED = {6, 7, 11, 12, 13}
# id, shipment_no, order, carrier, tracking, status, ship_date, lines [(order_id, line_no, qty)]
SHIPMENTS = [
    (1, "SH-00001", 5, "UPS", None, "Planned", None, [(5, 1, 40)]),
    (
        2,
        "SH-00002",
        6,
        "Freightline",
        "FL-448210",
        "Shipped",
        "2026-08-19",
        [(6, 1, 3), (6, 2, 500)],
    ),
    (3, "SH-00003", 7, "FedEx", "7712 3345 9001", "Delivered", "2026-08-20", [(7, 1, 4)]),
    (4, "SH-00004", 11, "UPS", "1Z7F3A120395512210", "Delivered", "2026-08-24", [(11, 1, 3)]),
    (5, "SH-00005", 12, "UPS", "1Z7F3A120395512227", "Delivered", "2026-08-25", [(12, 1, 10)]),
    (6, "SH-00006", 13, "DHL", "JD014600003315522", "Shipped", "2026-08-27", [(13, 1, 20)]),
]
# id, invoice_no, order, issue_date, status, void_reason, payments [(amount, method, paid_on, reference)]
INVOICES = [
    (1, "INV-2026-00001", 7, "2026-08-21", "Open", None, []),
    (
        2,
        "INV-2026-00002",
        11,
        "2026-08-25",
        "Partially Paid",
        None,
        [("1000.00", "ACH", "2026-08-28", "ACH-20260828-01")],
    ),
    (
        3,
        "INV-2026-00003",
        12,
        "2026-08-26",
        "Paid",
        None,
        [("FULL", "Check", "2026-08-29", "CHK 10442")],
    ),
    (4, "INV-2026-00004", 13, "2026-08-28", "Void", "Duplicate", []),
]
# id, ticket_no, customer, priority, status, assigned_to, summary, extras
TICKETS = [
    (1, "ST-00001", 1, "P1", "New", None, "Transmitter reading erratic on Line 3", {}),
    (2, "ST-00002", 4, "P1", "New", None, "Flow meter alarm will not clear", {}),
    (3, "ST-00003", 2, "P2", "Assigned", 6, "Relay module intermittent fault", {}),
    (4, "ST-00004", 5, "P3", "In Progress", 6, "Gas detector calibration due", {}),
    (5, "ST-00005", 7, "P2", "Waiting Parts", 7, "Solenoid valve stuck open", {"parts": [(6, 1)]}),
    (
        6,
        "ST-00006",
        8,
        "P4",
        "Resolved",
        7,
        "Request for wiring diagram",
        {"resolution": "Sent drawing pack", "resolved_at": "2026-08-26 15:00:00"},
    ),
    (
        7,
        "ST-00007",
        9,
        "P3",
        "Closed",
        6,
        "Power supply replacement",
        {
            "resolution": "Replaced PS-8001-R",
            "resolved_at": "2026-08-20 15:00:00",
            "closed_at": "2026-08-21 09:00:00",
        },
    ),
    (8, "ST-00008", 12, "P2", "New", None, "Pump station telemetry dropout", {}),
]
SETTINGS = [
    ("tax_rate", "0.07"),
    ("session_timeout_min", "30"),
    ("business_date", "2026-09-01"),
    ("rows_per_page", "25"),
    ("banner_text", ""),
    ("session_epoch", "1"),
    ("company_name", "Meridian Parts Desk"),
    ("schema_version", "1"),
]

STREETS = [
    "Industrial Pkwy",
    "Harbor Rd",
    "Refinery Way",
    "Process Dr",
    "Gasworks Ave",
    "Foundry St",
    "Ridge Line Rd",
    "Marine Blvd",
    "Packaging Ct",
    "Orchard Ln",
    "Aero Loop",
    "Lakeshore Dr",
]
CITIES = [
    ("Dayton", "OH", "45402"),
    ("Providence", "RI", "02903"),
    ("Savannah", "GA", "31401"),
    ("Bakersfield", "CA", "93301"),
    ("Sarnia", "ON", "N7T 7H3"),
    ("Peoria", "IL", "61602"),
    ("Reno", "NV", "89501"),
    ("Portland", "ME", "04101"),
    ("Charlotte", "NC", "28202"),
    ("Monterrey", "NL", "64000"),
    ("Wichita", "KS", "67202"),
    ("Duluth", "MN", "55802"),
]


def money(x: Decimal) -> float:
    return float(x.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def line_total(qty: int, price: Decimal, discount: Decimal = Decimal(0)) -> Decimal:
    return (Decimal(qty) * price * (Decimal(1) - discount / Decimal(100))).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )


def order_totals(lines: list[tuple[int, int]]) -> tuple[Decimal, Decimal, Decimal]:
    subtotal = sum((line_total(q, PART_PRICE[p]) for p, q in lines), Decimal(0))
    tax = (subtotal * TAX_RATE).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return subtotal, tax, subtotal + tax


def password_hash(pw: str) -> str:
    salt = "meridian-synthetic"
    digest = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 100_000).hex()
    return f"pbkdf2:sha256:100000${salt}${digest}"


def slug(name: str) -> str:
    return (
        "".join(ch if ch.isalnum() else "-" for ch in name.lower().replace("&", "and"))
        .strip("-")
        .replace("--", "-")
    )


def build(dest: str | Path) -> Path:
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        dest.unlink()
    conn = sqlite3.connect(str(dest))
    conn.executescript(SCHEMA_SQL.read_text(encoding="utf-8"))
    conn.execute("PRAGMA journal_mode = DELETE")
    cur = conn.cursor()
    for uid, username, pw, full, role in USERS:
        cur.execute(
            "INSERT INTO users (id, username, password_hash, full_name, email, role, active, last_login_at, created_at) VALUES (?,?,?,?,?,?,1,NULL,?)",
            (uid, username, password_hash(pw), full, f"{username}@meridian.example", role, TS),
        )
    for cid, cno, name, ctype, status, hold, region, terms, limit in CUSTOMERS:
        cur.execute(
            "INSERT INTO customers (id, customer_no, name, type, status, hold_reason, region, payment_terms, credit_limit, notes, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,NULL,?,?)",
            (cid, cno, name, ctype, status, hold, region, terms, float(limit), TS, TS),
        )
        city, state, postal = CITIES[cid - 1]
        country = "Canada" if region == "Canada" else ("Mexico" if region == "LATAM" else "USA")
        cur.execute(
            "INSERT INTO addresses (id, customer_id, kind, label, line1, line2, city, state, postal_code, country, is_default, active) VALUES (?,?,?,?,?,?,?,?,?,?,1,1)",
            (
                2 * cid - 1,
                cid,
                "billing",
                "Accounts Payable" if cid != 1 else "Head Office",
                f"{100 + cid} {STREETS[cid - 1]}",
                "Suite 100",
                city,
                state,
                postal,
                country,
            ),
        )
        cur.execute(
            "INSERT INTO addresses (id, customer_id, kind, label, line1, line2, city, state, postal_code, country, is_default, active) VALUES (?,?,?,?,?,?,?,?,?,?,1,1)",
            (
                2 * cid,
                cid,
                "shipping",
                "Main Plant" if cid == 1 else "Receiving Dock",
                f"{200 + cid} {STREETS[cid - 1]}",
                None,
                city,
                state,
                postal,
                country,
            ),
        )
    cur.execute(
        "INSERT INTO addresses (id, customer_id, kind, label, line1, line2, city, state, postal_code, country, is_default, active) VALUES (25, 1, 'shipping', 'North Yard', '900 North Yard Rd', NULL, 'Dayton', 'OH', '45404', 'USA', 0, 1)"
    )
    cust_name = {c[0]: c[2] for c in CUSTOMERS}
    for cid_, cust, first, last, title in CONTACTS + EXTRA_CONTACTS:
        primary = 1 if cid_ <= 12 else 0
        email = f"{first.lower()}.{last.lower().replace('-', '')}@{slug(cust_name[cust]).split('-')[0]}.example"
        cur.execute(
            "INSERT INTO contacts (id, customer_id, first_name, last_name, title, email, phone, is_primary, active) VALUES (?,?,?,?,?,?,?,?,1)",
            (cid_, cust, first, last, title, email, f"555-01{cid_:02d}", primary),
        )
    for cid_, code, name, parent in CATEGORIES:
        cur.execute(
            "INSERT INTO part_categories (id, code, name, parent_id) VALUES (?,?,?,?)",
            (cid_, code, name, parent),
        )
    for pid, pno, desc, cat, uom, price, on_hand, reorder, status, sup, hazmat in PARTS:
        cur.execute(
            "INSERT INTO parts (id, part_no, description, category_id, uom, unit_price, on_hand_qty, reorder_point, status, superseded_by_part_id, hazmat, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                pid,
                pno,
                desc,
                CAT_ID[cat],
                uom,
                float(Decimal(price)),
                on_hand,
                reorder,
                status,
                sup,
                hazmat,
                TS,
                TS,
            ),
        )
    line_id = 0
    line_ids: dict[tuple[int, int], int] = {}
    for oid, ono, cust, status, lines, extra in ORDERS:
        subtotal, tax, total = order_totals(lines)
        order_date = date(2026, 8, 1) + timedelta(days=(oid * 2) % 28)
        cur.execute(
            "INSERT INTO orders (id, order_no, customer_id, contact_id, ship_to_address_id, status, hold_reason, cancel_reason, po_number, priority, order_date, requested_date, notes, subtotal, tax, total, created_by, approved_by, submitted_at, approved_at, shipped_at, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                oid,
                ono,
                cust,
                cust,
                2 * cust,
                status,
                extra.get("hold_reason"),
                extra.get("cancel_reason"),
                extra.get("po_number"),
                extra.get("priority", "Normal"),
                order_date.isoformat(),
                None,
                None,
                money(subtotal),
                money(tax),
                money(total),
                2,
                extra.get("approved_by"),
                extra.get("submitted_at"),
                extra.get("approved_at"),
                extra.get("shipped_at"),
                f"{order_date.isoformat()} 09:00:00",
                f"{order_date.isoformat()} 09:00:00",
            ),
        )
        for line_no, (pid, qty) in enumerate(lines, start=1):
            line_id += 1
            line_ids[(oid, line_no)] = line_id
            shipped = qty if oid in FULLY_SHIPPED else 0
            if oid == 5 and line_no == 1:
                shipped = 40  # SH-00001 Planned covers 3x40
            cur.execute(
                "INSERT INTO order_lines (id, order_id, line_no, part_id, qty, unit_price, discount_pct, line_total, qty_shipped) VALUES (?,?,?,?,?,?,0,?,?)",
                (
                    line_id,
                    oid,
                    line_no,
                    pid,
                    qty,
                    float(PART_PRICE[pid]),
                    money(line_total(qty, PART_PRICE[pid])),
                    shipped,
                ),
            )
    sl_id = 0
    for sid, sno, oid, carrier, tracking, status, ship_date, slines in SHIPMENTS:
        cur.execute(
            "INSERT INTO shipments (id, shipment_no, order_id, carrier, tracking_no, status, ship_date, notes, created_by, created_at) VALUES (?,?,?,?,?,?,?,NULL,5,?)",
            (
                sid,
                sno,
                oid,
                carrier,
                tracking,
                status,
                ship_date,
                f"{ship_date or '2026-08-18'} 08:00:00",
            ),
        )
        for o, ln, qty in slines:
            sl_id += 1
            cur.execute(
                "INSERT INTO shipment_lines (id, shipment_id, order_line_id, qty) VALUES (?,?,?,?)",
                (sl_id, sid, line_ids[(o, ln)], qty),
            )
    cust_terms = {c[0]: c[7] for c in CUSTOMERS}
    order_cust = {o[0]: o[2] for o in ORDERS}
    order_total = {o[0]: order_totals(o[4])[2] for o in ORDERS}
    pay_id = 0
    for iid, ino, oid, issue, status, void_reason, payments in INVOICES:
        cust = order_cust[oid]
        amount = order_total[oid]
        due = date.fromisoformat(issue) + timedelta(days=TERMS_DAYS[cust_terms[cust]])
        balance = amount
        rows = []
        for amt, method, paid_on, ref in payments:
            a = amount if amt == "FULL" else Decimal(amt)
            balance -= a
            rows.append((a, method, paid_on, ref))
        cur.execute(
            "INSERT INTO invoices (id, invoice_no, order_id, customer_id, issue_date, due_date, amount, balance, status, void_reason, created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,4,?)",
            (
                iid,
                ino,
                oid,
                cust,
                issue,
                due.isoformat(),
                money(amount),
                money(balance),
                status,
                void_reason,
                f"{issue} 10:00:00",
            ),
        )
        for a, method, paid_on, ref in rows:
            pay_id += 1
            cur.execute(
                "INSERT INTO payments (id, invoice_id, amount, method, paid_on, reference, recorded_by, created_at) VALUES (?,?,?,?,?,?,4,?)",
                (pay_id, iid, money(a), method, paid_on, ref, f"{paid_on} 11:00:00"),
            )
    tp_id = 0
    for tid, tno, cust, prio, status, assignee, summary, extra in TICKETS:
        opened = f"2026-08-{10 + tid:02d} 08:30:00"
        cur.execute(
            "INSERT INTO service_tickets (id, ticket_no, customer_id, site_address_id, contact_id, part_id, priority, status, assigned_to, summary, description, resolution, opened_at, resolved_at, closed_at, created_by, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                tid,
                tno,
                cust,
                2 * cust,
                cust,
                None,
                prio,
                status,
                assignee,
                summary,
                f"{summary}. Reported by site contact.",
                extra.get("resolution"),
                opened,
                extra.get("resolved_at"),
                extra.get("closed_at"),
                2,
                opened,
            ),
        )
        cur.execute(
            "INSERT INTO ticket_notes (id, ticket_id, author_id, body, created_at) VALUES (?,?,?,?,?)",
            (tid, tid, 2, f"Ticket opened: {summary}.", opened),
        )
        for pid, qty in extra.get("parts", []):
            tp_id += 1
            cur.execute(
                "INSERT INTO ticket_parts (id, ticket_id, part_id, qty, requested_at) VALUES (?,?,?,?,?)",
                (tp_id, tid, pid, qty, opened),
            )
    for k, v in SETTINGS:
        cur.execute("INSERT INTO app_settings (key, value) VALUES (?,?)", (k, v))
    cur.execute(
        "INSERT INTO audit_log (id, at, user_id, entity, entity_id, action, details) VALUES (1, ?, 1, 'settings', NULL, 'update', '{\"seed\": \"synthetic\"}')",
        (TS,),
    )
    conn.commit()
    conn.execute("VACUUM")
    conn.close()
    return dest


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    out = Path(args[0]) if args else HERE / "_build" / "base.sqlite"
    build(out)
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
