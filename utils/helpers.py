"""Small shared helpers: scoping for agents, option lists, uploads, form-field specs."""
import os
import uuid
from datetime import date

from flask import abort, flash, g, request
from werkzeug.utils import secure_filename

from database import get_db


# ----------------------------------------------------------------------- roles & scoping
def is_admin():
    return g.user is not None and g.user["role"] == "Admin"


def is_agent():
    return g.user is not None and g.user["role"] == "Agent"


def current_agent_id():
    return g.user["linked_agent_id"] if is_agent() else None


_CUSTOMER_LINKS = (
    "SELECT customer_id FROM visits WHERE agent_id=:aid UNION "
    "SELECT customer_id FROM bookings WHERE agent_id=:aid UNION "
    "SELECT buyer_id FROM sales WHERE agent_id=:aid UNION "
    "SELECT tenant_id FROM rentals WHERE agent_id=:aid"
)
# {a} is replaced with the table alias prefix (e.g. "p.") so scopes work inside joins.
SCOPES = {
    "properties": "{a}agent_id = :aid",
    "visits": "{a}agent_id = :aid",
    "bookings": "{a}agent_id = :aid",
    "sales": "{a}agent_id = :aid",
    "rentals": "{a}agent_id = :aid",
    "commissions": "{a}agent_id = :aid",
    "agents": "{a}agent_id = :aid",
    "customers": "({a}agent_id = :aid OR {a}customer_id IN (" + _CUSTOMER_LINKS + "))",
    "payments": (
        "(({a}transaction_type='Booking' AND {a}transaction_id IN (SELECT booking_id FROM bookings WHERE agent_id=:aid)) OR "
        "({a}transaction_type='Sale' AND {a}transaction_id IN (SELECT sale_id FROM sales WHERE agent_id=:aid)) OR "
        "({a}transaction_type='Rental' AND {a}transaction_id IN (SELECT rental_id FROM rentals WHERE agent_id=:aid)))"
    ),
    "inquiries": "{a}property_id IN (SELECT property_id FROM properties WHERE agent_id=:aid)",
}


def scope(kind, alias=""):
    """Return (sql_fragment, params). Admins are unrestricted; agents only see their own data."""
    if is_agent():
        prefix = f"{alias}." if alias else ""
        return SCOPES[kind].format(a=prefix), {"aid": current_agent_id()}
    return "1=1", {}


def can_access(kind, table, pk, value):
    """True if the current user may see row `value` of `table` (agents are scoped)."""
    clause, params = scope(kind, "t")
    row = get_db().execute(
        f"SELECT 1 FROM {table} t WHERE t.{pk} = :_id AND {clause}", {**params, "_id": value}
    ).fetchone()
    return row is not None


def require_access(kind, table, pk, value):
    """404 if the row doesn't exist, 403 if it exists but is outside the agent's scope."""
    if not get_db().execute(f"SELECT 1 FROM {table} WHERE {pk}=?", (value,)).fetchone():
        abort(404)
    if not can_access(kind, table, pk, value):
        abort(403)


# ----------------------------------------------------------------------- forms & lists
def F(name, label, type="text", **kw):
    """Field spec used by the generic form/filter templates."""
    return {"name": name, "label": label, "type": type, **kw}


def col(header, key, type="text", **kw):
    """Column spec used by the generic list template."""
    return {"h": header, "k": key, "t": type, **kw}


def options(sql, params=()):
    return [(r[0], r[1]) for r in get_db().execute(sql, params).fetchall()]


def flash_errors(errors):
    for e in errors:
        flash(e, "danger")


def page_number():
    try:
        return max(1, int(request.args.get("page", 1)))
    except ValueError:
        return 1


def today():
    return date.today().isoformat()


# ----------------------------------------------------------------------- uploads
def allowed_image(filename, allowed):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in allowed


def save_image(file_storage, folder, allowed):
    """Save an uploaded image under a random name; return the stored filename or None."""
    if not file_storage or not file_storage.filename:
        return None
    name = secure_filename(file_storage.filename)
    if not name or not allowed_image(name, allowed):
        raise ValueError(f"'{file_storage.filename}' is not an allowed image type.")
    ext = name.rsplit(".", 1)[1].lower()
    stored = f"{uuid.uuid4().hex}.{ext}"
    os.makedirs(folder, exist_ok=True)
    file_storage.save(os.path.join(folder, stored))
    return stored


def remove_image_file(folder, filename):
    # Demo placeholders ("demo_*") are kept on disk; only delete real uploads.
    path = os.path.join(folder, os.path.basename(filename))
    if os.path.isfile(path):
        try:
            os.remove(path)
        except OSError:
            pass


# ----------------------------------------------------------------------- persistence helpers
def save_row(db, table, columns, values, pk=None, item_id=None):
    """INSERT (item_id None) or UPDATE a row from a dict of cleaned values. Does not commit."""
    data = [values.get(c) for c in columns]
    if item_id:
        db.execute(f"UPDATE {table} SET {', '.join(c + '=?' for c in columns)} WHERE {pk}=?", data + [item_id])
        return item_id
    return db.execute(f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})", data).lastrowid


def integrity_message(exc):
    """Turn an sqlite3.IntegrityError into a human-readable message."""
    text = str(exc)
    if "UNIQUE" in text:
        field = text.rsplit(":", 1)[-1].strip().split(".")[-1].replace("_", " ")
        return f"Another record already uses this {field}."
    if "FOREIGN KEY" in text:
        return "This record is still referenced by other records."
    if "CHECK" in text:
        return "One of the values is outside the allowed range."
    return "The database rejected this change (constraint violation)."


def payments_for(ttype, tid):
    """All payments recorded against one booking / sale / rental."""
    return get_db().execute(
        "SELECT * FROM payments WHERE transaction_type=? AND transaction_id=? ORDER BY payment_date DESC, payment_id DESC",
        (ttype, tid)).fetchall()
