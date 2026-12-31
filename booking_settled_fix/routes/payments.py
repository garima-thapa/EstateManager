"""Centralised payment ledger and receipts."""
import sqlite3

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, url_for

from database import get_db, paginate
from services import transaction_service as tx
from utils.decorators import role_required
from utils.helpers import (F, can_access, col, flash_errors, integrity_message, is_admin, page_number, require_access,
                           scope, today)
from utils.validators import BusinessError, FormValidator

bp = Blueprint("payments", __name__, url_prefix="/payments")
STAFF = ("Admin", "Agent")
METHODS = ["Cash", "Bank transfer", "Online payment", "Other"]
STATUSES = ["Completed", "Pending", "Failed"]
TYPES = {"Booking": ("bookings", "booking_id"), "Sale": ("sales", "sale_id"), "Rental": ("rentals", "rental_id")}


def open_transactions():
    """Bookings, sales and rentals that still have a balance, as (value, label, remaining) tuples."""
    db, out = get_db(), []
    queries = {
        "Booking": ("SELECT b.booking_id AS id, p.title, c.full_name AS who FROM bookings b JOIN properties p ON p.property_id=b.property_id "
                    "JOIN customers c ON c.customer_id=b.customer_id WHERE b.booking_status NOT IN ('Cancelled','Completed') AND b.booking_amount>0 AND {s}", "bookings", "b"),
        "Sale": ("SELECT s.sale_id AS id, p.title, c.full_name AS who FROM sales s JOIN properties p ON p.property_id=s.property_id "
                 "JOIN customers c ON c.customer_id=s.buyer_id WHERE s.sale_status='Completed' AND {s}", "sales", "s"),
        "Rental": ("SELECT r.rental_id AS id, p.title, c.full_name AS who FROM rentals r JOIN properties p ON p.property_id=r.property_id "
                   "JOIN customers c ON c.customer_id=r.tenant_id WHERE r.rental_status<>'Cancelled' AND {s}", "rentals", "r"),
    }
    for ttype, (sql, kind, alias) in queries.items():
        clause, params = scope(kind, alias)
        for r in db.execute(sql.format(s=clause) + " ORDER BY 1 DESC", params):
            _, _, remaining = tx.balance(db, ttype, r["id"])
            if remaining > tx.EPS:
                out.append((f"{ttype}:{r['id']}", f"{ttype} #{r['id']} · {r['title']} · {r['who']} (due {current_app.config['CURRENCY']}{remaining:,.2f})", remaining))
    return out


@bp.get("/")
@role_required(*STAFF)
def index():
    clause, params = scope("payments", "py")
    where, a = [clause], request.args
    if a.get("type") in TYPES:
        where.append("py.transaction_type=:t"); params["t"] = a["type"]
    if a.get("method") in METHODS:
        where.append("py.payment_method=:m"); params["m"] = a["method"]
    if a.get("status") in STATUSES:
        where.append("py.status=:st"); params["st"] = a["status"]
    if a.get("q"):
        where.append("(py.reference_no LIKE :q OR c.full_name LIKE :q OR p.title LIKE :q)"); params["q"] = f"%{a['q'].strip()}%"
    if a.get("start"):
        where.append("py.payment_date >= :s"); params["s"] = a["start"]
    if a.get("end"):
        where.append("py.payment_date <= :e"); params["e"] = a["end"]
    sql = ("SELECT py.*, c.full_name AS customer_name, p.title AS property_title, py.transaction_type || ' #' || py.transaction_id AS txn "
           "FROM payments py JOIN customers c ON c.customer_id=py.customer_id JOIN properties p ON p.property_id=py.property_id "
           f"WHERE {' AND '.join(where)} ORDER BY py.payment_date DESC, py.payment_id DESC")
    page = paginate(sql, params, page_number(), current_app.config["PER_PAGE"])
    columns = [col("Reference", "reference_no", "link", ep="payments.receipt", id="payment_id"), col("Date", "payment_date", "date"),
               col("Customer", "customer_name", "link", ep="customers.detail", id="customer_id"),
               col("Property", "property_title", "link", ep="properties.detail", id="property_id"), col("For", "txn"),
               col("Amount", "amount", "money"), col("Method", "payment_method"), col("Status", "status", "badge")]
    actions = dict(pk="payment_id", view="payments.receipt", edit="payments.edit", delete="payments.delete", can_edit=True, can_delete=is_admin())
    return render_template("payments/list.html", title="Payments", subtitle="Every payment across bookings, sales and rentals",
                           new_url=url_for("payments.new"), new_label="Record payment", page=page,
                           filters=[F("q", "Search", placeholder="Reference, customer, property", col=3),
                                    F("type", "Type", "select", options=[(t, t) for t in TYPES], col=2),
                                    F("method", "Method", "select", options=[(m, m) for m in METHODS], col=2),
                                    F("status", "Status", "select", options=[(s, s) for s in STATUSES], col=2),
                                    F("start", "From", "date", col=2), F("end", "To", "date", col=2)],
                           columns=columns, actions=actions)


@bp.route("/new", methods=["GET", "POST"])
@role_required(*STAFF)
def new():
    db = get_db()
    opts = open_transactions()
    if request.method == "POST":
        v = FormValidator(request.form)
        choice = v.choice("transaction", "Transaction", [o[0] for o in opts])
        amount = v.number("amount", "Amount", minimum=0.01)
        v.date("payment_date", "Payment date")
        v.choice("payment_method", "Payment method", METHODS)
        v.choice("status", "Status", STATUSES, default="Completed")
        v.text("remarks", "Remarks", required=False, max_len=300)
        if v.ok:
            ttype, tid = choice.split(":")
            try:
                if not can_access({"Booking": "bookings", "Sale": "sales", "Rental": "rentals"}[ttype], *TYPES[ttype], int(tid)):
                    abort(403)
                pid = tx.record_payment(db, ttype, int(tid), amount, v.values["payment_method"], v.values["payment_date"],
                                        v.values["status"], v.values["remarks"])
                db.commit()
                flash("Payment recorded.", "success")
                return redirect(url_for("payments.receipt", item_id=pid))
            except (BusinessError, sqlite3.IntegrityError) as e:
                db.rollback()
                flash(str(e) if isinstance(e, BusinessError) else integrity_message(e), "danger")
        else:
            flash_errors(v.errors)
        values = request.form
    else:
        pre = f"{request.args.get('type', '')}:{request.args.get('id', '')}"
        values = {"payment_date": today(), "status": "Completed", "payment_method": "Cash",
                  "transaction": pre if any(o[0] == pre for o in opts) else ""}
        match = next((o for o in opts if o[0] == pre), None)
        if match:
            values["amount"] = round(match[2], 2)
        elif request.args.get("type"):
            flash("That transaction has nothing left to pay (or it is cancelled).", "info")
    fields = [F("transaction", "Pay against", "select", options=opts, required=True, col=12),
              F("amount", "Amount", "number", min="0.01", step="0.01", required=True, col=3),
              F("payment_date", "Payment date", "date", required=True, col=3),
              F("payment_method", "Method", "select", options=[(m, m) for m in METHODS], required=True, col=3),
              F("status", "Status", "select", options=[(s, s) for s in STATUSES], required=True, col=3),
              F("remarks", "Remarks", col=12)]
    return render_template("payments/form.html", title="Record a payment", fields=fields, values=values,
                           cancel_url=url_for("payments.index"), hint="Payments cannot exceed the remaining balance. The booking, sale or rental payment status updates automatically.")


@bp.route("/<int:item_id>/edit", methods=["GET", "POST"])
@role_required(*STAFF)
def edit(item_id):
    require_access("payments", "payments", "payment_id", item_id)
    db = get_db()
    p = db.execute("SELECT * FROM payments WHERE payment_id=?", (item_id,)).fetchone()
    if request.method == "POST":
        v = FormValidator(request.form)
        v.date("payment_date", "Payment date")
        v.choice("payment_method", "Method", METHODS)
        v.choice("status", "Status", STATUSES)
        v.text("remarks", "Remarks", required=False, max_len=300)
        if v.ok:
            try:
                tx.update_payment(db, item_id, v.values["payment_date"], v.values["payment_method"], v.values["status"], v.values["remarks"])
                db.commit()
                flash("Payment updated.", "success")
                return redirect(url_for("payments.receipt", item_id=item_id))
            except BusinessError as e:
                db.rollback()
                flash(str(e), "danger")
        else:
            flash_errors(v.errors)
    fields = [F("reference_no", "Reference", readonly=True), F("amount", "Amount (fixed)", readonly=True),
              F("payment_date", "Payment date", "date", required=True), F("payment_method", "Method", "select", options=[(m, m) for m in METHODS], required=True),
              F("status", "Status", "select", options=[(s, s) for s in STATUSES], required=True), F("remarks", "Remarks")]
    return render_template("payments/form.html", title=f"Edit payment {p['reference_no']}", fields=fields,
                           values={**dict(p), **request.form.to_dict()}, cancel_url=url_for("payments.index"),
                           hint="The amount cannot be changed. To correct it, delete the payment (admin) and record a new one.")


@bp.get("/<int:item_id>/receipt")
@role_required(*STAFF)
def receipt(item_id):
    require_access("payments", "payments", "payment_id", item_id)
    return render_template("payments/receipt.html", **receipt_context(item_id), back_url=url_for("payments.index"))


def receipt_context(payment_id):
    db = get_db()
    p = db.execute("SELECT py.*, c.full_name AS customer_name, c.phone AS customer_phone, c.email AS customer_email, "
                   "pr.title AS property_title, pr.location AS property_location FROM payments py "
                   "JOIN customers c ON c.customer_id=py.customer_id JOIN properties pr ON pr.property_id=py.property_id "
                   "WHERE py.payment_id=?", (payment_id,)).fetchone()
    if not p:
        abort(404)
    due, paid, remaining = tx.balance(db, p["transaction_type"], p["transaction_id"])
    return {"p": p, "due": due, "paid": paid, "remaining": remaining}


@bp.post("/<int:item_id>/delete")
@role_required("Admin")
def delete(item_id):
    db = get_db()
    try:
        tx.delete_payment(db, item_id)
        db.commit()
        flash("Payment deleted and balances recalculated.", "info")
    except BusinessError as e:
        db.rollback()
        flash(str(e), "danger")
    return redirect(url_for("payments.index"))
