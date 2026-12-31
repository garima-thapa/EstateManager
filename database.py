"""SQLite access layer: schema, connection handling, query helpers and first-run bootstrap."""
import secrets
import sqlite3
from math import ceil

from flask import current_app, g
from werkzeug.security import generate_password_hash

SCHEMA = """
CREATE TABLE IF NOT EXISTS agents (
    agent_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name       TEXT NOT NULL,
    phone           TEXT NOT NULL,
    email           TEXT NOT NULL UNIQUE COLLATE NOCASE,
    address         TEXT,
    license_no      TEXT NOT NULL UNIQUE,
    joining_date    TEXT NOT NULL DEFAULT (date('now')),
    status          TEXT NOT NULL DEFAULT 'Active' CHECK (status IN ('Active','Inactive')),
    commission_rate REAL NOT NULL DEFAULT 2.0 CHECK (commission_rate >= 0 AND commission_rate <= 100)
);

CREATE TABLE IF NOT EXISTS owners (
    owner_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name         TEXT NOT NULL,
    phone             TEXT NOT NULL,
    email             TEXT UNIQUE COLLATE NOCASE,
    address           TEXT,
    id_number         TEXT UNIQUE,
    registration_date TEXT NOT NULL DEFAULT (date('now')),
    notes             TEXT
);

CREATE TABLE IF NOT EXISTS customers (
    customer_id             INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name               TEXT NOT NULL,
    phone                   TEXT NOT NULL,
    email                   TEXT UNIQUE COLLATE NOCASE,
    address                 TEXT,
    customer_type           TEXT NOT NULL DEFAULT 'Buyer' CHECK (customer_type IN ('Buyer','Tenant','Both')),
    preferred_location      TEXT,
    preferred_property_type TEXT,
    min_budget              REAL CHECK (min_budget IS NULL OR min_budget >= 0),
    max_budget              REAL CHECK (max_budget IS NULL OR max_budget >= 0),
    requirements            TEXT,
    registration_date       TEXT NOT NULL DEFAULT (date('now')),
    agent_id                INTEGER REFERENCES agents(agent_id) ON DELETE SET NULL,  -- assigned agent (extra)
    CHECK (min_budget IS NULL OR max_budget IS NULL OR min_budget <= max_budget)
);

CREATE TABLE IF NOT EXISTS users (
    user_id             INTEGER PRIMARY KEY AUTOINCREMENT,
    username            TEXT NOT NULL UNIQUE COLLATE NOCASE,
    email               TEXT NOT NULL UNIQUE COLLATE NOCASE,
    full_name           TEXT NOT NULL,                 -- extra: kept so approval can create the profile
    phone               TEXT,                          -- extra
    license_no          TEXT,                          -- extra: agent registrations
    password_hash       TEXT NOT NULL,
    role                TEXT NOT NULL CHECK (role IN ('Admin','Agent','Customer')),
    status              TEXT NOT NULL DEFAULT 'Pending' CHECK (status IN ('Pending','Active','Suspended','Rejected')),
    must_change_password INTEGER NOT NULL DEFAULT 0 CHECK (must_change_password IN (0,1)),
    linked_agent_id     INTEGER REFERENCES agents(agent_id) ON DELETE SET NULL,
    linked_customer_id  INTEGER REFERENCES customers(customer_id) ON DELETE SET NULL,
    created_at          TEXT NOT NULL DEFAULT (datetime('now')),
    approved_by         INTEGER REFERENCES users(user_id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS properties (
    property_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    title         TEXT NOT NULL,
    property_type TEXT NOT NULL CHECK (property_type IN
                  ('House','Apartment','Land','Commercial building','Shop','Office','Other')),
    category      TEXT NOT NULL DEFAULT 'For Sale' CHECK (category IN ('For Sale','For Rent')),
    owner_id      INTEGER NOT NULL REFERENCES owners(owner_id) ON DELETE RESTRICT,
    agent_id      INTEGER NOT NULL REFERENCES agents(agent_id) ON DELETE RESTRICT,
    location      TEXT NOT NULL,
    address       TEXT,
    description   TEXT,
    price         REAL NOT NULL CHECK (price > 0),          -- sale price, or monthly rent for rentals
    area          REAL NOT NULL CHECK (area > 0),           -- square feet
    bedrooms      INTEGER NOT NULL DEFAULT 0 CHECK (bedrooms >= 0),
    bathrooms     INTEGER NOT NULL DEFAULT 0 CHECK (bathrooms >= 0),
    floor         INTEGER NOT NULL DEFAULT 0 CHECK (floor >= 0),
    status        TEXT NOT NULL DEFAULT 'Available' CHECK (status IN ('Available','Reserved','Sold','Rented')),
    listing_date  TEXT NOT NULL DEFAULT (date('now'))
);

CREATE TABLE IF NOT EXISTS property_images (
    image_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    property_id INTEGER NOT NULL REFERENCES properties(property_id) ON DELETE CASCADE,
    file_path   TEXT NOT NULL,
    is_primary  INTEGER NOT NULL DEFAULT 0 CHECK (is_primary IN (0,1))
);

CREATE TABLE IF NOT EXISTS visits (
    visit_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL REFERENCES customers(customer_id) ON DELETE RESTRICT,
    property_id INTEGER NOT NULL REFERENCES properties(property_id) ON DELETE RESTRICT,
    agent_id    INTEGER NOT NULL REFERENCES agents(agent_id) ON DELETE RESTRICT,
    visit_date  TEXT NOT NULL,
    visit_time  TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'Scheduled' CHECK (status IN ('Scheduled','Completed','Cancelled')),
    notes       TEXT
);

CREATE TABLE IF NOT EXISTS bookings (
    booking_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    property_id    INTEGER NOT NULL REFERENCES properties(property_id) ON DELETE RESTRICT,
    customer_id    INTEGER NOT NULL REFERENCES customers(customer_id) ON DELETE RESTRICT,
    agent_id       INTEGER NOT NULL REFERENCES agents(agent_id) ON DELETE RESTRICT,
    booking_date   TEXT NOT NULL,
    booking_amount REAL NOT NULL DEFAULT 0 CHECK (booking_amount >= 0),
    payment_status TEXT NOT NULL DEFAULT 'Unpaid' CHECK (payment_status IN ('Unpaid','Partial','Paid')),
    booking_status TEXT NOT NULL DEFAULT 'Pending' CHECK (booking_status IN ('Pending','Confirmed','Cancelled','Completed')),
    notes          TEXT
);

CREATE TABLE IF NOT EXISTS sales (
    sale_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    property_id      INTEGER NOT NULL REFERENCES properties(property_id) ON DELETE RESTRICT,
    buyer_id         INTEGER NOT NULL REFERENCES customers(customer_id) ON DELETE RESTRICT,
    owner_id         INTEGER NOT NULL REFERENCES owners(owner_id) ON DELETE RESTRICT,
    agent_id         INTEGER NOT NULL REFERENCES agents(agent_id) ON DELETE RESTRICT,
    sale_date        TEXT NOT NULL,
    sale_price       REAL NOT NULL CHECK (sale_price > 0),
    amount_paid      REAL NOT NULL DEFAULT 0 CHECK (amount_paid >= 0),
    remaining_amount REAL NOT NULL CHECK (remaining_amount >= 0),
    payment_status   TEXT NOT NULL DEFAULT 'Unpaid' CHECK (payment_status IN ('Unpaid','Partial','Paid')),
    sale_status      TEXT NOT NULL DEFAULT 'Completed' CHECK (sale_status IN ('Completed','Cancelled')),
    notes            TEXT,
    CHECK (amount_paid <= sale_price)
);

CREATE TABLE IF NOT EXISTS rentals (
    rental_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    property_id       INTEGER NOT NULL REFERENCES properties(property_id) ON DELETE RESTRICT,
    tenant_id         INTEGER NOT NULL REFERENCES customers(customer_id) ON DELETE RESTRICT,
    owner_id          INTEGER NOT NULL REFERENCES owners(owner_id) ON DELETE RESTRICT,
    agent_id          INTEGER NOT NULL REFERENCES agents(agent_id) ON DELETE RESTRICT,
    monthly_rent      REAL NOT NULL CHECK (monthly_rent > 0),
    security_deposit  REAL NOT NULL DEFAULT 0 CHECK (security_deposit >= 0),
    start_date        TEXT NOT NULL,
    end_date          TEXT NOT NULL,
    payment_status    TEXT NOT NULL DEFAULT 'Unpaid' CHECK (payment_status IN ('Unpaid','Partial','Paid')),
    rental_status     TEXT NOT NULL DEFAULT 'Active' CHECK (rental_status IN ('Active','Completed','Cancelled')),
    agreement_details TEXT,
    CHECK (end_date > start_date)
);

CREATE TABLE IF NOT EXISTS payments (
    payment_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    reference_no     TEXT NOT NULL UNIQUE,
    customer_id      INTEGER NOT NULL REFERENCES customers(customer_id) ON DELETE RESTRICT,
    property_id      INTEGER NOT NULL REFERENCES properties(property_id) ON DELETE RESTRICT,
    transaction_type TEXT NOT NULL CHECK (transaction_type IN ('Booking','Sale','Rental')),
    transaction_id   INTEGER NOT NULL,
    payment_date     TEXT NOT NULL,
    amount           REAL NOT NULL CHECK (amount > 0),
    payment_method   TEXT NOT NULL CHECK (payment_method IN ('Cash','Bank transfer','Online payment','Other')),
    status           TEXT NOT NULL DEFAULT 'Completed' CHECK (status IN ('Completed','Pending','Failed')),
    remarks          TEXT
);

CREATE TABLE IF NOT EXISTS commissions (
    commission_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id          INTEGER NOT NULL REFERENCES agents(agent_id) ON DELETE RESTRICT,
    transaction_type  TEXT NOT NULL CHECK (transaction_type IN ('Sale','Rental')),
    transaction_id    INTEGER NOT NULL,
    commission_rate   REAL NOT NULL CHECK (commission_rate >= 0),
    commission_amount REAL NOT NULL CHECK (commission_amount >= 0),
    status            TEXT NOT NULL DEFAULT 'Pending' CHECK (status IN ('Pending','Paid')),
    created_date      TEXT NOT NULL DEFAULT (date('now')),
    paid_date         TEXT,
    UNIQUE (transaction_type, transaction_id)
);

-- Extra table: public/customer inquiries from the storefront
CREATE TABLE IF NOT EXISTS inquiries (
    inquiry_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    property_id INTEGER REFERENCES properties(property_id) ON DELETE SET NULL,
    name        TEXT NOT NULL,
    email       TEXT NOT NULL,
    phone       TEXT,
    message     TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'New' CHECK (status IN ('New','Handled')),
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Extra table: "forgot password" requests handled by an administrator
CREATE TABLE IF NOT EXISTS password_requests (
    request_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    requested_at TEXT NOT NULL DEFAULT (datetime('now')),
    status       TEXT NOT NULL DEFAULT 'Open' CHECK (status IN ('Open','Done'))
);

-- Business-rule safety nets enforced by the database itself
CREATE UNIQUE INDEX IF NOT EXISTS ux_visit_agent_slot    ON visits(agent_id, visit_date, visit_time)    WHERE status = 'Scheduled';
CREATE UNIQUE INDEX IF NOT EXISTS ux_visit_property_slot ON visits(property_id, visit_date, visit_time) WHERE status = 'Scheduled';
CREATE UNIQUE INDEX IF NOT EXISTS ux_booking_confirmed   ON bookings(property_id) WHERE booking_status = 'Confirmed';
CREATE UNIQUE INDEX IF NOT EXISTS ux_sale_active         ON sales(property_id)    WHERE sale_status = 'Completed';
CREATE UNIQUE INDEX IF NOT EXISTS ux_rental_active       ON rentals(property_id)  WHERE rental_status = 'Active';

CREATE INDEX IF NOT EXISTS ix_properties_status ON properties(status);
CREATE INDEX IF NOT EXISTS ix_properties_agent  ON properties(agent_id);
CREATE INDEX IF NOT EXISTS ix_properties_owner  ON properties(owner_id);
CREATE INDEX IF NOT EXISTS ix_images_property   ON property_images(property_id);
CREATE INDEX IF NOT EXISTS ix_visits_customer   ON visits(customer_id);
CREATE INDEX IF NOT EXISTS ix_bookings_customer ON bookings(customer_id);
CREATE INDEX IF NOT EXISTS ix_sales_buyer       ON sales(buyer_id);
CREATE INDEX IF NOT EXISTS ix_rentals_tenant    ON rentals(tenant_id);
CREATE INDEX IF NOT EXISTS ix_payments_txn      ON payments(transaction_type, transaction_id);
CREATE INDEX IF NOT EXISTS ix_payments_customer ON payments(customer_id);
"""


# --------------------------------------------------------------------------- connections
def connect(path):
    conn = sqlite3.connect(path, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_db():
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"])
    return g.db


def close_db(_exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


# --------------------------------------------------------------------------- query helpers
def query_all(sql, params=()):
    return get_db().execute(sql, params).fetchall()


def query_one(sql, params=()):
    return get_db().execute(sql, params).fetchone()


def execute(sql, params=()):
    """Run a write statement and commit. Returns lastrowid."""
    db = get_db()
    cur = db.execute(sql, params)
    db.commit()
    return cur.lastrowid


def paginate(sql, params, page, per_page):
    """Wrap a SELECT with COUNT + LIMIT/OFFSET. `params` must be a dict (named placeholders)."""
    db = get_db()
    total = db.execute(f"SELECT COUNT(*) FROM ({sql})", params).fetchone()[0]
    pages = max(1, ceil(total / per_page))
    page = min(max(1, page), pages)
    rows = db.execute(
        f"{sql} LIMIT :_limit OFFSET :_offset",
        {**params, "_limit": per_page, "_offset": (page - 1) * per_page},
    ).fetchall()
    return {"rows": rows, "page": page, "pages": pages, "total": total, "per_page": per_page}


# --------------------------------------------------------------------------- initialisation
def bootstrap_admin(conn, cfg):
    """Create the first Admin if none exists. The password is hashed before it touches the DB."""
    if conn.execute("SELECT 1 FROM users WHERE role='Admin' LIMIT 1").fetchone():
        return
    password = cfg.get("INITIAL_ADMIN_PASS")
    generated = password is None
    if generated:
        password = secrets.token_urlsafe(12)
    conn.execute(
        """INSERT INTO users (username, email, full_name, password_hash, role, status, must_change_password)
           VALUES (?, ?, 'System Administrator', ?, 'Admin', 'Active', ?)""",
        (cfg["INITIAL_ADMIN_USER"], cfg["INITIAL_ADMIN_EMAIL"], generate_password_hash(password), int(generated)),
    )
    conn.commit()
    if generated:
        print("=" * 64)
        print(f"  Initial admin created -> username: {cfg['INITIAL_ADMIN_USER']}")
        print(f"  Generated password (shown once): {password}")
        print("  You will be asked to change it at first login.")
        print("  Tip: set INITIAL_ADMIN_PASS to choose your own.")
        print("=" * 64)


def database_is_empty(conn):
    return all(
        conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == 0
        for t in ("owners", "agents", "customers", "properties")
    )


def init_db(app):
    """Create tables, bootstrap the admin and (optionally) seed demo data on an empty database."""
    conn = connect(app.config["DATABASE"])
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        bootstrap_admin(conn, app.config)
        if app.config["SEED_DEMO_DATA"] and database_is_empty(conn):
            from seed_data import seed_demo_data

            seed_demo_data(conn, app.config)
        conn.commit()
    finally:
        conn.close()
