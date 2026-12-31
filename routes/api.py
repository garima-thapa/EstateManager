"""JSON REST API (session authenticated; agents only see their own data)."""
import sqlite3

from flask import Blueprint, abort, g, jsonify, request

from database import get_db
from routes.properties import validate_property
from routes.public import IMG_SQL
from utils.decorators import api_role_required
from utils.helpers import current_agent_id, is_admin, is_agent, require_access, scope

bp = Blueprint("api", __name__, url_prefix="/api")
STAFF = ("Admin", "Agent")
PUBLIC_COLUMNS = ("property_id, title, property_type, category, location, description, price, area, bedrooms, "
                  "bathrooms, floor, status, listing_date")
PROPERTY_COLS = ("title", "property_type", "category", "owner_id", "agent_id", "location", "address", "description",
                 "price", "area", "bedrooms", "bathrooms", "floor", "status")

# entity -> (table, primary key, scope kind or None, ORDER BY)
ENTITIES = {
    "customers": ("customers", "customer_id", "customers", "customer_id DESC"),
    "owners": ("owners", "owner_id", None, "owner_id DESC"),
    "agents": ("agents", "agent_id", "agents", "agent_id"),
    "sales": ("sales", "sale_id", "sales", "sale_id DESC"),
    "rentals": ("rentals", "rental_id", "rentals", "rental_id DESC"),
    "payments": ("payments", "payment_id", "payments", "payment_id DESC"),
    "bookings": ("bookings", "booking_id", "bookings", "booking_id DESC"),
}


def _paging():
    try:
        page = max(1, int(request.args.get("page", 1)))
        per_page = min(100, max(1, int(request.args.get("per_page", 25))))
    except ValueError:
        abort(400, description="page and per_page must be integers.")
    return page, per_page


def _envelope(sql, params, page, per_page):
    db = get_db()
    total = db.execute(f"SELECT COUNT(*) FROM ({sql})", params).fetchone()[0]
    rows = db.execute(f"{sql} LIMIT :_l OFFSET :_o", {**params, "_l": per_page, "_o": (page - 1) * per_page}).fetchall()
    return jsonify(data=[dict(r) for r in rows], page=page, per_page=per_page, total=total)


# ------------------------------------------------------------------------------ properties
@bp.get("/properties")
def list_properties():
    """Guests receive Available listings (public fields only); staff receive their scoped, full records."""
    page, per_page = _paging()
    a = request.args
    where, params = [], {}
    if g.user and g.user["role"] in STAFF:
        clause, params = scope("properties", "p")
        where.append(clause)
        columns = "p.*"
    else:
        where.append("p.status='Available'")
        columns = ", ".join("p." + c.strip() for c in PUBLIC_COLUMNS.split(","))
    for key, column in (("status", "status"), ("type", "property_type"), ("category", "category")):
        if a.get(key):
            if column == "status" and not (g.user and g.user["role"] in STAFF):
                continue
            where.append(f"p.{column}=:{key}"); params[key] = a[key]
    if a.get("location"):
        where.append("p.location LIKE :loc"); params["loc"] = f"%{a['location']}%"
    for key, op in (("min_price", ">="), ("max_price", "<=")):
        try:
            if a.get(key):
                params[key] = float(a[key]); where.append(f"p.price {op} :{key}")
        except ValueError:
            abort(400, description=f"{key} must be numeric.")
    return _envelope(f"SELECT {columns}, {IMG_SQL} FROM properties p WHERE {' AND '.join(where)} ORDER BY p.property_id DESC", params, page, per_page)


@bp.get("/properties/<int:item_id>")
def get_property(item_id):
    db = get_db()
    if g.user and g.user["role"] in STAFF:
        require_access("properties", "properties", "property_id", item_id)
        row = db.execute("SELECT * FROM properties WHERE property_id=?", (item_id,)).fetchone()
    else:
        row = db.execute(f"SELECT {PUBLIC_COLUMNS} FROM properties WHERE property_id=? AND status='Available'", (item_id,)).fetchone()
    if not row:
        abort(404)
    data = dict(row)
    data["images"] = [r["file_path"] for r in db.execute(
        "SELECT file_path FROM property_images WHERE property_id=? ORDER BY is_primary DESC, image_id", (item_id,))]
    return jsonify(data)


@bp.post("/properties")
@api_role_required(*STAFF)
def create_property():
    db, payload = get_db(), request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="Request body must be a JSON object."), 400
    v = validate_property(payload, db)
    if not v.ok:
        return jsonify(error="Validation failed.", details=v.errors), 422
    try:
        cur = db.execute(f"INSERT INTO properties ({', '.join(PROPERTY_COLS)}) VALUES ({', '.join('?' * len(PROPERTY_COLS))})",
                         [v.values[c] for c in PROPERTY_COLS])
        db.commit()
    except sqlite3.IntegrityError as e:
        db.rollback()
        return jsonify(error=f"Constraint violated: {e}"), 409
    row = db.execute("SELECT * FROM properties WHERE property_id=?", (cur.lastrowid,)).fetchone()
    return jsonify(dict(row)), 201


@bp.put("/properties/<int:item_id>")
@api_role_required(*STAFF)
def update_property(item_id):
    db, payload = get_db(), request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="Request body must be a JSON object."), 400
    require_access("properties", "properties", "property_id", item_id)
    existing = db.execute("SELECT * FROM properties WHERE property_id=?", (item_id,)).fetchone()
    v = validate_property({**dict(existing), **payload}, db, existing)  # partial updates are merged onto the stored row
    if not v.ok:
        return jsonify(error="Validation failed.", details=v.errors), 422
    try:
        db.execute(f"UPDATE properties SET {', '.join(c + '=?' for c in PROPERTY_COLS)} WHERE property_id=?",
                   [v.values[c] for c in PROPERTY_COLS] + [item_id])
        db.commit()
    except sqlite3.IntegrityError as e:
        db.rollback()
        return jsonify(error=f"Constraint violated: {e}"), 409
    return jsonify(dict(db.execute("SELECT * FROM properties WHERE property_id=?", (item_id,)).fetchone()))


@bp.delete("/properties/<int:item_id>")
@api_role_required("Admin")
def delete_property(item_id):
    db = get_db()
    try:
        cur = db.execute("DELETE FROM properties WHERE property_id=?", (item_id,))
        db.commit()
    except sqlite3.IntegrityError:
        db.rollback()
        return jsonify(error="Property has related visits, bookings, deals or payments and cannot be deleted."), 409
    if not cur.rowcount:
        abort(404)
    return jsonify(deleted=item_id)


# ------------------------------------------------------------------------------ read-only collections
@bp.get("/<entity>")
@api_role_required(*STAFF)
def list_entity(entity):
    if entity not in ENTITIES:
        abort(404)
    table, pk, kind, order = ENTITIES[entity]
    page, per_page = _paging()
    clause, params = scope(kind, "t") if kind else ("1=1", {})
    return _envelope(f"SELECT t.* FROM {table} t WHERE {clause} ORDER BY t.{order}", params, page, per_page)


@bp.get("/<entity>/<int:item_id>")
@api_role_required(*STAFF)
def get_entity(entity, item_id):
    if entity not in ENTITIES:
        abort(404)
    table, pk, kind, _ = ENTITIES[entity]
    if kind:
        require_access(kind, table, pk, item_id)
    row = get_db().execute(f"SELECT * FROM {table} WHERE {pk}=?", (item_id,)).fetchone()
    if not row:
        abort(404)
    return jsonify(dict(row))
