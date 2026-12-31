"""Customer portal: browse listings, request visits/bookings, see own activity and receipts."""
import sqlite3

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, url_for

from database import get_db, paginate
from routes.payments import receipt_context
from routes.public import PROPERTY_TYPES, listing_query
from routes.visits import check_conflicts
from services import transaction_service as tx
from utils.decorators import role_required
from utils.helpers import flash_errors, page_number, today
from utils.validators import BusinessError, FormValidator

bp = Blueprint("portal", __name__, url_prefix="/portal")


def my_customer_id():
    cid = g.user["linked_customer_id"]
    if not cid:
        abort(403)
    return cid


def _available_property(db, item_id):
    p = db.execute("SELECT * FROM properties WHERE property_id=? AND status='Available'", (item_id,)).fetchone()
    if not p:
        abort(404)
    return p


@bp.get("/")
@role_required("Customer")
def index():
    db, cid = get_db(), my_customer_id()
    q = lambda sql: db.execute(sql, (cid,)).fetchall()
    return render_template(
        "portal/index.html",
        visits=q("SELECT v.*, p.title, p.location, a.full_name AS agent_name FROM visits v JOIN properties p ON p.property_id=v.property_id "
                 "JOIN agents a ON a.agent_id=v.agent_id WHERE v.customer_id=? ORDER BY v.visit_date DESC, v.visit_time DESC"),
        bookings=q("SELECT b.*, p.title FROM bookings b JOIN properties p ON p.property_id=b.property_id WHERE b.customer_id=? ORDER BY b.booking_id DESC"),
        sales=q("SELECT s.*, p.title FROM sales s JOIN properties p ON p.property_id=s.property_id WHERE s.buyer_id=? ORDER BY s.sale_date DESC"),
        rentals=q("SELECT r.*, p.title FROM rentals r JOIN properties p ON p.property_id=r.property_id WHERE r.tenant_id=? ORDER BY r.start_date DESC"),
        payments=q("SELECT py.*, p.title FROM payments py JOIN properties p ON p.property_id=py.property_id WHERE py.customer_id=? "
                   "ORDER BY py.payment_date DESC, py.payment_id DESC"))


@bp.get("/properties")
@role_required("Customer")
def properties():
    sql, params = listing_query(request.args)
    page = paginate(sql, params, page_number(), 9)
    return render_template("portal/properties.html", page=page, types=PROPERTY_TYPES)


@bp.get("/properties/<int:item_id>")
@role_required("Customer")
def property_detail(item_id):
    db = get_db()
    p = db.execute("SELECT p.*, a.full_name AS agent_name, a.phone AS agent_phone FROM properties p JOIN agents a ON a.agent_id=p.agent_id "
                   "WHERE p.property_id=? AND p.status='Available'", (item_id,)).fetchone()
    if not p:
        abort(404)
    images = db.execute("SELECT * FROM property_images WHERE property_id=? ORDER BY is_primary DESC, image_id", (item_id,)).fetchall()
    return render_template("portal/property.html", p=p, images=images, today=today())


@bp.post("/properties/<int:item_id>/visit")
@role_required("Customer")
def request_visit(item_id):
    db, cid = get_db(), my_customer_id()
    prop = _available_property(db, item_id)
    v = FormValidator(request.form)
    v.date("visit_date", "Preferred date")
    v.time("visit_time", "Preferred time")
    v.text("notes", "Notes", required=False, max_len=500)
    if v.ok and v.values["visit_date"] < today():
        v.errors.append("Please choose a date that is today or later.")
    if not v.ok:
        flash_errors(v.errors)
        return redirect(url_for("portal.property_detail", item_id=item_id))
    d = v.values
    try:
        check_conflicts(db, prop["agent_id"], item_id, d["visit_date"], d["visit_time"])
        db.execute("INSERT INTO visits (customer_id, property_id, agent_id, visit_date, visit_time, status, notes) "
                   "VALUES (?,?,?,?,?, 'Scheduled', ?)", (cid, item_id, prop["agent_id"], d["visit_date"], d["visit_time"], d["notes"]))
        db.commit()
        flash("Visit requested! It is on your schedule — the agent will contact you if the time needs to change.", "success")
        return redirect(url_for("portal.index") + "#visits")
    except (BusinessError, sqlite3.IntegrityError) as e:
        db.rollback()
        flash(str(e) if isinstance(e, BusinessError) else "That time slot is already taken. Please choose another time.", "danger")
        return redirect(url_for("portal.property_detail", item_id=item_id))


@bp.post("/properties/<int:item_id>/book")
@role_required("Customer")
def request_booking(item_id):
    db, cid = get_db(), my_customer_id()
    prop = _available_property(db, item_id)
    v = FormValidator(request.form)
    v.text("notes", "Notes", required=False, max_len=500)
    try:
        tx.create_booking(db, item_id, cid, prop["agent_id"], today(), 0.0, "Pending", v.values.get("notes"))
        db.commit()
        flash("Booking requested. An agent will confirm it and tell you about any booking deposit.", "success")
        return redirect(url_for("portal.index") + "#bookings")
    except (BusinessError, sqlite3.IntegrityError) as e:
        db.rollback()
        flash(str(e) if isinstance(e, BusinessError) else "Could not create the booking.", "danger")
        return redirect(url_for("portal.property_detail", item_id=item_id))


@bp.post("/visits/<int:item_id>/cancel")
@role_required("Customer")
def cancel_visit(item_id):
    db, cid = get_db(), my_customer_id()
    cur = db.execute("UPDATE visits SET status='Cancelled' WHERE visit_id=? AND customer_id=? AND status='Scheduled'", (item_id, cid))
    db.commit()
    flash("Visit cancelled." if cur.rowcount else "That visit cannot be cancelled.", "info" if cur.rowcount else "warning")
    return redirect(url_for("portal.index") + "#visits")


@bp.get("/receipt/<int:item_id>")
@role_required("Customer")
def receipt(item_id):
    ctx = receipt_context(item_id)
    if ctx["p"]["customer_id"] != my_customer_id():
        abort(403)
    return render_template("payments/receipt.html", **ctx, back_url=url_for("portal.index") + "#payments")
