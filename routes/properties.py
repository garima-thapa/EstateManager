"""Property CRUD, image management, search and multi-filter."""
import sqlite3

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, url_for

from database import get_db, paginate, query_all, query_one
from routes.public import IMG_SQL, PROPERTY_TYPES
from utils.decorators import role_required
from utils.helpers import (F, col, current_agent_id, flash_errors, is_admin, is_agent, options, page_number,
                           remove_image_file, require_access, save_image, scope)
from utils.validators import FormValidator

bp = Blueprint("properties", __name__, url_prefix="/properties")
STATUSES = ["Available", "Reserved", "Sold", "Rented"]
CATEGORIES = ["For Sale", "For Rent"]
STAFF = ("Admin", "Agent")


def _opts(items):
    return [(i, i) for i in items]


def validate_property(data, db, existing=None):
    """Validate property data (form or JSON). Returns a FormValidator; used by the REST API too."""
    v = FormValidator(data)
    v.text("title", "Title", max_len=150)
    v.choice("property_type", "Property type", PROPERTY_TYPES)
    v.choice("category", "Listing category", CATEGORIES)
    v.foreign_key(db, "owner_id", "Owner", "owners", "owner_id")
    v.text("location", "Location", max_len=100)
    v.text("address", "Address", required=False, max_len=200)
    v.text("description", "Description", required=False, max_len=3000)
    v.number("price", "Price", minimum=0.01)
    v.number("area", "Area (sq ft)", minimum=0.01)
    v.number("bedrooms", "Bedrooms", required=False, minimum=0, integer=True, default=0)
    v.number("bathrooms", "Bathrooms", required=False, minimum=0, integer=True, default=0)
    v.number("floor", "Floor", required=False, minimum=0, integer=True, default=0)
    if is_agent():
        v.values["agent_id"] = current_agent_id()
    else:
        v.foreign_key(db, "agent_id", "Agent", "agents", "agent_id")
    if is_admin():
        v.choice("status", "Status", STATUSES, required=False, default=(existing["status"] if existing else "Available"))
        if existing and v.values["status"] != existing["status"]:
            busy = db.execute(
                "SELECT 1 FROM sales WHERE property_id=? AND sale_status='Completed' UNION "
                "SELECT 1 FROM rentals WHERE property_id=? AND rental_status='Active'",
                (existing["property_id"],) * 2).fetchone()
            if busy:
                v.errors.append("Status is locked while the property has a completed sale or an active rental. "
                                "Cancel or complete that deal first.")
    else:
        v.values["status"] = existing["status"] if existing else "Available"
    return v


def _fields():
    return [
        F("title", "Title", required=True, col=8),
        F("property_type", "Type", "select", options=_opts(PROPERTY_TYPES), required=True, col=4),
        F("category", "Listing", "select", options=_opts(CATEGORIES), required=True, col=3),
        F("price", "Price (monthly rent if For Rent)", "number", step="0.01", min="0", required=True, col=3),
        F("area", "Area (sq ft)", "number", step="0.01", min="0", required=True, col=3),
        F("location", "Location / neighbourhood", required=True, col=3),
        F("address", "Street address", col=6),
        F("owner_id", "Owner", "select", options=options("SELECT owner_id, full_name FROM owners ORDER BY full_name"), required=True, col=3),
        *([F("agent_id", "Agent", "select", options=options("SELECT agent_id, full_name FROM agents WHERE status='Active' ORDER BY full_name"), required=True, col=3)] if not is_agent() else [F("agent_ro", "Agent", readonly=True, col=3)]),
        F("bedrooms", "Bedrooms", "number", min="0", col=2), F("bathrooms", "Bathrooms", "number", min="0", col=2),
        F("floor", "Floor", "number", min="0", col=2),
        *([F("status", "Status", "select", options=_opts(STATUSES), col=3)] if is_admin() else []),
        F("description", "Description", "textarea", rows=4, col=12),
    ]


@bp.get("/")
@role_required(*STAFF)
def index():
    clause, params = scope("properties", "p")
    where, a = [clause], request.args
    if a.get("q"):
        where.append("(p.title LIKE :q OR p.address LIKE :q OR p.description LIKE :q)")
        params["q"] = f"%{a['q'].strip()}%"
    if a.get("location"):
        where.append("p.location LIKE :loc")
        params["loc"] = f"%{a['location'].strip()}%"
    for key, column in (("type", "property_type"), ("status", "status"), ("category", "category")):
        if a.get(key):
            where.append(f"p.{column} = :{key}")
            params[key] = a[key]
    for key in ("owner_id", "agent_id"):
        if a.get(key, "").isdigit():
            where.append(f"p.{key} = :{key}")
            params[key] = int(a[key])
    for key, column, op in (("min_price", "price", ">="), ("max_price", "price", "<="),
                            ("min_area", "area", ">="), ("max_area", "area", "<=")):
        try:
            if a.get(key):
                params[key] = float(a[key])
                where.append(f"p.{column} {op} :{key}")
        except ValueError:
            flash(f"Ignored invalid value for {key.replace('_', ' ')}.", "warning")
    sql = (f"SELECT p.*, o.full_name AS owner_name, ag.full_name AS agent_name, {IMG_SQL} FROM properties p "
           "JOIN owners o ON o.owner_id=p.owner_id JOIN agents ag ON ag.agent_id=p.agent_id "
           f"WHERE {' AND '.join(where)} ORDER BY p.property_id DESC")
    page = paginate(sql, params, page_number(), current_app.config["PER_PAGE"])
    filters = [F("q", "Search", placeholder="Title, address…", col=3), F("location", "Location", col=2),
               F("type", "Type", "select", options=_opts(PROPERTY_TYPES), col=2),
               F("status", "Status", "select", options=_opts(STATUSES), col=2),
               F("category", "Listing", "select", options=_opts(CATEGORIES), col=2),
               F("min_price", "Min price", "number", col=2), F("max_price", "Max price", "number", col=2),
               F("min_area", "Min area", "number", col=2), F("max_area", "Max area", "number", col=2),
               F("owner_id", "Owner", "select", options=options("SELECT owner_id, full_name FROM owners ORDER BY full_name"), col=2)]
    if not is_agent():
        filters.append(F("agent_id", "Agent", "select", options=options("SELECT agent_id, full_name FROM agents ORDER BY full_name"), col=2))
    columns = [col("", "image", "thumb"),
               col("Title", "title", "link", ep="properties.detail", id="property_id"),
               col("Type", "property_type"), col("Location", "location"), col("Listing", "category"),
               col("Price", "price", "money"), col("Area", "area", "area"),
               col("Owner", "owner_name"), col("Agent", "agent_name"), col("Status", "status", "badge")]
    actions = dict(pk="property_id", view="properties.detail", edit="properties.edit", delete="properties.delete",
                   can_edit=True, can_delete=is_admin())
    return render_template("properties/list.html", title="Properties", subtitle="Listings, availability and assignments",
                           new_url=url_for("properties.new"), new_label="Add property", page=page,
                           filters=filters, columns=columns, actions=actions)


@bp.get("/<int:item_id>")
@role_required(*STAFF)
def detail(item_id):
    require_access("properties", "properties", "property_id", item_id)
    db = get_db()
    p = db.execute("SELECT p.*, o.full_name AS owner_name, o.phone AS owner_phone, o.email AS owner_email, "
                   "a.full_name AS agent_name FROM properties p JOIN owners o ON o.owner_id=p.owner_id "
                   "JOIN agents a ON a.agent_id=p.agent_id WHERE p.property_id=?", (item_id,)).fetchone()
    q = lambda sql: db.execute(sql, (item_id,)).fetchall()
    return render_template(
        "properties/detail.html", p=p,
        images=q("SELECT * FROM property_images WHERE property_id=? ORDER BY is_primary DESC, image_id"),
        visits=q("SELECT v.*, c.full_name AS customer_name FROM visits v JOIN customers c ON c.customer_id=v.customer_id "
                 "WHERE v.property_id=? ORDER BY v.visit_date DESC"),
        bookings=q("SELECT b.*, c.full_name AS customer_name FROM bookings b JOIN customers c ON c.customer_id=b.customer_id "
                   "WHERE b.property_id=? ORDER BY b.booking_date DESC"),
        sales=q("SELECT s.*, c.full_name AS customer_name FROM sales s JOIN customers c ON c.customer_id=s.buyer_id "
                "WHERE s.property_id=? ORDER BY s.sale_date DESC"),
        rentals=q("SELECT r.*, c.full_name AS customer_name FROM rentals r JOIN customers c ON c.customer_id=r.tenant_id "
                  "WHERE r.property_id=? ORDER BY r.start_date DESC"),
        inquiries=q("SELECT * FROM inquiries WHERE property_id=? ORDER BY created_at DESC LIMIT 10"))


def _store_images(db, property_id):
    """Save uploaded files; the first image of a property becomes its primary image."""
    saved = 0
    for f in request.files.getlist("images"):
        if not f or not f.filename:
            continue
        try:
            name = save_image(f, current_app.config["UPLOAD_FOLDER"], current_app.config["ALLOWED_IMAGE_EXTENSIONS"])
        except ValueError as e:
            flash(str(e), "warning")
            continue
        has_primary = db.execute("SELECT 1 FROM property_images WHERE property_id=? AND is_primary=1", (property_id,)).fetchone()
        db.execute("INSERT INTO property_images (property_id, file_path, is_primary) VALUES (?,?,?)",
                   (property_id, name, 0 if has_primary else 1))
        saved += 1
    return saved


def _form(item_id=None):
    db = get_db()
    existing = None
    if item_id:
        require_access("properties", "properties", "property_id", item_id)
        existing = db.execute("SELECT * FROM properties WHERE property_id=?", (item_id,)).fetchone()
    if request.method == "POST":
        v = validate_property(request.form, db, existing)
        if v.ok:
            d = v.values
            try:
                cols = ("title", "property_type", "category", "owner_id", "agent_id", "location", "address",
                        "description", "price", "area", "bedrooms", "bathrooms", "floor", "status")
                if existing:
                    db.execute(f"UPDATE properties SET {', '.join(c + '=?' for c in cols)} WHERE property_id=?",
                               [d[c] for c in cols] + [item_id])
                    pid = item_id
                else:
                    pid = db.execute(f"INSERT INTO properties ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                                     [d[c] for c in cols]).lastrowid
                _store_images(db, pid)
                db.commit()
                flash("Property saved.", "success")
                return redirect(url_for("properties.detail", item_id=pid))
            except sqlite3.IntegrityError as e:
                db.rollback()
                flash(f"Could not save the property: {e}", "danger")
        else:
            flash_errors(v.errors)
        values = request.form
    else:
        values = dict(existing) if existing else {"category": "For Sale", "property_type": "House", "status": "Available"}
    if is_agent():
        values = {**values, "agent_ro": g.user["full_name"]}
    images = query_all("SELECT * FROM property_images WHERE property_id=? ORDER BY is_primary DESC", (item_id,)) if item_id else []
    return render_template("properties/form.html", title="Edit property" if item_id else "New property",
                           fields=_fields(), values=values, cancel_url=url_for("properties.index"),
                           multipart=True, images=images, item_id=item_id)


@bp.route("/new", methods=["GET", "POST"])
@role_required(*STAFF)
def new():
    return _form()


@bp.route("/<int:item_id>/edit", methods=["GET", "POST"])
@role_required(*STAFF)
def edit(item_id):
    return _form(item_id)


@bp.post("/<int:item_id>/delete")
@role_required("Admin")
def delete(item_id):
    db = get_db()
    files = [r["file_path"] for r in db.execute("SELECT file_path FROM property_images WHERE property_id=?", (item_id,))]
    try:
        cur = db.execute("DELETE FROM properties WHERE property_id=?", (item_id,))
        db.commit()
    except sqlite3.IntegrityError:
        db.rollback()
        flash("This property has visits, bookings, sales, rentals or payments and cannot be deleted.", "danger")
        return redirect(url_for("properties.detail", item_id=item_id))
    if not cur.rowcount:
        abort(404)
    if not any(f.startswith("demo_") for f in files):
        for f in files:
            remove_image_file(current_app.config["UPLOAD_FOLDER"], f)
    flash("Property deleted.", "success")
    return redirect(url_for("properties.index"))


@bp.post("/<int:item_id>/images/<int:image_id>/<action>")
@role_required(*STAFF)
def image_action(item_id, image_id, action):
    require_access("properties", "properties", "property_id", item_id)
    db = get_db()
    img = db.execute("SELECT * FROM property_images WHERE image_id=? AND property_id=?", (image_id, item_id)).fetchone()
    if not img or action not in ("primary", "delete"):
        abort(404)
    if action == "primary":
        db.execute("UPDATE property_images SET is_primary = (image_id = ?) WHERE property_id=?", (image_id, item_id))
        flash("Primary photo updated.", "success")
    else:
        db.execute("DELETE FROM property_images WHERE image_id=?", (image_id,))
        if img["is_primary"]:
            db.execute("UPDATE property_images SET is_primary=1 WHERE image_id=(SELECT MIN(image_id) FROM property_images WHERE property_id=?)", (item_id,))
        if not img["file_path"].startswith("demo_"):
            remove_image_file(current_app.config["UPLOAD_FOLDER"], img["file_path"])
        flash("Photo removed.", "info")
    db.commit()
    return redirect(url_for("properties.edit", item_id=item_id))
