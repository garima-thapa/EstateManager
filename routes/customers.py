"""Customer management, customer profile and the inquiry inbox."""
import sqlite3

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for

from database import get_db, paginate
from routes.public import PROPERTY_TYPES
from utils.decorators import role_required
from utils.helpers import (F, col, current_agent_id, flash_errors, integrity_message, is_admin, is_agent, options,
                           page_number, require_access, save_row, scope)
from utils.validators import FormValidator

bp = Blueprint("customers", __name__, url_prefix="/customers")
STAFF = ("Admin", "Agent")
TYPES = ["Buyer", "Tenant", "Both"]
COLUMNS = ("full_name", "phone", "email", "address", "customer_type", "preferred_location", "preferred_property_type",
           "min_budget", "max_budget", "requirements", "agent_id")


def validate_customer(data):
    v = FormValidator(data)
    v.text("full_name", "Full name", max_len=100)
    v.phone("phone", "Phone")
    v.email("email", "Email", required=False)
    v.text("address", "Address", required=False)
    v.choice("customer_type", "Customer type", TYPES, default="Buyer")
    v.text("preferred_location", "Preferred location", required=False, max_len=100)
    v.choice("preferred_property_type", "Preferred property type", PROPERTY_TYPES, required=False)
    lo = v.number("min_budget", "Minimum budget", required=False, minimum=0)
    hi = v.number("max_budget", "Maximum budget", required=False, minimum=0)
    if lo is not None and hi is not None and lo > hi:
        v.errors.append("Minimum budget cannot exceed the maximum budget.")
    v.text("requirements", "Requirements", required=False, max_len=1000)
    return v


def _fields():
    f = [F("full_name", "Full name", required=True), F("phone", "Phone", "tel", required=True),
         F("email", "Email", "email"), F("customer_type", "Looking to", "select", options=[(t, t) for t in TYPES], required=True),
         F("address", "Address", col=12),
         F("preferred_location", "Preferred location"),
         F("preferred_property_type", "Preferred property type", "select", options=[(t, t) for t in PROPERTY_TYPES]),
         F("min_budget", "Min budget", "number", min="0", step="0.01", col=3),
         F("max_budget", "Max budget", "number", min="0", step="0.01", col=3),
         F("requirements", "Requirements", "textarea", rows=3, col=12)]
    if is_admin():
        f.insert(4, F("agent_id", "Assigned agent", "select", options=options("SELECT agent_id, full_name FROM agents ORDER BY full_name")))
    return f


@bp.get("/")
@role_required(*STAFF)
def index():
    clause, params = scope("customers", "c")
    where = [clause]
    if request.args.get("q"):
        where.append("(c.full_name LIKE :q OR c.phone LIKE :q OR c.email LIKE :q OR c.requirements LIKE :q)")
        params["q"] = f"%{request.args['q'].strip()}%"
    if request.args.get("type") in TYPES:
        where.append("c.customer_type = :type")
        params["type"] = request.args["type"]
    sql = f"SELECT c.* FROM customers c WHERE {' AND '.join(where)} ORDER BY c.customer_id DESC"
    page = paginate(sql, params, page_number(), current_app.config["PER_PAGE"])
    columns = [col("Name", "full_name", "link", ep="customers.detail", id="customer_id"), col("Phone", "phone"),
               col("Email", "email"), col("Type", "customer_type", "badge"), col("Preferred area", "preferred_location"),
               col("Min budget", "min_budget", "money"), col("Max budget", "max_budget", "money")]
    return render_template("customers/list.html", title="Customers", subtitle="Buyers and tenants",
                           new_url=url_for("customers.new"), new_label="Add customer", page=page,
                           filters=[F("q", "Search", placeholder="Name, phone, email, requirements…", col=5),
                                    F("type", "Type", "select", options=[(t, t) for t in TYPES], col=2)],
                           columns=columns,
                           actions=dict(pk="customer_id", view="customers.detail", edit="customers.edit",
                                        delete="customers.delete", can_edit=True, can_delete=is_admin()))


@bp.get("/<int:item_id>")
@role_required(*STAFF)
def detail(item_id):
    require_access("customers", "customers", "customer_id", item_id)
    db = get_db()
    c = db.execute("SELECT c.*, a.full_name AS agent_name FROM customers c LEFT JOIN agents a ON a.agent_id=c.agent_id "
                   "WHERE c.customer_id=?", (item_id,)).fetchone()
    # Agents only see their own deals with this customer.
    ag, p = (" AND {a}agent_id = :aid", {"aid": current_agent_id()}) if is_agent() else ("", {})
    p["cid"] = item_id

    def rows(sql, alias):
        return db.execute(sql.replace("{AG}", ag.format(a=alias + ".")), p).fetchall()

    visits = rows("SELECT v.*, pr.title FROM visits v JOIN properties pr ON pr.property_id=v.property_id "
                  "WHERE v.customer_id=:cid{AG} ORDER BY v.visit_date DESC", "v")
    bookings = rows("SELECT b.*, pr.title FROM bookings b JOIN properties pr ON pr.property_id=b.property_id "
                    "WHERE b.customer_id=:cid{AG} ORDER BY b.booking_date DESC", "b")
    sales = rows("SELECT s.*, pr.title FROM sales s JOIN properties pr ON pr.property_id=s.property_id "
                 "WHERE s.buyer_id=:cid{AG} ORDER BY s.sale_date DESC", "s")
    rentals = rows("SELECT r.*, pr.title FROM rentals r JOIN properties pr ON pr.property_id=r.property_id "
                   "WHERE r.tenant_id=:cid{AG} ORDER BY r.start_date DESC", "r")
    pay_clause, pay_params = scope("payments", "py")
    payments = db.execute(
        "SELECT py.*, pr.title FROM payments py JOIN properties pr ON pr.property_id=py.property_id "
        f"WHERE py.customer_id=:cid AND {pay_clause} ORDER BY py.payment_date DESC, py.payment_id DESC",
        {**pay_params, "cid": item_id}).fetchall()
    total_paid = sum(r["amount"] for r in payments if r["status"] == "Completed")
    interested = db.execute(
        "SELECT p.property_id, p.title, p.location, p.price, p.status FROM properties p WHERE p.property_id IN ("
        "SELECT property_id FROM visits WHERE customer_id=:cid UNION SELECT property_id FROM bookings WHERE customer_id=:cid "
        "UNION SELECT property_id FROM inquiries WHERE email=:email)", {"cid": item_id, "email": c["email"] or ""}).fetchall()
    where, mp = ["status='Available'"], {}
    if c["preferred_property_type"]:
        where.append("property_type=:t"); mp["t"] = c["preferred_property_type"]
    if c["preferred_location"]:
        where.append("location LIKE :l"); mp["l"] = f"%{c['preferred_location']}%"
    if c["max_budget"] is not None:
        where.append("price <= :hi"); mp["hi"] = c["max_budget"]
    if c["min_budget"] is not None:
        where.append("price >= :lo"); mp["lo"] = c["min_budget"]
    if c["customer_type"] != "Both":
        where.append("category=:cat"); mp["cat"] = "For Sale" if c["customer_type"] == "Buyer" else "For Rent"
    matches = db.execute(f"SELECT property_id, title, location, price, category FROM properties WHERE {' AND '.join(where)} "
                         "ORDER BY price LIMIT 6", mp).fetchall()
    return render_template("customers/detail.html", c=c, visits=visits, bookings=bookings, sales=sales, rentals=rentals,
                           interested=interested, matches=matches, payments=payments, total_paid=total_paid)


def _form(item_id=None):
    db = get_db()
    existing = None
    if item_id:
        require_access("customers", "customers", "customer_id", item_id)
        existing = db.execute("SELECT * FROM customers WHERE customer_id=?", (item_id,)).fetchone()
    if request.method == "POST":
        v = validate_customer(request.form)
        if is_admin():
            v.foreign_key(db, "agent_id", "Assigned agent", "agents", "agent_id", required=False)
        elif is_agent():
            v.values["agent_id"] = existing["agent_id"] if existing else current_agent_id()
        if v.ok:
            try:
                cid = save_row(db, "customers", COLUMNS, v.values, "customer_id", item_id)
                db.commit()
                flash("Customer saved.", "success")
                return redirect(url_for("customers.detail", item_id=cid))
            except sqlite3.IntegrityError as e:
                db.rollback()
                flash(integrity_message(e), "danger")
        else:
            flash_errors(v.errors)
        values = request.form
    else:
        values = dict(existing) if existing else {"customer_type": "Buyer"}
    return render_template("customers/form.html", title="Edit customer" if item_id else "New customer",
                           fields=_fields(), values=values, cancel_url=url_for("customers.index"))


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
    try:
        db.execute("DELETE FROM customers WHERE customer_id=?", (item_id,))
        db.commit()
        flash("Customer deleted.", "success")
    except sqlite3.IntegrityError:
        db.rollback()
        flash("This customer has visits, bookings, deals or payments and cannot be deleted.", "danger")
        return redirect(url_for("customers.detail", item_id=item_id))
    return redirect(url_for("customers.index"))


# ----------------------------------------------------------------------------- inquiry inbox
@bp.get("/inquiries")
@role_required(*STAFF)
def inquiries():
    clause, params = scope("inquiries", "i")
    where = [clause]
    if request.args.get("status") in ("New", "Handled"):
        where.append("i.status=:st")
        params["st"] = request.args["status"]
    sql = ("SELECT i.*, p.title AS property_title FROM inquiries i LEFT JOIN properties p ON p.property_id=i.property_id "
           f"WHERE {' AND '.join(where)} ORDER BY i.status='Handled', i.created_at DESC")
    page = paginate(sql, params, page_number(), current_app.config["PER_PAGE"])
    columns = [col("Received", "created_at", "date"), col("Name", "name"), col("Email", "email"), col("Phone", "phone"),
               col("Property", "property_title", "link", ep="properties.detail", id="property_id"),
               col("Message", "message", "text", trunc=70), col("Status", "status", "badge")]
    actions = dict(pk="inquiry_id", can_delete=is_admin(), delete="customers.delete_inquiry",
                   extra=[dict(label="Mark handled", ep="customers.handle_inquiry", icon="check2", cls="outline-success",
                               if_k="status", if_v=["New"])])
    return render_template("customers/list.html", title="Inquiries", subtitle="Messages from the public storefront",
                           page=page, filters=[F("status", "Status", "select", options=[("New", "New"), ("Handled", "Handled")], col=2)],
                           columns=columns, actions=actions)


@bp.post("/inquiries/<int:item_id>/handled")
@role_required(*STAFF)
def handle_inquiry(item_id):
    require_access("inquiries", "inquiries", "inquiry_id", item_id)
    db = get_db()
    db.execute("UPDATE inquiries SET status='Handled' WHERE inquiry_id=?", (item_id,))
    db.commit()
    flash("Inquiry marked as handled.", "success")
    return redirect(url_for("customers.inquiries"))


@bp.post("/inquiries/<int:item_id>/delete")
@role_required("Admin")
def delete_inquiry(item_id):
    db = get_db()
    db.execute("DELETE FROM inquiries WHERE inquiry_id=?", (item_id,))
    db.commit()
    flash("Inquiry deleted.", "info")
    return redirect(url_for("customers.inquiries"))
