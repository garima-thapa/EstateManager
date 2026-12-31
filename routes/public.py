"""Public storefront (guests): browse available listings and send an inquiry."""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from database import get_db, paginate, query_all, query_one
from utils.helpers import flash_errors, page_number
from utils.validators import FormValidator

bp = Blueprint("public", __name__)

PROPERTY_TYPES = ["House", "Apartment", "Land", "Commercial building", "Shop", "Office", "Other"]
IMG_SQL = ("(SELECT file_path FROM property_images i WHERE i.property_id = p.property_id "
           "ORDER BY i.is_primary DESC, i.image_id LIMIT 1) AS image")


def listing_query(args, extra_where=""):
    """Shared by the storefront and the customer portal: Available listings + filters."""
    where, params = ["p.status = 'Available'"], {}
    if args.get("q"):
        where.append("(p.title LIKE :q OR p.location LIKE :q OR p.address LIKE :q)")
        params["q"] = f"%{args['q'].strip()}%"
    if args.get("type") in PROPERTY_TYPES:
        where.append("p.property_type = :type")
        params["type"] = args["type"]
    if args.get("category") in ("For Sale", "For Rent"):
        where.append("p.category = :category")
        params["category"] = args["category"]
    for key, op in (("min_price", ">="), ("max_price", "<=")):
        try:
            if args.get(key):
                params[key] = float(args[key])
                where.append(f"p.price {op} :{key}")
        except ValueError:
            pass
    order = {"price_asc": "p.price ASC", "price_desc": "p.price DESC", "area": "p.area DESC"}.get(
        args.get("sort"), "p.listing_date DESC, p.property_id DESC")
    sql = (f"SELECT p.*, {IMG_SQL} FROM properties p WHERE {' AND '.join(where)} {extra_where} ORDER BY {order}")
    return sql, params


@bp.get("/")
def home():
    sql, params = listing_query(request.args)
    page = paginate(sql, params, page_number(), 9)
    stats = query_one("SELECT COUNT(*) n, COUNT(DISTINCT location) locs FROM properties WHERE status='Available'")
    return render_template("public/home.html", page=page, stats=stats, types=PROPERTY_TYPES)


@bp.get("/property/<int:item_id>")
def detail(item_id):
    prop = query_one(
        "SELECT p.*, a.full_name AS agent_name, a.phone AS agent_phone, a.email AS agent_email "
        "FROM properties p JOIN agents a ON a.agent_id = p.agent_id WHERE p.property_id=? AND p.status='Available'",
        (item_id,))
    if not prop:
        abort(404)
    images = query_all("SELECT * FROM property_images WHERE property_id=? ORDER BY is_primary DESC, image_id", (item_id,))
    return render_template("public/detail.html", p=prop, images=images)


@bp.post("/property/<int:item_id>/inquire")
def inquire(item_id):
    db = get_db()
    if not db.execute("SELECT 1 FROM properties WHERE property_id=? AND status='Available'", (item_id,)).fetchone():
        abort(404)
    v = FormValidator(request.form)
    v.text("name", "Your name", max_len=100)
    v.email("email", "Email")
    v.phone("phone", "Phone", required=False)
    v.text("message", "Message", max_len=1000)
    if not v.ok:
        flash_errors(v.errors)
    else:
        db.execute("INSERT INTO inquiries (property_id, name, email, phone, message) VALUES (?,?,?,?,?)",
                   (item_id, v.values["name"], v.values["email"], v.values["phone"], v.values["message"]))
        db.commit()
        flash("Thanks! Your inquiry was sent and an agent will contact you shortly.", "success")
    return redirect(url_for("public.detail", item_id=item_id) + "#inquiry")
