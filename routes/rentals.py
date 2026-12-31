"""Rental management: Active rentals mark the property Rented; ending one frees it again."""
import sqlite3

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for

from database import get_db, paginate, query_all, query_one
from services import transaction_service as tx
from utils.decorators import role_required
from utils.helpers import (F, col, current_agent_id, flash_errors, integrity_message, is_admin, is_agent, options,
                           page_number, payments_for, require_access, scope, today)
from utils.validators import BusinessError, FormValidator

bp = Blueprint("rentals", __name__, url_prefix="/rentals")
STAFF = ("Admin", "Agent")
METHODS = ["Cash", "Bank transfer", "Online payment", "Other"]
STATUSES = ["Active", "Completed", "Cancelled"]


@bp.get("/")
@role_required(*STAFF)
def index():
    clause, params = scope("rentals", "r")
    where, a = [clause], request.args
    if a.get("status") in STATUSES:
        where.append("r.rental_status=:st"); params["st"] = a["status"]
    if a.get("payment_status") in ("Unpaid", "Partial", "Paid"):
        where.append("r.payment_status=:ps"); params["ps"] = a["payment_status"]
    if a.get("q"):
        where.append("(c.full_name LIKE :q OR p.title LIKE :q)"); params["q"] = f"%{a['q'].strip()}%"
    if a.get("start"):
        where.append("r.start_date >= :s"); params["s"] = a["start"]
    if a.get("end"):
        where.append("r.start_date <= :e"); params["e"] = a["end"]
    sql = ("SELECT r.*, c.full_name AS tenant_name, p.title AS property_title, ag.full_name AS agent_name FROM rentals r "
           "JOIN customers c ON c.customer_id=r.tenant_id JOIN properties p ON p.property_id=r.property_id "
           f"JOIN agents ag ON ag.agent_id=r.agent_id WHERE {' AND '.join(where)} ORDER BY r.rental_id DESC")
    page = paginate(sql, params, page_number(), current_app.config["PER_PAGE"])
    columns = [col("#", "rental_id"), col("Property", "property_title", "link", ep="properties.detail", id="property_id"),
               col("Tenant", "tenant_name", "link", ep="customers.detail", id="tenant_id"), col("Agent", "agent_name"),
               col("Monthly rent", "monthly_rent", "money"), col("Start", "start_date", "date"), col("End", "end_date", "date"),
               col("Payment", "payment_status", "badge"), col("Status", "rental_status", "badge")]
    actions = dict(pk="rental_id", view="rentals.detail", edit="rentals.edit", delete="rentals.delete", can_edit=True,
                   can_delete=is_admin(),
                   extra=[dict(label="Record payment", ep="payments.new", id_arg="id", args={"type": "Rental"}, method="get",
                               icon="cash-coin", cls="outline-success", if_k="payment_status", if_v=["Unpaid", "Partial"]),
                          dict(label="Complete rental", ep="rentals.set_status", icon="flag", cls="outline-primary", if_k="rental_status",
                               if_v=["Active"], value="Completed", confirm="Complete this rental? The property becomes Available."),
                          dict(label="Cancel rental", ep="rentals.set_status", icon="x-circle", cls="outline-warning", if_k="rental_status",
                               if_v=["Active"], value="Cancelled", confirm="Cancel this rental? The property becomes Available.")])
    return render_template("rentals/list.html", title="Rentals", subtitle="Tenancies, rent and security deposits",
                           new_url=url_for("rentals.new"), new_label="New rental", page=page,
                           filters=[F("q", "Search", placeholder="Tenant or property", col=3),
                                    F("status", "Status", "select", options=[(s, s) for s in STATUSES], col=2),
                                    F("payment_status", "Payment", "select", options=[(s, s) for s in ("Unpaid", "Partial", "Paid")], col=2),
                                    F("start", "Started from", "date", col=2), F("end", "Started to", "date", col=2)],
                           columns=columns, actions=actions)


@bp.get("/<int:item_id>")
@role_required(*STAFF)
def detail(item_id):
    require_access("rentals", "rentals", "rental_id", item_id)
    db = get_db()
    r = db.execute("SELECT r.*, c.full_name AS tenant_name, p.title AS property_title, o.full_name AS owner_name, a.full_name AS agent_name "
                   "FROM rentals r JOIN customers c ON c.customer_id=r.tenant_id JOIN properties p ON p.property_id=r.property_id "
                   "JOIN owners o ON o.owner_id=r.owner_id JOIN agents a ON a.agent_id=r.agent_id WHERE r.rental_id=?", (item_id,)).fetchone()
    com = db.execute("SELECT * FROM commissions WHERE transaction_type='Rental' AND transaction_id=?", (item_id,)).fetchone()
    due, paid, remaining = tx.balance(db, "Rental", item_id)
    months = tx.rental_months(r["start_date"], r["end_date"])
    fields = [("Property", r["property_title"], "link", url_for("properties.detail", item_id=r["property_id"])),
              ("Tenant", r["tenant_name"], "link", url_for("customers.detail", item_id=r["tenant_id"])),
              ("Owner (landlord)", r["owner_name"], "link", url_for("owners.detail", item_id=r["owner_id"])),
              ("Agent", r["agent_name"]), ("Term", f"{r['start_date']} → {r['end_date']} ({months} months)"),
              ("Monthly rent", r["monthly_rent"], "money"), ("Security deposit", r["security_deposit"], "money"),
              ("Total due (deposit + rent)", due, "money"), ("Rental status", r["rental_status"], "badge"),
              ("Payment status", r["payment_status"], "badge"),
              ("Agent commission", f"{com['commission_amount']:,.2f} ({com['commission_rate']}%) — {com['status']}" if com else "—"),
              ("Agreement details", r["agreement_details"])]
    return render_template("rentals/detail.html", title=f"Rental #{item_id}", fields=fields, payments=payments_for("Rental", item_id),
                           balance=(due, paid, remaining), pay_url=url_for("payments.new", type="Rental", id=item_id),
                           back_url=url_for("rentals.index"), can_pay=r["rental_status"] != "Cancelled", rental=r)


def _fields():
    cust_clause, cp = scope("customers", "c")
    prop_clause, pp = scope("properties", "p")
    props = [(r["property_id"], f"{r['title']} — {r['location']} ({r['status']})", r["price"]) for r in query_all(
        f"SELECT p.* FROM properties p WHERE p.category='For Rent' AND p.status IN ('Available','Reserved') AND {prop_clause} ORDER BY p.title", pp)]
    return [F("property_id", "Property (for rent)", "select", options=props, required=True, fill="monthly_rent"),
            F("tenant_id", "Tenant", "select", required=True, options=options(
                f"SELECT c.customer_id, c.full_name FROM customers c WHERE {cust_clause} ORDER BY c.full_name", cp)),
            *([F("agent_id", "Agent", "select", required=True, options=options("SELECT agent_id, full_name FROM agents WHERE status='Active' ORDER BY full_name"))] if not is_agent() else []),
            F("monthly_rent", "Monthly rent", "number", min="0.01", step="0.01", required=True, col=3),
            F("security_deposit", "Security deposit", "number", min="0", step="0.01", col=3),
            F("start_date", "Start date", "date", required=True, col=3), F("end_date", "End date", "date", required=True, col=3),
            F("initial_payment", "Initial payment (optional)", "number", min="0", step="0.01", col=3),
            F("payment_method", "Payment method", "select", options=[(m, m) for m in METHODS], col=3),
            F("agreement_details", "Agreement details", "textarea", rows=3, col=12)]


@bp.route("/new", methods=["GET", "POST"])
@role_required(*STAFF)
def new():
    db = get_db()
    if request.method == "POST":
        v = FormValidator(request.form)
        v.foreign_key(db, "property_id", "Property", "properties", "property_id")
        v.foreign_key(db, "tenant_id", "Tenant", "customers", "customer_id")
        v.number("monthly_rent", "Monthly rent", minimum=0.01)
        v.number("security_deposit", "Security deposit", required=False, minimum=0, default=0.0)
        v.date("start_date", "Start date"); v.date("end_date", "End date")
        v.number("initial_payment", "Initial payment", required=False, minimum=0, default=0.0)
        v.choice("payment_method", "Payment method", METHODS, default="Cash")
        v.text("agreement_details", "Agreement details", required=False, max_len=2000)
        if is_agent():
            v.values["agent_id"] = current_agent_id()
        else:
            v.foreign_key(db, "agent_id", "Agent", "agents", "agent_id")
        if v.ok and v.values["end_date"] <= v.values["start_date"]:
            v.errors.append("The end date must be after the start date.")
        if v.ok:
            d = v.values
            try:
                if is_agent():
                    require_access("properties", "properties", "property_id", d["property_id"])
                    require_access("customers", "customers", "customer_id", d["tenant_id"])
                rid = tx.create_rental(db, d["property_id"], d["tenant_id"], d["agent_id"], d["monthly_rent"], d["security_deposit"],
                                       d["start_date"], d["end_date"], d["agreement_details"], d["initial_payment"], d["payment_method"])
                db.commit()
                flash("Rental created. The property is now marked Rented and the agent commission was generated.", "success")
                return redirect(url_for("rentals.detail", item_id=rid))
            except (BusinessError, sqlite3.IntegrityError) as e:
                db.rollback()
                flash(str(e) if isinstance(e, BusinessError) else integrity_message(e), "danger")
        else:
            flash_errors(v.errors)
        values = request.form
    else:
        values = {"start_date": today(), "payment_method": "Cash", "security_deposit": 0, "initial_payment": 0,
                  "property_id": request.args.get("property_id", ""), "tenant_id": request.args.get("customer_id", "")}
        if values["property_id"].isdigit():
            pr = query_one("SELECT price FROM properties WHERE property_id=?", (values["property_id"],))
            values["monthly_rent"] = pr["price"] if pr else ""
    return render_template("rentals/form.html", title="New rental", fields=_fields(), values=values, cancel_url=url_for("rentals.index"))


@bp.route("/<int:item_id>/edit", methods=["GET", "POST"])
@role_required(*STAFF)
def edit(item_id):
    """Active rentals can be extended / re-worded; financial terms are fixed at signing."""
    require_access("rentals", "rentals", "rental_id", item_id)
    db = get_db()
    r = db.execute("SELECT * FROM rentals WHERE rental_id=?", (item_id,)).fetchone()
    if r["rental_status"] != "Active":
        flash("Only active rentals can be edited.", "warning")
        return redirect(url_for("rentals.detail", item_id=item_id))
    if request.method == "POST":
        v = FormValidator(request.form)
        v.date("end_date", "End date")
        v.text("agreement_details", "Agreement details", required=False, max_len=2000)
        if v.ok:
            try:
                tx.update_rental(db, item_id, v.values["end_date"], v.values["agreement_details"])
                db.commit()
                flash("Rental updated.", "success")
                return redirect(url_for("rentals.detail", item_id=item_id))
            except BusinessError as e:
                db.rollback()
                flash(str(e), "danger")
        else:
            flash_errors(v.errors)
    fields = [F("end_date", "End date", "date", required=True, col=4),
              F("agreement_details", "Agreement details", "textarea", rows=4, col=12)]
    return render_template("rentals/form.html", title=f"Edit rental #{item_id}", fields=fields, values=request.form or dict(r),
                           cancel_url=url_for("rentals.detail", item_id=item_id))


@bp.post("/<int:item_id>/status")
@role_required(*STAFF)
def set_status(item_id):
    require_access("rentals", "rentals", "rental_id", item_id)
    new_status = request.form.get("value")
    if new_status not in ("Completed", "Cancelled"):
        abort(400)
    db = get_db()
    try:
        tx.set_rental_status(db, item_id, new_status)
        db.commit()
        flash(f"Rental {new_status.lower()}. The property is available again.", "success")
    except BusinessError as e:
        db.rollback()
        flash(str(e), "danger")
    return redirect(request.referrer or url_for("rentals.index"))


@bp.post("/<int:item_id>/delete")
@role_required("Admin")
def delete(item_id):
    db = get_db()
    try:
        tx.delete_rental(db, item_id)
        db.commit()
        flash("Rental deleted.", "info")
    except BusinessError as e:
        db.rollback()
        flash(str(e), "danger")
    return redirect(url_for("rentals.index"))
