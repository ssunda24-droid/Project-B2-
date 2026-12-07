"""Seed generator: SPEC section 4 fixtures first, then Faker fill. Deterministic for seed 4242.

Writes ``<out_dir>/base.sqlite`` and ``<out_dir>/seed_manifest.json`` (counts, seed, Faker
version, per-table SHA-256).  All randomness comes from ``random.Random(seed)`` and
``Faker.seed(seed)``; timestamps are derived from the fixed business date, never the clock.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import date, timedelta
from importlib.metadata import version as pkg_version
from pathlib import Path
from random import Random

from faker import Faker

from .. import rules
from ..auth import hash_password
from ..db import SCHEMA_PATH, table_names
from . import vocab as V

SEED = 4242
BUSINESS_DATE = date(2026, 9, 1)
TAX_RATE = 0.07
PBKDF2_ITERATIONS = 100_000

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

PRIMARY_CONTACTS = [
    ("Dana", "Whitcomb", "Purchasing Manager"),
    ("Priya", "Natarajan", "Buyer"),
    ("Miguel", "Serrano", "Plant Manager"),
    ("Hannah", "Okafor", "Controls Engineer"),
    ("Liam", "Gallagher-Reyes", "Procurement Lead"),
    ("Ruth", "Feldman", "Owner"),
    ("Tom", "Bradshaw", "Utility Superintendent"),
    ("Nia", "Castellano", "Operations Manager"),
    ("Omar", "Haddad", "Maintenance Lead"),
    ("Sofia", "Lindqvist", "Plant Engineer"),
    ("Grace", "Yamamoto", "Supply Chain Analyst"),
    ("Ezra", "Whitfield", "Facilities Director"),
]

# id, part_no, description, cat, uom, price, on_hand, reorder, status, hazmat
PARTS = [
    (1, "HX-1001-A", "Pressure Transmitter, 0-100 psi", "PRES", "EA", 425.00, 40, 10, "Active", 0),
    (2, "HX-1002-A", "Pressure Transmitter, 0-500 psi", "PRES", "EA", 465.00, 8, 10, "Active", 0),
    (3, "TC-2001-K", "Thermocouple Type K, 12 in", "TEMP", "EA", 38.50, 250, 50, "Active", 0),
    (4, "RM-3001-D", "Relay Module 24 VDC, 4-channel", "RELAY", "EA", 112.00, 60, 20, "Active", 0),
    (5, "FM-4001-N", "Flow Meter DN50, Flanged", "FLOW", "EA", 1890.00, 5, 4, "Active", 0),
    (
        6,
        "VL-5001-S",
        "Solenoid Valve 1/2 in NPT, 24 VDC",
        "VALVE",
        "EA",
        148.00,
        0,
        12,
        "Active",
        0,
    ),
    (7, "GD-6001-M", "Gas Detector, Methane, Fixed Mount", "GAS", "EA", 980.00, 22, 5, "Active", 0),
    (
        8,
        "CB-7001-B",
        "Control Cable, 18 AWG, 4-conductor",
        "CABLE",
        "FT",
        1.85,
        5000,
        1000,
        "Active",
        0,
    ),
    (9, "PS-8001-R", "Power Supply 24 VDC 10 A, DIN Rail", "PWR", "EA", 215.00, 30, 8, "Active", 0),
    (
        10,
        "HX-1001-Z",
        "Pressure Transmitter, 0-100 psi (legacy)",
        "PRES",
        "EA",
        399.00,
        3,
        0,
        "Superseded",
        0,
    ),
    (11, "TC-2002-J", "Thermocouple Type J, 6 in", "TEMP", "EA", 31.00, 0, 0, "Obsolete", 0),
    (12, "CK-9001-H", "Calibration Kit, Hazmat Solvent", "CALIB", "KIT", 320.00, 6, 2, "Active", 1),
]

# id, customer, status, lines [(part, qty)], extra
ORDERS = [
    (1, 1, "Draft", [(1, 2), (3, 10)], {}),
    (2, 2, "Submitted", [(4, 5), (9, 2), (8, 200)], {}),
    (3, 4, "Approved", [(1, 1), (5, 1)], {"approved_by": 4}),
    (4, 3, "On Hold", [(7, 2)], {"hold_reason": "Credit hold"}),
    (5, 5, "Picking", [(3, 40), (4, 4)], {}),
    (6, 7, "Shipped", [(9, 3), (8, 500)], {}),
    (7, 8, "Invoiced", [(1, 4)], {}),
    (8, 9, "Cancelled", [(6, 2)], {"cancel_reason": "Customer request"}),
    (9, 1, "Approved", [(1, 3), (4, 6), (12, 1)], {"approved_by": 4, "po_number": "PO-77821"}),
    (10, 11, "Draft", [(5, 2)], {"priority": "Rush"}),
    (11, 4, "Invoiced", [(7, 3)], {}),
    (12, 2, "Invoiced", [(4, 10)], {}),
    (13, 8, "Shipped", [(3, 20)], {}),
]

# id, customer, priority, status, assigned_to, summary, part_id, created_by
TICKETS = [
    (1, 1, "P1", "New", None, "Transmitter reading erratic on Line 3", 1, 2),
    (2, 4, "P1", "New", None, "Flow meter alarm will not clear", 5, 2),
    (3, 2, "P2", "Assigned", 6, "Relay module intermittent fault", 4, 6),
    (4, 5, "P3", "In Progress", 6, "Gas detector calibration due", 7, 6),
    (5, 7, "P2", "Waiting Parts", 7, "Solenoid valve stuck open", 6, 7),
    (6, 8, "P4", "Resolved", 7, "Request for wiring diagram", 8, 7),
    (7, 9, "P3", "Closed", 6, "Power supply replacement", 9, 6),
    (8, 12, "P2", "New", None, "Pump station telemetry dropout", None, 2),
]


def ts(d: date, h: int = 9, m: int = 0, s: int = 0) -> str:
    return f"{d.isoformat()} {h:02d}:{m:02d}:{s:02d}"


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    for suffix in ("-llc", "-co", "-inc"):
        if s.endswith(suffix):
            s = s[: -len(suffix)]
    return s


def _allocate(rng: Random, counts: dict[str, int]) -> list[str]:
    """Exact-count allocation of categorical values, shuffled deterministically."""
    out: list[str] = []
    for k, n in counts.items():
        out.extend([k] * n)
    rng.shuffle(out)
    return out


class Generator:
    def __init__(self, conn: sqlite3.Connection, seed: int = SEED) -> None:
        self.conn = conn
        self.rng = Random(seed)
        Faker.seed(seed)
        self.fake = Faker("en_US")
        self.seed = seed
        self.customer_ids: list[int] = []
        self.customer_terms: dict[int, str] = {}
        self.customer_status: dict[int, str] = {}
        self.default_ship: dict[int, int] = {}
        self.primary_contact: dict[int, int] = {}
        self.part_price: dict[int, float] = {}
        self.part_uom: dict[int, str] = {}
        self.part_desc: dict[int, str] = {}
        self.part_status: dict[int, str] = {}
        self.audit_rows: list[tuple] = []

    # ---- helpers -----------------------------------------------------------------------
    def ins(self, table: str, **values) -> int:
        cols = ", ".join(values)
        marks = ", ".join("?" for _ in values)
        cur = self.conn.execute(
            f"INSERT INTO {table} ({cols}) VALUES ({marks})", tuple(values.values())
        )
        return int(cur.lastrowid)

    def phone(self) -> str:
        return f"({self.rng.randint(201, 989)}) 555-{self.rng.randint(1000, 9999):04d}"

    def rdate(self, lo_days: int, hi_days: int) -> date:
        return BUSINESS_DATE - timedelta(days=self.rng.randint(lo_days, hi_days))

    def address_parts(self, region: str) -> dict:
        line1 = self.fake.street_address()
        city = self.fake.city()
        if region == "Canada":
            state = self.rng.choice(V.CANADA_PROVINCES)
            postal = f"{self.rng.choice('KLMNPRSTVX')}{self.rng.randint(1, 9)}{self.rng.choice('ABCEGHJ')} {self.rng.randint(1, 9)}{self.rng.choice('ABCEGHJ')}{self.rng.randint(1, 9)}"
            country = "Canada"
        elif region == "LATAM":
            i = self.rng.randrange(len(V.LATAM_STATES))
            state, country = V.LATAM_STATES[i], V.LATAM_COUNTRIES[i]
            postal = f"{self.rng.randint(10000, 99999)}"
        else:
            state = self.fake.state_abbr()
            postal = f"{self.rng.randint(10000, 99999)}"
            country = "USA"
        return {
            "line1": line1,
            "city": city,
            "state": state,
            "postal_code": postal,
            "country": country,
        }

    def add_address(
        self,
        customer_id: int,
        kind: str,
        label: str | None,
        region: str,
        is_default: int,
        line2: str | None = None,
    ) -> int:
        a = self.address_parts(region)
        return self.ins(
            "addresses",
            customer_id=customer_id,
            kind=kind,
            label=label,
            line1=a["line1"],
            line2=line2,
            city=a["city"],
            state=a["state"],
            postal_code=a["postal_code"],
            country=a["country"],
            is_default=is_default,
            active=1,
        )

    def add_contact(
        self, customer_id: int, first: str, last: str, title: str, domain: str, is_primary: int
    ) -> int:
        email = f"{first}.{last}@{domain}.example".lower().replace(" ", "")
        return self.ins(
            "contacts",
            customer_id=customer_id,
            first_name=first,
            last_name=last,
            title=title,
            email=email,
            phone=self.phone(),
            is_primary=is_primary,
            active=1,
        )

    # ---- users, settings, categories -----------------------------------------------------
    def users(self) -> None:
        created = ts(date(2026, 1, 15), 8)
        for uid, username, pw, full_name, role in USERS:
            salt = bytes(self.rng.getrandbits(8) for _ in range(16))
            self.ins(
                "users",
                id=uid,
                username=username,
                password_hash=hash_password(pw, salt=salt, iterations=PBKDF2_ITERATIONS),
                full_name=full_name,
                email=f"{username}@meridian.example",
                role=role,
                active=1,
                last_login_at=None,
                created_at=created,
            )

    def settings(self) -> None:
        for k, v in [
            ("tax_rate", "0.07"),
            ("session_timeout_min", "30"),
            ("business_date", BUSINESS_DATE.isoformat()),
            ("rows_per_page", "25"),
            ("banner_text", ""),
            ("session_epoch", "1"),
            ("company_name", "Meridian Parts Desk"),
            ("schema_version", "1"),
        ]:
            self.ins("app_settings", key=k, value=v)

    def categories(self) -> None:
        for cid, code, name, parent in CATEGORIES:
            self.ins("part_categories", id=cid, code=code, name=name, parent_id=parent)

    # ---- customers -----------------------------------------------------------------------
    def customers(self) -> None:
        created = ts(date(2026, 1, 20), 10)
        for cid, no, name, ctype, status, hold, region, terms, limit in CUSTOMERS:
            self.ins(
                "customers",
                id=cid,
                customer_no=no,
                name=name,
                type=ctype,
                status=status,
                hold_reason=hold,
                region=region,
                payment_terms=terms,
                credit_limit=float(limit),
                notes=None,
                created_at=created,
                updated_at=created,
            )
            self.customer_ids.append(cid)
            self.customer_terms[cid] = terms
            self.customer_status[cid] = status
            self.add_address(cid, "billing", "Accounts Payable", region, 1)
            ship = self.add_address(cid, "shipping", "Main Plant", region, 1)
            self.default_ship[cid] = ship
            if cid == 1:
                self.add_address(cid, "shipping", "North Yard", region, 0, line2="Gate 2")
            first, last, title = PRIMARY_CONTACTS[cid - 1]
            self.primary_contact[cid] = self.add_contact(cid, first, last, title, slug(name), 1)
            self.audit_rows.append((created, 2, "customer", cid, "create", {"customer_no": no}))
        self.add_contact(1, "Lee", "Ashford", "Owner", slug("Ashford Fabrication LLC"), 0)

        names = {c[2] for c in CUSTOMERS}
        statuses = _allocate(self.rng, {"Active": 38, "On Hold": 6, "Closed": 4})
        types = _allocate(self.rng, {"OEM": 14, "Distributor": 10, "End User": 18, "Government": 6})
        regions = _allocate(
            self.rng,
            {"Northeast": 9, "Southeast": 9, "Midwest": 10, "West": 9, "Canada": 6, "LATAM": 5},
        )
        for i in range(48):
            cid = 13 + i
            while True:
                base = self.fake.last_name()
                if self.rng.random() < 0.3:
                    base = f"{base}-{self.fake.last_name()}"
                name = f"{base} {self.rng.choice(V.COMPANY_SUFFIXES)}"
                if name not in names:
                    names.add(name)
                    break
            status = statuses[i]
            region = regions[i]
            terms = self.rng.choice(rules.TERMS)
            limit = self.rng.choice([5000, 10000, 25000, 50000, 75000, 100000, 150000, 200000])
            cdate = self.rdate(60, 600)
            self.ins(
                "customers",
                id=cid,
                customer_no=f"C-{10000 + cid}",
                name=name,
                type=types[i],
                status=status,
                hold_reason=self.rng.choice(V.HOLD_REASONS) if status == "On Hold" else None,
                region=region,
                payment_terms=terms,
                credit_limit=float(limit if status != "Closed" else 0),
                notes=None,
                created_at=ts(cdate, 10),
                updated_at=ts(cdate, 10),
            )
            self.customer_ids.append(cid)
            self.customer_terms[cid] = terms
            self.customer_status[cid] = status
            self.add_address(cid, "billing", self.rng.choice(V.BILLING_LABELS), region, 1)
            ship = self.add_address(cid, "shipping", "Main Plant", region, 1)
            self.default_ship[cid] = ship
            if self.rng.random() < 0.25:
                self.add_address(cid, "shipping", self.rng.choice(V.SHIPPING_LABELS[1:]), region, 0)
            n_contacts = self.rng.choice([2, 2, 3, 3, 4])
            domain = slug(name)
            for k in range(n_contacts):
                first, last = self.fake.first_name(), self.fake.last_name()
                cont = self.add_contact(
                    cid, first, last, self.rng.choice(V.CONTACT_TITLES), domain, 1 if k == 0 else 0
                )
                if k == 0:
                    self.primary_contact[cid] = cont

    # ---- parts ---------------------------------------------------------------------------
    def parts(self) -> None:
        created = ts(date(2026, 1, 22), 8)
        for pid, no, desc, cat, uom, price, on_hand, reorder, status, hazmat in PARTS:
            self.ins(
                "parts",
                id=pid,
                part_no=no,
                description=desc,
                category_id=CAT_ID[cat],
                uom=uom,
                unit_price=price,
                on_hand_qty=on_hand,
                reorder_point=reorder,
                status=status,
                superseded_by_part_id=None,
                hazmat=hazmat,
                created_at=created,
                updated_at=created,
            )
            self.part_price[pid], self.part_uom[pid], self.part_desc[pid], self.part_status[pid] = (
                price,
                uom,
                desc,
                status,
            )
        self.conn.execute("UPDATE parts SET superseded_by_part_id = 1 WHERE id = 10")

        part_nos = {p[1] for p in PARTS}
        cats = list(V.PART_GRID)
        per_cat = {c: 18 for c in cats}
        for c in cats[:8]:
            per_cat[c] += 1  # 188 = 18*10 + 8
        statuses = _allocate(self.rng, {"Active": 166, "Obsolete": 11, "Superseded": 11})
        specs: list[dict] = []
        for cat in cats:
            prefix, grid, (lo, hi), uom_default = V.PART_GRID[cat]
            combos = [
                (noun, spec, var)
                for noun, spec_list in grid
                for spec in spec_list
                for var in V.VARIANTS
            ]
            self.rng.shuffle(combos)
            for noun, spec, var in combos[: per_cat[cat]]:
                while True:
                    no = f"{prefix}-{self.rng.randint(1000, 9899)}-{self.rng.choice('ABCDEFGHJKLMNPRSTUVWXYZ')}"
                    if no not in part_nos:
                        part_nos.add(no)
                        break
                uom = self.rng.choice(V.UOM_BY_CATEGORY.get(cat, [uom_default]))
                price = (
                    round(self.rng.uniform(lo, hi), 2)
                    if hi > 20
                    else round(self.rng.uniform(lo, hi), 2)
                )
                if price > 100:
                    price = float(int(price))
                reorder = self.rng.choice([0, 2, 4, 5, 8, 10, 12, 20, 25, 50, 100, 500])
                if self.rng.random() < 0.15:
                    on_hand = self.rng.randint(0, max(0, reorder - 1)) if reorder > 0 else 0
                else:
                    on_hand = reorder + self.rng.randint(1, 60) * (10 if uom == "FT" else 1)
                specs.append(
                    {
                        "part_no": no,
                        "description": f"{noun}, {spec}{var}",
                        "cat": cat,
                        "uom": uom,
                        "price": price,
                        "on_hand": on_hand,
                        "reorder": reorder,
                        "hazmat": 1 if (cat == "CALIB" and self.rng.random() < 0.4) else 0,
                    }
                )
        for i, s in enumerate(specs):
            pid = 13 + i
            status = statuses[i]
            cdate = self.rdate(30, 700)
            self.ins(
                "parts",
                id=pid,
                part_no=s["part_no"],
                description=s["description"],
                category_id=CAT_ID[s["cat"]],
                uom=s["uom"],
                unit_price=s["price"],
                on_hand_qty=s["on_hand"] if status == "Active" else self.rng.choice([0, 0, 1, 2]),
                reorder_point=s["reorder"] if status == "Active" else 0,
                status=status,
                superseded_by_part_id=None,
                hazmat=s["hazmat"],
                created_at=ts(cdate, 8),
                updated_at=ts(cdate, 8),
            )
            self.part_price[pid], self.part_uom[pid], self.part_desc[pid], self.part_status[pid] = (
                s["price"],
                s["uom"],
                s["description"],
                status,
            )
        # superseded_by: an Active part in the same category
        rows = self.conn.execute(
            "SELECT id, category_id FROM parts WHERE status = 'Superseded' AND superseded_by_part_id IS NULL"
        ).fetchall()
        for pid, cat_id in rows:
            cands = [
                r[0]
                for r in self.conn.execute(
                    "SELECT id FROM parts WHERE status='Active' AND category_id=? AND id<>? ORDER BY id",
                    (cat_id, pid),
                )
            ]
            self.conn.execute(
                "UPDATE parts SET superseded_by_part_id = ? WHERE id = ?",
                (self.rng.choice(cands) if cands else 1, pid),
            )

    # ---- orders, shipments, invoices, payments --------------------------------------------
    def add_order(
        self,
        oid: int,
        customer_id: int,
        status: str,
        lines: list[tuple[int, int, float]],
        order_date: date,
        created_by: int,
        **extra,
    ) -> int:
        line_rows = []
        for n, (part_id, qty, disc) in enumerate(lines, start=1):
            price = self.part_price[part_id]
            line_rows.append(
                {
                    "line_no": n,
                    "part_id": part_id,
                    "qty": qty,
                    "unit_price": price,
                    "discount_pct": disc,
                    "line_total": rules.line_total(qty, price, disc),
                }
            )
        subtotal, tax, total = rules.order_totals(line_rows, TAX_RATE)
        created = ts(order_date, 9 + (oid % 7), (oid * 7) % 60)
        values = {
            "id": oid,
            "order_no": f"SO-2026-{oid:05d}",
            "customer_id": customer_id,
            "contact_id": self.primary_contact[customer_id],
            "ship_to_address_id": self.default_ship[customer_id],
            "status": status,
            "hold_reason": None,
            "cancel_reason": None,
            "po_number": None,
            "priority": "Normal",
            "order_date": order_date.isoformat(),
            "requested_date": None,
            "notes": None,
            "subtotal": subtotal,
            "tax": tax,
            "total": total,
            "created_by": created_by,
            "approved_by": None,
            "submitted_at": None,
            "approved_at": None,
            "shipped_at": None,
            "created_at": created,
            "updated_at": created,
        }
        values.update(extra)
        self.ins("orders", **values)
        for lr in line_rows:
            self.ins("order_lines", order_id=oid, qty_shipped=0, **lr)
        self.audit_rows.append(
            (created, created_by, "order", oid, "create", {"order_no": values["order_no"]})
        )
        return oid

    def add_shipment(
        self,
        order_id: int,
        line_qtys: dict[int, int],
        status: str,
        ship_date: date | None,
        carrier: str,
        created_by: int = 5,
        created: str | None = None,
    ) -> int:
        sid = self.conn.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM shipments").fetchone()[0]
        tracking = None
        if status != "Planned":
            tracking = (
                f"1Z{self.rng.randint(10**9, 10**10 - 1)}"
                if carrier == "UPS"
                else f"{self.rng.randint(10**11, 10**12 - 1)}"
            )
        created = created or ts(ship_date or BUSINESS_DATE, 14)
        self.ins(
            "shipments",
            id=sid,
            shipment_no=f"SH-{sid:05d}",
            order_id=order_id,
            carrier=carrier,
            tracking_no=tracking,
            status=status,
            ship_date=ship_date.isoformat() if (ship_date and status != "Planned") else None,
            notes=None,
            created_by=created_by,
            created_at=created,
        )
        for line_id, qty in line_qtys.items():
            self.ins("shipment_lines", shipment_id=sid, order_line_id=line_id, qty=qty)
            self.conn.execute(
                "UPDATE order_lines SET qty_shipped = qty_shipped + ? WHERE id = ?", (qty, line_id)
            )
        self.audit_rows.append(
            (created, created_by, "shipment", sid, "create", {"shipment_no": f"SH-{sid:05d}"})
        )
        return sid

    def add_invoice(
        self,
        order_id: int,
        customer_id: int,
        status: str,
        issue: date,
        amount: float,
        payments: list[tuple[float, str, date]] | None = None,
        void_reason: str | None = None,
        created_by: int = 4,
    ) -> int:
        iid = self.conn.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM invoices").fetchone()[0]
        paid = sum(p[0] for p in (payments or []))
        balance = amount if status == "Void" else rules.round2(amount - paid)
        self.ins(
            "invoices",
            id=iid,
            invoice_no=f"INV-2026-{iid:05d}",
            order_id=order_id,
            customer_id=customer_id,
            issue_date=issue.isoformat(),
            due_date=rules.due_date(issue.isoformat(), self.customer_terms[customer_id]),
            amount=amount,
            balance=balance,
            status=status,
            void_reason=void_reason,
            created_by=created_by,
            created_at=ts(issue, 16),
        )
        for amt, method, paid_on in payments or []:
            self.ins(
                "payments",
                invoice_id=iid,
                amount=amt,
                method=method,
                paid_on=paid_on.isoformat(),
                reference=f"{method[:2].upper()}-{self.rng.randint(100000, 999999)}",
                recorded_by=created_by,
                created_at=ts(paid_on, 11),
            )
        self.audit_rows.append(
            (
                ts(issue, 16),
                created_by,
                "invoice",
                iid,
                "create",
                {"invoice_no": f"INV-2026-{iid:05d}"},
            )
        )
        return iid

    def order_lines_of(self, oid: int) -> list[tuple[int, int]]:
        return [
            (r[0], r[1])
            for r in self.conn.execute(
                "SELECT id, qty FROM order_lines WHERE order_id = ? ORDER BY line_no", (oid,)
            )
        ]

    def orders(self) -> None:
        for oid, cust, status, lines, extra in ORDERS:
            od = date(2026, 8, 1) + timedelta(days=2 * (oid - 1))
            ex = dict(extra)
            if status not in ("Draft",):
                ex.setdefault("submitted_at", ts(od, 10))
            if status in ("Approved", "Picking", "Shipped", "Invoiced") or "approved_by" in ex:
                ex.setdefault("approved_by", 4)
                ex.setdefault("approved_at", ts(od, 11))
            if status in ("Shipped", "Invoiced"):
                ex.setdefault("shipped_at", ts(od + timedelta(days=2), 15))
            self.add_order(oid, cust, status, [(p, q, 0.0) for p, q in lines], od, 2, **ex)

        # fixture shipments / invoices (ids follow SPEC section 4)
        l5 = self.order_lines_of(5)
        self.add_shipment(
            5, {l5[0][0]: 40}, "Planned", None, "Freightline", created=ts(date(2026, 8, 12), 14)
        )
        l6 = self.order_lines_of(6)
        self.add_shipment(6, dict(l6), "Shipped", date(2026, 8, 13), "UPS")
        l7 = self.order_lines_of(7)
        self.add_shipment(7, dict(l7), "Delivered", date(2026, 8, 15), "FedEx")
        inv_total7 = self.conn.execute("SELECT total FROM orders WHERE id = 7").fetchone()[0]
        self.add_invoice(7, 8, "Open", date(2026, 8, 16), inv_total7)
        l11 = self.order_lines_of(11)
        self.add_shipment(11, dict(l11), "Delivered", date(2026, 8, 23), "DHL")
        inv_total11 = self.conn.execute("SELECT total FROM orders WHERE id = 11").fetchone()[0]
        self.add_invoice(
            11,
            4,
            "Partially Paid",
            date(2026, 8, 24),
            inv_total11,
            payments=[(1000.00, "ACH", date(2026, 8, 28))],
        )
        l12 = self.order_lines_of(12)
        self.add_shipment(12, dict(l12), "Delivered", date(2026, 8, 25), "UPS")
        inv_total12 = self.conn.execute("SELECT total FROM orders WHERE id = 12").fetchone()[0]
        self.add_invoice(
            12,
            2,
            "Paid",
            date(2026, 8, 26),
            inv_total12,
            payments=[(inv_total12, "Check", date(2026, 8, 30))],
        )
        l13 = self.order_lines_of(13)
        self.add_shipment(13, dict(l13), "Shipped", date(2026, 8, 27), "Freightline")
        inv_total13 = self.conn.execute("SELECT total FROM orders WHERE id = 13").fetchone()[0]
        self.add_invoice(13, 8, "Void", date(2026, 8, 28), inv_total13, void_reason="Duplicate")

        # Faker fill: orders 14..300
        statuses = _allocate(
            self.rng,
            {
                "Draft": 30,
                "Submitted": 28,
                "Approved": 28,
                "On Hold": 13,
                "Picking": 22,
                "Shipped": 27,
                "Invoiced": 125,
                "Cancelled": 14,
            },
        )
        inv_statuses = _allocate(self.rng, {"Open": 52, "Partially Paid": 28, "Paid": 45})
        inv_i = 0
        active_parts = [p for p, s in self.part_status.items() if s == "Active"]
        all_parts = list(self.part_price)
        for i in range(287):
            oid = 14 + i
            status = statuses[i]
            cust = self.rng.choice(self.customer_ids)
            n_lines = self.rng.choice([1, 2, 3, 3, 3, 4, 4, 5])
            pool = active_parts if self.rng.random() < 0.9 else all_parts
            parts = self.rng.sample(pool, k=min(n_lines, len(pool)))
            lines = []
            for p in parts:
                uom = self.part_uom[p]
                if uom == "FT":
                    qty = self.rng.randint(2, 40) * 50
                elif uom in ("KIT", "PK", "BOX"):
                    qty = self.rng.randint(1, 10)
                else:
                    qty = self.rng.randint(1, 20)
                disc = self.rng.choice([0, 0, 0, 0, 5, 10, 15])
                lines.append((p, qty, float(disc)))
            od = self.rdate(3, 180)
            ex: dict = {"priority": self.rng.choice(["Normal"] * 8 + ["Rush", "Rush", "Critical"])}
            if self.rng.random() < 0.5:
                ex["po_number"] = f"PO-{self.rng.randint(10000, 99999)}"
            if self.rng.random() < 0.3:
                ex["requested_date"] = (od + timedelta(days=self.rng.randint(5, 40))).isoformat()
            if self.rng.random() < 0.2:
                ex["notes"] = self.rng.choice(
                    [
                        "Call before delivery.",
                        "Lift gate required.",
                        "Deliver to dock 4.",
                        "Partial shipments OK.",
                    ]
                )
            created_by = self.rng.choice([2, 3])
            if status != "Draft":
                ex["submitted_at"] = ts(od, 10)
            if status in ("Approved", "Picking", "Shipped", "Invoiced"):
                ex["approved_by"] = self.rng.choice([4, 1])
                ex["approved_at"] = ts(od + timedelta(days=1), 9)
            if status == "On Hold":
                ex["hold_reason"] = self.rng.choice(V.ORDER_HOLD_REASONS)
                if self.rng.random() < 0.5:
                    ex["approved_by"], ex["approved_at"] = 4, ts(od + timedelta(days=1), 9)
            if status == "Cancelled":
                ex["cancel_reason"] = self.rng.choice(V.CANCEL_REASONS)
            ship_day = od + timedelta(days=self.rng.randint(2, 9))
            if status in ("Shipped", "Invoiced"):
                ex["shipped_at"] = ts(ship_day, 15)
            self.add_order(oid, cust, status, lines, od, created_by, **ex)
            olines = self.order_lines_of(oid)
            if status == "Picking" and self.rng.random() < 0.6:
                lid, qty = olines[0]
                part_qty = qty if len(olines) > 1 else max(1, qty // 2)
                if len(olines) == 1 and qty == 1:
                    continue
                self.add_shipment(
                    oid,
                    {lid: part_qty},
                    "Planned",
                    None,
                    self.rng.choice(rules.CARRIERS),
                    created=ts(od + timedelta(days=2), 14),
                )
            elif status in ("Shipped", "Invoiced"):
                ship_status = (
                    "Delivered" if (status == "Invoiced" and self.rng.random() < 0.7) else "Shipped"
                )
                carrier = self.rng.choice(rules.CARRIERS)
                if len(olines) > 1 and self.rng.random() < 0.15:
                    half = len(olines) // 2
                    self.add_shipment(
                        oid, dict(olines[:half]), ship_status, ship_day - timedelta(days=1), carrier
                    )
                    self.add_shipment(oid, dict(olines[half:]), ship_status, ship_day, carrier)
                else:
                    self.add_shipment(oid, dict(olines), ship_status, ship_day, carrier)
                total = self.conn.execute(
                    "SELECT total FROM orders WHERE id = ?", (oid,)
                ).fetchone()[0]
                issue = ship_day + timedelta(days=self.rng.randint(1, 3))
                if status == "Shipped":
                    if self.rng.random() < 0.3:
                        self.add_invoice(
                            oid,
                            cust,
                            "Void",
                            issue,
                            total,
                            void_reason=self.rng.choice(V.VOID_REASONS),
                        )
                else:
                    if self.rng.random() < 0.16:
                        self.add_invoice(
                            oid,
                            cust,
                            "Void",
                            issue,
                            total,
                            void_reason=self.rng.choice(V.VOID_REASONS),
                        )
                        issue = issue + timedelta(days=self.rng.randint(1, 4))
                    ist = inv_statuses[inv_i]
                    inv_i += 1
                    pays: list[tuple[float, str, date]] = []
                    if ist == "Partially Paid":
                        frac = self.rng.choice([0.2, 0.25, 0.4, 0.5, 0.6, 0.75])
                        pays = [
                            (
                                rules.round2(total * frac),
                                self.rng.choice(rules.PAY_METHODS),
                                issue + timedelta(days=self.rng.randint(5, 40)),
                            )
                        ]
                    elif ist == "Paid":
                        pays = [
                            (
                                total,
                                self.rng.choice(rules.PAY_METHODS),
                                issue + timedelta(days=self.rng.randint(3, 50)),
                            )
                        ]
                    self.add_invoice(oid, cust, ist, issue, total, payments=pays)

    # ---- tickets -------------------------------------------------------------------------
    def tickets(self) -> None:
        for tid, cust, prio, status, assignee, summary, part_id, created_by in TICKETS:
            opened = date(2026, 8, 2) + timedelta(days=3 * (tid - 1))
            resolved = closed = resolution = None
            if status in ("Resolved", "Closed"):
                resolved = ts(opened + timedelta(days=4), 15)
                resolution = (
                    "Sent drawing pack"
                    if tid == 6
                    else "Replaced PS-8001-R unit and verified output"
                )
            if status == "Closed":
                closed = ts(opened + timedelta(days=6), 9)
            self.ins(
                "service_tickets",
                id=tid,
                ticket_no=f"ST-{tid:05d}",
                customer_id=cust,
                site_address_id=self.default_ship[cust],
                contact_id=self.primary_contact[cust],
                part_id=part_id,
                priority=prio,
                status=status,
                assigned_to=assignee,
                summary=summary,
                description=V.TICKET_DESCRIPTIONS[(tid - 1) % len(V.TICKET_DESCRIPTIONS)],
                resolution=resolution,
                opened_at=ts(opened, 8, 30),
                resolved_at=resolved,
                closed_at=closed,
                created_by=created_by,
                updated_at=closed or resolved or ts(opened, 8, 30),
            )
            self.ins(
                "ticket_notes",
                ticket_id=tid,
                author_id=created_by,
                body=V.NOTE_BODIES[(tid - 1) % len(V.NOTE_BODIES)],
                created_at=ts(opened, 9),
            )
            if tid == 5:
                self.ins(
                    "ticket_parts",
                    ticket_id=5,
                    part_id=6,
                    qty=1,
                    requested_at=ts(opened + timedelta(days=1), 10),
                )
            self.audit_rows.append(
                (
                    ts(opened, 8, 30),
                    created_by,
                    "ticket",
                    tid,
                    "create",
                    {"ticket_no": f"ST-{tid:05d}"},
                )
            )

        statuses = _allocate(
            self.rng,
            {
                "New": 14,
                "Assigned": 11,
                "In Progress": 15,
                "Waiting Parts": 8,
                "Resolved": 11,
                "Closed": 13,
            },
        )
        prios = _allocate(self.rng, {"P1": 8, "P2": 24, "P3": 28, "P4": 12})
        active_parts = [p for p, s in self.part_status.items() if s == "Active"]
        for i in range(72):
            tid = 9 + i
            status, prio = statuses[i], prios[i]
            cust = self.rng.choice(self.customer_ids)
            opened = self.rdate(1, 120)
            part_id = self.rng.choice(active_parts) if self.rng.random() < 0.6 else None
            if part_id:
                summary = self.rng.choice(V.TICKET_SUMMARIES).format(
                    part=self.part_desc[part_id].split(",")[0]
                )
            else:
                summary = self.rng.choice(V.TICKET_SUMMARIES_NOPART)
            assignee = (
                None if status == "New" and self.rng.random() < 0.8 else self.rng.choice([6, 7])
            )
            if status == "New":
                assignee = None
            resolved = closed = resolution = None
            if status in ("Resolved", "Closed"):
                resolved = ts(opened + timedelta(days=self.rng.randint(1, 10)), 15)
                resolution = self.rng.choice(V.RESOLUTIONS)
            if status == "Closed":
                closed = ts(opened + timedelta(days=self.rng.randint(11, 15)), 9)
            created_by = self.rng.choice([2, 3, 6, 7])
            self.ins(
                "service_tickets",
                id=tid,
                ticket_no=f"ST-{tid:05d}",
                customer_id=cust,
                site_address_id=self.default_ship[cust],
                contact_id=self.primary_contact[cust],
                part_id=part_id,
                priority=prio,
                status=status,
                assigned_to=assignee,
                summary=summary,
                description=self.rng.choice(V.TICKET_DESCRIPTIONS),
                resolution=resolution,
                opened_at=ts(opened, self.rng.randint(7, 16), self.rng.randint(0, 59)),
                resolved_at=resolved,
                closed_at=closed,
                created_by=created_by,
                updated_at=closed or resolved or ts(opened, 17),
            )
            for k in range(self.rng.choice([1, 1, 2, 3])):
                author = created_by if k == 0 else (assignee or created_by)
                self.ins(
                    "ticket_notes",
                    ticket_id=tid,
                    author_id=author,
                    body=self.rng.choice(V.NOTE_BODIES),
                    created_at=ts(opened + timedelta(days=k), 9 + k),
                )
            if status == "Waiting Parts" or (status == "In Progress" and self.rng.random() < 0.3):
                for _ in range(self.rng.choice([1, 1, 2])):
                    self.ins(
                        "ticket_parts",
                        ticket_id=tid,
                        part_id=self.rng.choice(active_parts),
                        qty=self.rng.randint(1, 4),
                        requested_at=ts(opened + timedelta(days=1), 10),
                    )
            self.audit_rows.append(
                (ts(opened, 8), created_by, "ticket", tid, "create", {"ticket_no": f"ST-{tid:05d}"})
            )

    def audit(self) -> None:
        for at, uid, entity, eid, action, details in sorted(
            self.audit_rows, key=lambda r: (r[0], r[2], r[3])
        ):
            self.ins(
                "audit_log",
                at=at,
                user_id=uid,
                entity=entity,
                entity_id=eid,
                action=action,
                details=json.dumps(details, sort_keys=True),
            )

    def run(self) -> None:
        self.users()
        self.settings()
        self.categories()
        self.customers()
        self.parts()
        self.orders()
        self.tickets()
        self.audit()
        self.conn.commit()


# ---------------------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------------------
def table_hashes(conn: sqlite3.Connection) -> tuple[dict[str, int], dict[str, str]]:
    counts: dict[str, int] = {}
    hashes: dict[str, str] = {}
    for t in table_names(conn):
        rows = conn.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall()
        counts[t] = len(rows)
        payload = json.dumps(
            [list(r) for r in rows], sort_keys=True, separators=(",", ":"), default=str
        )
        hashes[t] = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return counts, hashes


def generate(out_dir: Path, seed: int = SEED) -> dict:
    """Generate base.sqlite + seed_manifest.json under out_dir; returns the manifest."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = out_dir / "base.sqlite.tmp"
    if tmp.exists():
        tmp.unlink()
    conn = sqlite3.connect(str(tmp))
    try:
        conn.execute("PRAGMA journal_mode = DELETE")
        conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        conn.execute("PRAGMA foreign_keys = ON")
        Generator(conn, seed).run()
        conn.execute("VACUUM")
        counts, hashes = table_hashes(conn)
    finally:
        conn.close()
    final = out_dir / "base.sqlite"
    if final.exists():
        final.unlink()
    tmp.rename(final)
    manifest = {
        "app": "meridian",
        "seed": seed,
        "faker_version": pkg_version("faker"),
        "business_date": BUSINESS_DATE.isoformat(),
        "schema_version": 1,
        "counts": counts,
        "sha256": hashes,
    }
    with open(out_dir / "seed_manifest.json", "w", encoding="utf-8", newline="\n") as fh:
        json.dump(manifest, fh, indent=2, sort_keys=True)
        fh.write("\n")
    return manifest
