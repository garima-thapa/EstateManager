"""Booking / reservation management."""
import sqlite3

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for

from database import get_db, paginate
from services import transaction_service as tx
from utils.decorators import role_required
from utils.helpers import (F, col, current_agent_id, flash_errors, integrity_message, is_admin, is_agent, options,
                           page_number, payments_for, require_access, scope, today)
from utils.validators import BusinessError, FormValidator

bp = Blueprint("bookings", __name__, url_prefix="/bookings")
STAFF = ("Admin", "Agent")
STATUSES = ["Pending", "Confirmed", "Cancelled", "Completed"]
PAY = ["Unpaid", "Partial", "Paid"]


@bp.get("/")
@role_required(*STAFF)
def index():
    clause, params = scope("bookings", "b")
    where, a = [clause], request.args
    if a.get("status") in STATUSES:
        where.append("b.booking_status=:st"); params["st"] = a["status"]
    if a.get("payment_status") in PAY:
        where.append("b.payment_status=:ps"); params["ps"] = a["payment_status"]
    if a.get("q"):
        where.append("(c.full_name LIKE :q OR p.title LIKE :q)"); params["q"] = f"%{a['q'].strip()}%"
    if a.get("start"):
        where.append("b.booking_date >= :s"); params["s"] = a["start"]
    if a.get("end"):
        where.append("b.booking_date <= :e"); params["e"] = a["end"]
    sql = ("SELECT b.*, c.full_name AS customer_name, p.title AS property_title, ag.full_name AS agent_name FROM bookings b "
           "JOIN customers c ON c.customer_id=b.customer_id JOIN properties p ON p.property_id=b.property_id "
           f"JOIN agents ag ON ag.agent_id=b.agent_id WHERE {' AND '.join(where)} ORDER BY b.booking_id DESC")
    page = paginate(sql, params, page_number(), current_app.config["PER_PAGE"])
    columns = [col("#", "booking_id"), col("Date", "booking_date", "date"),
               col("Property", "property_title", "link", ep="properties.detail", id="property_id"),
               col("Customer", "customer_name", "link", ep="customers.detail", id="customer_id"),
               col("Agent", "agent_name"), col("Amount", "booking_amount", "money"),
               col("Payment", "payment_status", "badge"), col("Status", "booking_status", "badge")]
    post = lambda label, value, icon, cls, if_v, confirm=None: dict(label=label, ep="bookings.set_status", icon=icon, cls=cls,
                                                                      if_k="booking_status", if_v=if_v, value=value, confirm=confirm)
    actions = dict(pk="booking_id", view="bookings.detail", edit="bookings.edit", delete="bookings.delete", can_edit=True,
                   can_delete=is_admin(),
                   extra=[post("Confirm booking", "Confirmed", "check2-circle", "outline-success", ["Pending"]),
                          post("Mark completed", "Completed", "flag", "outline-primary", ["Confirmed"]),
                          post("Cancel booking", "Cancelled", "x-circle", "outline-warning", ["Pending", "Confirmed"], "Cancel this booking?"),
                          dict(label="Record payment", ep="payments.new", id_arg="id", args={"type": "Booking"}, method="get",
                               icon="cash-coin", cls="outline-secondary", if_k="payment_status", if_v=["Unpaid", "Partial"])])
    return render_template("bookings/list.html", title="Bookings", subtitle="Reservations and booking deposits",
                           new_url=url_for("bookings.new"), new_label="New booking", page=page,
                           filters=[F("q", "Search", placeholder="Customer or property", col=3),
                                    F("status", "Status", "select", options=[(s, s) for s in STATUSES], col=2),
                                    F("payment_status", "Payment", "select", options=[(s, s) for s in PAY], col=2),
                                    F("start", "From", "date", col=2), F("end", "To", "date", col=2)],
                           columns=columns, actions=actions)


@bp.get("/<int:item_id>")
@role_required(*STAFF)
def detail(item_id):
    require_access("bookings", "bookings", "booking_id", item_id)
    db = get_db()
    b = db.execute("SELECT b.*, c.full_name AS customer_name, p.title AS property_title, a.full_name AS agent_name FROM bookings b "
                   "JOIN customers c ON c.customer_id=b.customer_id JOIN properties p ON p.property_id=b.property_id "
                   "JOIN agents a ON a.agent_id=b.agent_id WHERE b.booking_id=?", (item_id,)).fetchone()
    due, paid, remaining = tx.balance(db, "Booking", item_id)
    fields = [("Property", b["property_title"], "link", url_for("properties.detail", item_id=b["property_id"])),
              ("Customer", b["customer_name"], "link", url_for("customers.detail", item_id=b["customer_id"])),
              ("Agent", b["agent_name"]), ("Booking date", b["booking_date"], "date"), ("Status", b["booking_status"], "badge"),
              ("Payment status", b["payment_status"], "badge"), ("Notes", b["notes"])]
    return render_template("bookings/detail.html", title=f"Booking #{item_id}", fields=fields, payments=payments_for("Booking", item_id),
                           balance=(due, paid, remaining), pay_url=url_for("payments.new", type="Booking", id=item_id),
                           back_url=url_for("bookings.index"), can_pay=b["booking_status"] != "Cancelled")


def _new_fields():
    cust_clause, cp = scope("customers", "c")
    prop_clause, pp = scope("properties", "p")
    return [
        F("property_id", "Property", "select", required=True, options=options(
            f"SELECT p.property_id, p.title || ' — ' || p.location FROM properties p WHERE p.status='Available' AND {prop_clause} ORDER BY p.title", pp)),
        F("customer_id", "Customer", "select", required=True, options=options(
            f"SELECT c.customer_id, c.full_name FROM customers c WHERE {cust_clause} ORDER BY c.full_name", cp)),
        *([F("agent_id", "Agent", "select", required=True, options=options("SELECT agent_id, full_name FROM agents WHERE status='Active' ORDER BY full_name"))] if not is_agent() else []),
        F("booking_date", "Booking date", "date", required=True, col=3),
        F("booking_amount", "Booking amount", "number", min="0", step="0.01", col=3),
        F("booking_status", "Status", "select", options=[("Pending", "Pending"), ("Confirmed", "Confirmed")], required=True, col=3),
        F("notes", "Notes", "textarea", rows=3, col=12)]


def _edit_fields(b):
    return [F("property_ro", "Property", readonly=True), F("customer_ro", "Customer", readonly=True),
            F("booking_date", "Booking date", "date", required=True, col=3),
            F("booking_amount", "Booking amount", "number", min="0", step="0.01", col=3),
            F("booking_status", "Status", "select", options=[(s, s) for s in STATUSES], required=True, col=3),
            F("notes", "Notes", "textarea", rows=3, col=12)]


@bp.route("/new", methods=["GET", "POST"])
@role_required(*STAFF)
def new():
    db = get_db()
    if request.method == "POST":
        v = FormValidator(request.form)
        v.foreign_key(db, "property_id", "Property", "properties", "property_id")
        v.foreign_key(db, "customer_id", "Customer", "customers", "customer_id")
        v.date("booking_date", "Booking date")
        v.number("booking_amount", "Booking amount", required=False, minimum=0, default=0.0)
        v.choice("booking_status", "Status", ("Pending", "Confirmed"), default="Pending")
        v.text("notes", "Notes", required=False, max_len=500)
        if is_agent():
            v.values["agent_id"] = current_agent_id()
        else:
            v.foreign_key(db, "agent_id", "Agent", "agents", "agent_id")
        if v.ok:
            d = v.values
            try:
                if is_agent():
                    require_access("properties", "properties", "property_id", d["property_id"])
                    require_access("customers", "customers", "customer_id", d["customer_id"])
                bid = tx.create_booking(db, d["property_id"], d["customer_id"], d["agent_id"], d["booking_date"],
                                        d["booking_amount"], d["booking_status"], d["notes"])
                db.commit()
                flash("Booking created." + (" Property is now reserved." if d["booking_status"] == "Confirmed" else ""), "success")
                return redirect(url_for("bookings.detail", item_id=bid))
            except (BusinessError, sqlite3.IntegrityError) as e:
                db.rollback()
                flash(str(e) if isinstance(e, BusinessError) else integrity_message(e), "danger")
        else:
            flash_errors(v.errors)
        values = request.form
    else:
        values = {"booking_date": today(), "booking_status": "Pending", "booking_amount": 0,
                  "property_id": request.args.get("property_id", ""), "customer_id": request.args.get("customer_id", "")}
    return render_template("bookings/form.html", title="New booking", fields=_new_fields(), values=values,
                           cancel_url=url_for("bookings.index"))


@bp.route("/<int:item_id>/edit", methods=["GET", "POST"])
@role_required(*STAFF)
def edit(item_id):
    require_access("bookings", "bookings", "booking_id", item_id)
    db = get_db()
    b = db.execute("SELECT b.*, p.title AS property_title, c.full_name AS customer_name FROM bookings b "
                   "JOIN properties p ON p.property_id=b.property_id JOIN customers c ON c.customer_id=b.customer_id "
                   "WHERE b.booking_id=?", (item_id,)).fetchone()
    if request.method == "POST":
        v = FormValidator(request.form)
        v.date("booking_date", "Booking date")
        v.number("booking_amount", "Booking amount", minimum=0)
        v.choice("booking_status", "Status", STATUSES)
        v.text("notes", "Notes", required=False, max_len=500)
        if v.ok:
            d = v.values
            try:
                tx.update_booking(db, item_id, d["booking_date"], d["booking_amount"], d["notes"], d["booking_status"])
                db.commit()
                flash("Booking updated.", "success")
                return redirect(url_for("bookings.detail", item_id=item_id))
            except (BusinessError, sqlite3.IntegrityError) as e:
                db.rollback()
                flash(str(e) if isinstance(e, BusinessError) else integrity_message(e), "danger")
        else:
            flash_errors(v.errors)
        values = {**request.form, "property_ro": b["property_title"], "customer_ro": b["customer_name"]}
    else:
        values = {**dict(b), "property_ro": b["property_title"], "customer_ro": b["customer_name"]}
    return render_template("bookings/form.html", title=f"Edit booking #{item_id}", fields=_edit_fields(b), values=values,
                           cancel_url=url_for("bookings.index"))


@bp.post("/<int:item_id>/status")
@role_required(*STAFF)
def set_status(item_id):
    require_access("bookings", "bookings", "booking_id", item_id)
    new_status = request.form.get("value")
    if new_status not in STATUSES:
        abort(400)
    db = get_db()
    try:
        tx.apply_booking_status(db, item_id, new_status)
        db.commit()
        flash(f"Booking {new_status.lower()}." + (" The property is now reserved." if new_status == "Confirmed" else ""), "success")
    except (BusinessError, sqlite3.IntegrityError) as e:
        db.rollback()
        flash(str(e) if isinstance(e, BusinessError) else integrity_message(e), "danger")
    return redirect(request.referrer or url_for("bookings.index"))


@bp.post("/<int:item_id>/delete")
@role_required("Admin")
def delete(item_id):
    db = get_db()
    try:
        tx.delete_booking(db, item_id)
        db.commit()
        flash("Booking deleted.", "info")
    except BusinessError as e:
        db.rollback()
        flash(str(e), "danger")
    return redirect(url_for("bookings.index"))
