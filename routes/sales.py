"""Sales management. Business rules live in services.transaction_service."""
import sqlite3

from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for

from database import get_db, paginate, query_all, query_one
from services import transaction_service as tx
from utils.decorators import role_required
from utils.helpers import (F, col, current_agent_id, flash_errors, integrity_message, is_admin, is_agent, options,
                           page_number, payments_for, require_access, scope, today)
from utils.validators import BusinessError, FormValidator

bp = Blueprint("sales", __name__, url_prefix="/sales")
STAFF = ("Admin", "Agent")
METHODS = ["Cash", "Bank transfer", "Online payment", "Other"]


@bp.get("/")
@role_required(*STAFF)
def index():
    clause, params = scope("sales", "s")
    where, a = [clause], request.args
    if a.get("status") in ("Completed", "Cancelled"):
        where.append("s.sale_status=:st"); params["st"] = a["status"]
    if a.get("payment_status") in ("Unpaid", "Partial", "Paid"):
        where.append("s.payment_status=:ps"); params["ps"] = a["payment_status"]
    if a.get("q"):
        where.append("(c.full_name LIKE :q OR p.title LIKE :q)"); params["q"] = f"%{a['q'].strip()}%"
    if a.get("start"):
        where.append("s.sale_date >= :s"); params["s"] = a["start"]
    if a.get("end"):
        where.append("s.sale_date <= :e"); params["e"] = a["end"]
    sql = ("SELECT s.*, c.full_name AS buyer_name, p.title AS property_title, ag.full_name AS agent_name FROM sales s "
           "JOIN customers c ON c.customer_id=s.buyer_id JOIN properties p ON p.property_id=s.property_id "
           f"JOIN agents ag ON ag.agent_id=s.agent_id WHERE {' AND '.join(where)} ORDER BY s.sale_id DESC")
    page = paginate(sql, params, page_number(), current_app.config["PER_PAGE"])
    columns = [col("#", "sale_id"), col("Date", "sale_date", "date"),
               col("Property", "property_title", "link", ep="properties.detail", id="property_id"),
               col("Buyer", "buyer_name", "link", ep="customers.detail", id="buyer_id"), col("Agent", "agent_name"),
               col("Price", "sale_price", "money"), col("Paid", "amount_paid", "money"), col("Remaining", "remaining_amount", "money"),
               col("Payment", "payment_status", "badge"), col("Status", "sale_status", "badge")]
    actions = dict(pk="sale_id", view="sales.detail", can_delete=is_admin() , delete="sales.delete",
                   extra=[dict(label="Record payment", ep="payments.new", id_arg="id", args={"type": "Sale"}, method="get",
                               icon="cash-coin", cls="outline-success", if_k="payment_status", if_v=["Unpaid", "Partial"]),
                          dict(label="Cancel sale", ep="sales.cancel", icon="x-circle", cls="outline-warning",
                               if_k="sale_status", if_v=["Completed"], confirm="Cancel this sale? The property returns to Available.")])
    return render_template("sales/list.html", title="Sales", subtitle="Completed and cancelled property sales",
                           new_url=url_for("sales.new"), new_label="Record sale", page=page,
                           filters=[F("q", "Search", placeholder="Buyer or property", col=3),
                                    F("status", "Status", "select", options=[("Completed", "Completed"), ("Cancelled", "Cancelled")], col=2),
                                    F("payment_status", "Payment", "select", options=[(s, s) for s in ("Unpaid", "Partial", "Paid")], col=2),
                                    F("start", "From", "date", col=2), F("end", "To", "date", col=2)],
                           columns=columns, actions=actions)


@bp.get("/<int:item_id>")
@role_required(*STAFF)
def detail(item_id):
    require_access("sales", "sales", "sale_id", item_id)
    db = get_db()
    s = db.execute("SELECT s.*, c.full_name AS buyer_name, p.title AS property_title, o.full_name AS owner_name, a.full_name AS agent_name "
                   "FROM sales s JOIN customers c ON c.customer_id=s.buyer_id JOIN properties p ON p.property_id=s.property_id "
                   "JOIN owners o ON o.owner_id=s.owner_id JOIN agents a ON a.agent_id=s.agent_id WHERE s.sale_id=?", (item_id,)).fetchone()
    com = db.execute("SELECT * FROM commissions WHERE transaction_type='Sale' AND transaction_id=?", (item_id,)).fetchone()
    due, paid, remaining = tx.balance(db, "Sale", item_id)
    fields = [("Property", s["property_title"], "link", url_for("properties.detail", item_id=s["property_id"])),
              ("Buyer", s["buyer_name"], "link", url_for("customers.detail", item_id=s["buyer_id"])),
              ("Owner (seller)", s["owner_name"], "link", url_for("owners.detail", item_id=s["owner_id"])),
              ("Agent", s["agent_name"]), ("Sale date", s["sale_date"], "date"), ("Sale status", s["sale_status"], "badge"),
              ("Payment status", s["payment_status"], "badge"),
              ("Agent commission", f"{com['commission_amount']:,.2f} ({com['commission_rate']}%) — {com['status']}" if com else "—"),
              ("Notes", s["notes"])]
    return render_template("sales/detail.html", title=f"Sale #{item_id}", fields=fields, payments=payments_for("Sale", item_id),
                           balance=(due, paid, remaining), pay_url=url_for("payments.new", type="Sale", id=item_id),
                           back_url=url_for("sales.index"), can_pay=s["sale_status"] == "Completed", sale=s)


def _fields():
    cust_clause, cp = scope("customers", "c")
    prop_clause, pp = scope("properties", "p")
    props = [(r["property_id"], f"{r['title']} — {r['location']} ({r['status']})", r["price"]) for r in query_all(
        f"SELECT p.* FROM properties p WHERE p.category='For Sale' AND p.status IN ('Available','Reserved') AND {prop_clause} ORDER BY p.title", pp)]
    return [F("property_id", "Property (for sale)", "select", options=props, required=True, fill="sale_price"),
            F("buyer_id", "Buyer", "select", required=True, options=options(
                f"SELECT c.customer_id, c.full_name FROM customers c WHERE {cust_clause} ORDER BY c.full_name", cp)),
            *([F("agent_id", "Agent", "select", required=True, options=options("SELECT agent_id, full_name FROM agents WHERE status='Active' ORDER BY full_name"))] if not is_agent() else []),
            F("sale_date", "Sale date", "date", required=True, col=3),
            F("sale_price", "Sale price", "number", min="0.01", step="0.01", required=True, col=3),
            F("initial_payment", "Initial payment", "number", min="0", step="0.01", col=3),
            F("payment_method", "Payment method", "select", options=[(m, m) for m in METHODS], col=3),
            F("notes", "Notes", "textarea", rows=3, col=12)]


@bp.route("/new", methods=["GET", "POST"])
@role_required(*STAFF)
def new():
    db = get_db()
    if request.method == "POST":
        v = FormValidator(request.form)
        v.foreign_key(db, "property_id", "Property", "properties", "property_id")
        v.foreign_key(db, "buyer_id", "Buyer", "customers", "customer_id")
        v.date("sale_date", "Sale date")
        v.number("sale_price", "Sale price", minimum=0.01)
        v.number("initial_payment", "Initial payment", required=False, minimum=0, default=0.0)
        v.choice("payment_method", "Payment method", METHODS, default="Cash")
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
                    require_access("customers", "customers", "customer_id", d["buyer_id"])
                sid = tx.create_sale(db, d["property_id"], d["buyer_id"], d["agent_id"], d["sale_date"], d["sale_price"],
                                     d["initial_payment"], d["payment_method"], d["notes"])
                db.commit()
                flash("Sale recorded. The property is now marked Sold and the agent commission was generated.", "success")
                return redirect(url_for("sales.detail", item_id=sid))
            except (BusinessError, sqlite3.IntegrityError) as e:
                db.rollback()
                flash(str(e) if isinstance(e, BusinessError) else integrity_message(e), "danger")
        else:
            flash_errors(v.errors)
        values = request.form
    else:
        values = {"sale_date": today(), "payment_method": "Cash", "initial_payment": 0,
                  "property_id": request.args.get("property_id", ""), "buyer_id": request.args.get("customer_id", "")}
        if values["property_id"].isdigit():
            pr = query_one("SELECT price FROM properties WHERE property_id=?", (values["property_id"],))
            values["sale_price"] = pr["price"] if pr else ""
    return render_template("sales/form.html", title="Record a sale", fields=_fields(), values=values,
                           cancel_url=url_for("sales.index"))


@bp.route("/<int:item_id>/edit", methods=["GET", "POST"])
@role_required(*STAFF)
def edit(item_id):
    """Only the sale date and notes can change; money fields are driven by payments."""
    require_access("sales", "sales", "sale_id", item_id)
    db = get_db()
    s = db.execute("SELECT * FROM sales WHERE sale_id=?", (item_id,)).fetchone()
    if request.method == "POST":
        v = FormValidator(request.form)
        v.date("sale_date", "Sale date")
        v.text("notes", "Notes", required=False, max_len=500)
        if v.ok:
            db.execute("UPDATE sales SET sale_date=?, notes=? WHERE sale_id=?", (v.values["sale_date"], v.values["notes"], item_id))
            db.commit()
            flash("Sale updated.", "success")
            return redirect(url_for("sales.detail", item_id=item_id))
        flash_errors(v.errors)
    fields = [F("sale_date", "Sale date", "date", required=True, col=4), F("notes", "Notes", "textarea", rows=3, col=12)]
    return render_template("sales/form.html", title=f"Edit sale #{item_id}", fields=fields, values=request.form or dict(s),
                           cancel_url=url_for("sales.detail", item_id=item_id))


@bp.post("/<int:item_id>/cancel")
@role_required(*STAFF)
def cancel(item_id):
    require_access("sales", "sales", "sale_id", item_id)
    db = get_db()
    try:
        tx.cancel_sale(db, item_id)
        db.commit()
        flash("Sale cancelled. The property is available again; any payments received remain on the ledger and should be refunded separately.", "warning")
    except BusinessError as e:
        db.rollback()
        flash(str(e), "danger")
    return redirect(url_for("sales.detail", item_id=item_id))


@bp.post("/<int:item_id>/delete")
@role_required("Admin")
def delete(item_id):
    db = get_db()
    try:
        tx.delete_sale(db, item_id)
        db.commit()
        flash("Sale deleted.", "info")
    except BusinessError as e:
        db.rollback()
        flash(str(e), "danger")
    return redirect(url_for("sales.index"))
