-- Meridian Parts Desk — database schema (SQLite)
--
-- This file is a CONTRACT. Task oracles (track2-computer-use/tasks/), the runner's
-- "no collateral change" invariants, and the seed generator all read it. Changing a
-- column name or CHECK list here requires updating those consumers in the same commit.
--
-- Conventions
--   * Dates are ISO strings: 'YYYY-MM-DD' for dates, 'YYYY-MM-DD HH:MM:SS' for timestamps (UTC).
--     The UI displays dates as MM/DD/YYYY; the app converts on the way in and out.
--   * Money is REAL rounded to 2 decimals at write time.
--   * Booleans are INTEGER 0/1.
--   * Integer primary keys are assigned by the seed generator in loop order and are stable
--     forever (order id 6 is always SO-2026-00006).
--   * journal_mode=DELETE (no WAL) so a snapshot is a single file copy.

PRAGMA foreign_keys = ON;

CREATE TABLE users (
  id            INTEGER PRIMARY KEY,
  username      TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,                     -- pbkdf2/sha256; seeded passwords are documented
  full_name     TEXT NOT NULL,
  email         TEXT NOT NULL,
  role          TEXT NOT NULL CHECK (role IN ('admin','sales','sales_mgr','warehouse','service','viewer')),
  active        INTEGER NOT NULL DEFAULT 1,
  last_login_at TEXT,                              -- exempt from grading invariants
  created_at    TEXT NOT NULL
);

CREATE TABLE customers (
  id            INTEGER PRIMARY KEY,
  customer_no   TEXT NOT NULL UNIQUE,              -- 'C-10001'
  name          TEXT NOT NULL,
  type          TEXT NOT NULL CHECK (type IN ('OEM','Distributor','End User','Government')),
  status        TEXT NOT NULL DEFAULT 'Active' CHECK (status IN ('Active','On Hold','Closed')),
  hold_reason   TEXT,
  region        TEXT NOT NULL CHECK (region IN ('Northeast','Southeast','Midwest','West','Canada','LATAM')),
  payment_terms TEXT NOT NULL CHECK (payment_terms IN ('NET15','NET30','NET45','NET60','COD')),
  credit_limit  REAL NOT NULL DEFAULT 0,
  notes         TEXT,
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL
);

CREATE TABLE addresses (
  id          INTEGER PRIMARY KEY,
  customer_id INTEGER NOT NULL REFERENCES customers(id),
  kind        TEXT NOT NULL CHECK (kind IN ('billing','shipping')),
  label       TEXT,                                -- 'Main Plant', 'North Yard'
  line1       TEXT NOT NULL,
  line2       TEXT,
  city        TEXT NOT NULL,
  state       TEXT NOT NULL,                       -- two-letter code for USA/Canada; free text otherwise
  postal_code TEXT NOT NULL,
  country     TEXT NOT NULL DEFAULT 'USA',
  is_default  INTEGER NOT NULL DEFAULT 0,          -- at most one default per (customer_id, kind)
  active      INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE contacts (
  id          INTEGER PRIMARY KEY,
  customer_id INTEGER NOT NULL REFERENCES customers(id),
  first_name  TEXT NOT NULL,
  last_name   TEXT NOT NULL,
  title       TEXT,
  email       TEXT,
  phone       TEXT,
  is_primary  INTEGER NOT NULL DEFAULT 0,          -- at most one primary per customer
  active      INTEGER NOT NULL DEFAULT 1           -- "Delete contact" in the UI is a soft delete
);

CREATE TABLE part_categories (
  id        INTEGER PRIMARY KEY,
  code      TEXT NOT NULL UNIQUE,                  -- 'SENS', 'PRES'
  name      TEXT NOT NULL,
  parent_id INTEGER REFERENCES part_categories(id) -- NULL = top level; exactly two levels exist
);

CREATE TABLE parts (
  id                    INTEGER PRIMARY KEY,
  part_no               TEXT NOT NULL UNIQUE,      -- 'HX-1001-A'
  description           TEXT NOT NULL,
  category_id           INTEGER NOT NULL REFERENCES part_categories(id), -- always a child category
  uom                   TEXT NOT NULL CHECK (uom IN ('EA','BOX','FT','KIT','PK')),
  unit_price            REAL NOT NULL,
  on_hand_qty           INTEGER NOT NULL DEFAULT 0,
  reorder_point         INTEGER NOT NULL DEFAULT 0,
  status                TEXT NOT NULL DEFAULT 'Active' CHECK (status IN ('Active','Obsolete','Superseded')),
  superseded_by_part_id INTEGER REFERENCES parts(id),
  hazmat                INTEGER NOT NULL DEFAULT 0,
  created_at            TEXT NOT NULL,
  updated_at            TEXT NOT NULL
);

CREATE TABLE stock_adjustments (
  id         INTEGER PRIMARY KEY,
  part_id    INTEGER NOT NULL REFERENCES parts(id),
  delta      INTEGER NOT NULL,                     -- signed; resulting on_hand_qty must be >= 0
  reason     TEXT NOT NULL CHECK (reason IN ('Cycle Count','Damage','Receipt','Return','Correction')),
  note       TEXT,
  user_id    INTEGER NOT NULL REFERENCES users(id),
  created_at TEXT NOT NULL
);

CREATE TABLE orders (
  id                 INTEGER PRIMARY KEY,
  order_no           TEXT NOT NULL UNIQUE,         -- 'SO-2026-00417'
  customer_id        INTEGER NOT NULL REFERENCES customers(id),
  contact_id         INTEGER REFERENCES contacts(id),
  ship_to_address_id INTEGER REFERENCES addresses(id),
  status             TEXT NOT NULL DEFAULT 'Draft'
                     CHECK (status IN ('Draft','Submitted','Approved','On Hold','Picking','Shipped','Invoiced','Cancelled')),
  hold_reason        TEXT,
  cancel_reason      TEXT,
  po_number          TEXT,
  priority           TEXT NOT NULL DEFAULT 'Normal' CHECK (priority IN ('Normal','Rush','Critical')),
  order_date         TEXT NOT NULL,
  requested_date     TEXT,
  notes              TEXT,
  subtotal           REAL NOT NULL DEFAULT 0,
  tax                REAL NOT NULL DEFAULT 0,
  total              REAL NOT NULL DEFAULT 0,
  created_by         INTEGER NOT NULL REFERENCES users(id),
  approved_by        INTEGER REFERENCES users(id),
  submitted_at       TEXT,
  approved_at        TEXT,
  shipped_at         TEXT,
  created_at         TEXT NOT NULL,
  updated_at         TEXT NOT NULL
);

CREATE TABLE order_lines (
  id           INTEGER PRIMARY KEY,
  order_id     INTEGER NOT NULL REFERENCES orders(id),
  line_no      INTEGER NOT NULL,                   -- 1-based, renumbered on delete
  part_id      INTEGER NOT NULL REFERENCES parts(id),
  qty          INTEGER NOT NULL CHECK (qty > 0),
  unit_price   REAL NOT NULL,                      -- copied from parts.unit_price at add time
  discount_pct REAL NOT NULL DEFAULT 0 CHECK (discount_pct >= 0 AND discount_pct <= 100),
  line_total   REAL NOT NULL,                      -- round(qty * unit_price * (1 - discount_pct/100), 2)
  qty_shipped  INTEGER NOT NULL DEFAULT 0,
  UNIQUE (order_id, line_no)
);

CREATE TABLE shipments (
  id          INTEGER PRIMARY KEY,
  shipment_no TEXT NOT NULL UNIQUE,                -- 'SH-00231'
  order_id    INTEGER NOT NULL REFERENCES orders(id),
  carrier     TEXT NOT NULL CHECK (carrier IN ('UPS','FedEx','DHL','Freightline','Customer Pickup')),
  tracking_no TEXT,
  status      TEXT NOT NULL DEFAULT 'Planned' CHECK (status IN ('Planned','Shipped','Delivered')),
  ship_date   TEXT,
  notes       TEXT,
  created_by  INTEGER NOT NULL REFERENCES users(id),
  created_at  TEXT NOT NULL
);

CREATE TABLE shipment_lines (
  id            INTEGER PRIMARY KEY,
  shipment_id   INTEGER NOT NULL REFERENCES shipments(id),
  order_line_id INTEGER NOT NULL REFERENCES order_lines(id),
  qty           INTEGER NOT NULL CHECK (qty > 0)
);

CREATE TABLE invoices (
  id          INTEGER PRIMARY KEY,
  invoice_no  TEXT NOT NULL UNIQUE,                -- 'INV-2026-00187'
  order_id    INTEGER NOT NULL REFERENCES orders(id),
  customer_id INTEGER NOT NULL REFERENCES customers(id),
  issue_date  TEXT NOT NULL,
  due_date    TEXT NOT NULL,                       -- issue_date + payment terms days (COD = 0)
  amount      REAL NOT NULL,
  balance     REAL NOT NULL,
  status      TEXT NOT NULL DEFAULT 'Open' CHECK (status IN ('Open','Partially Paid','Paid','Void')),
  void_reason TEXT,
  created_by  INTEGER NOT NULL REFERENCES users(id),
  created_at  TEXT NOT NULL
);

CREATE TABLE payments (
  id          INTEGER PRIMARY KEY,
  invoice_id  INTEGER NOT NULL REFERENCES invoices(id),
  amount      REAL NOT NULL CHECK (amount > 0),
  method      TEXT NOT NULL CHECK (method IN ('Check','ACH','Card','Wire')),
  paid_on     TEXT NOT NULL,
  reference   TEXT,
  recorded_by INTEGER NOT NULL REFERENCES users(id),
  created_at  TEXT NOT NULL
);

CREATE TABLE service_tickets (
  id              INTEGER PRIMARY KEY,
  ticket_no       TEXT NOT NULL UNIQUE,            -- 'ST-00921'
  customer_id     INTEGER NOT NULL REFERENCES customers(id),
  site_address_id INTEGER REFERENCES addresses(id),
  contact_id      INTEGER REFERENCES contacts(id),
  part_id         INTEGER REFERENCES parts(id),    -- the affected part, optional
  priority        TEXT NOT NULL CHECK (priority IN ('P1','P2','P3','P4')),
  status          TEXT NOT NULL DEFAULT 'New'
                  CHECK (status IN ('New','Assigned','In Progress','Waiting Parts','Resolved','Closed')),
  assigned_to     INTEGER REFERENCES users(id),    -- must be a user with role 'service' (or admin)
  summary         TEXT NOT NULL,
  description     TEXT,
  resolution      TEXT,
  opened_at       TEXT NOT NULL,
  resolved_at     TEXT,
  closed_at       TEXT,
  created_by      INTEGER NOT NULL REFERENCES users(id),
  updated_at      TEXT NOT NULL
);

CREATE TABLE ticket_notes (
  id         INTEGER PRIMARY KEY,
  ticket_id  INTEGER NOT NULL REFERENCES service_tickets(id),
  author_id  INTEGER NOT NULL REFERENCES users(id),
  body       TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE ticket_parts (
  id        INTEGER PRIMARY KEY,
  ticket_id INTEGER NOT NULL REFERENCES service_tickets(id),
  part_id   INTEGER NOT NULL REFERENCES parts(id),
  qty       INTEGER NOT NULL CHECK (qty > 0),
  requested_at TEXT NOT NULL
);

-- Every mutation writes one row. Exempt from grading invariants.
CREATE TABLE audit_log (
  id        INTEGER PRIMARY KEY,
  at        TEXT NOT NULL,
  user_id   INTEGER REFERENCES users(id),
  entity    TEXT NOT NULL,                         -- 'customer','contact','address','part','stock','order',
                                                   -- 'order_line','shipment','invoice','payment','ticket',
                                                   -- 'ticket_note','ticket_part','user','settings','session'
  entity_id INTEGER,
  action    TEXT NOT NULL,                         -- 'create','update','delete','submit','approve','hold','release',
                                                   -- 'cancel','start_picking','ship','invoice','payment','void',
                                                   -- 'assign','start','request_parts','parts_received','resolve',
                                                   -- 'close','reopen','adjust_stock','reset_password','login','logout'
  details   TEXT                                   -- JSON: changed fields / reason / amounts
);

-- Key/value settings. session_epoch is bumped on restore to invalidate all sessions.
CREATE TABLE app_settings (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
-- Seeded keys: tax_rate ('0.07'), session_timeout_min ('30'), business_date ('2026-09-01'),
--              rows_per_page ('25'), banner_text (''), session_epoch ('1'),
--              company_name ('Meridian Parts Desk'), schema_version ('1')

CREATE INDEX ix_addresses_customer ON addresses(customer_id);
CREATE INDEX ix_contacts_customer ON contacts(customer_id);
CREATE INDEX ix_parts_category ON parts(category_id);
CREATE INDEX ix_orders_customer ON orders(customer_id);
CREATE INDEX ix_orders_status ON orders(status);
CREATE INDEX ix_order_lines_order ON order_lines(order_id);
CREATE INDEX ix_shipments_order ON shipments(order_id);
CREATE INDEX ix_invoices_order ON invoices(order_id);
CREATE INDEX ix_invoices_status ON invoices(status);
CREATE INDEX ix_payments_invoice ON payments(invoice_id);
CREATE INDEX ix_tickets_customer ON service_tickets(customer_id);
CREATE INDEX ix_tickets_status ON service_tickets(status);
CREATE INDEX ix_ticket_notes_ticket ON ticket_notes(ticket_id);
CREATE INDEX ix_audit_entity ON audit_log(entity, entity_id);
