"""Agent commissions: listing, totals by agent / month / transaction and payout (Admin)."""
from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for

from database import get_db, paginate
from services import commission_service
from utils.decorators import role_required
from utils.helpers import F, col, current_agent_id, is_admin, is_agent, options, page_number, require_access, scope
from utils.validators import BusinessError

bp = Blueprint("commissions", __name__, url_prefix="/commissions")


@bp.get("/")
@role_required("Admin", "Agent")
def index():
    db = get_db()
    clause, params = scope("commissions", "c")
    where, a = [clause], request.args
    if a.get("status") in ("Pending", "Paid"):
        where.append("c.status=:st"); params["st"] = a["status"]
    if a.get("type") in ("Sale", "Rental"):
        where.append("c.transaction_type=:t"); params["t"] = a["type"]
    if a.get("month"):
        where.append("substr(c.created_date,1,7)=:mo"); params["mo"] = a["month"][:7]
    if a.get("agent_id", "").isdigit() and not is_agent():
        where.append("c.agent_id=:ag"); params["ag"] = int(a["agent_id"])
    sql = ("SELECT c.*, ag.full_name AS agent_name, pr.title AS deal FROM commissions c JOIN agents ag ON ag.agent_id=c.agent_id "
           "LEFT JOIN sales s ON c.transaction_type='Sale' AND s.sale_id=c.transaction_id "
           "LEFT JOIN rentals r ON c.transaction_type='Rental' AND r.rental_id=c.transaction_id "
           "LEFT JOIN properties pr ON pr.property_id = COALESCE(s.property_id, r.property_id) "
           f"WHERE {' AND '.join(where)} ORDER BY c.created_date DESC, c.commission_id DESC")
    page = paginate(sql, params, page_number(), current_app.config["PER_PAGE"])
    tot = db.execute(f"SELECT COALESCE(SUM(c.commission_amount),0) total, COALESCE(SUM(CASE WHEN c.status='Paid' THEN c.commission_amount END),0) paid, "
                     f"COALESCE(SUM(CASE WHEN c.status='Pending' THEN c.commission_amount END),0) pending FROM commissions c WHERE {' AND '.join(where)}", params).fetchone()
    aid = current_agent_id()
    columns = [col("Date", "created_date", "date"), col("Agent", "agent_name"), col("Type", "transaction_type"), col("Deal", "deal"),
               col("Rate", "commission_rate", "percent"), col("Commission", "commission_amount", "money"),
               col("Status", "status", "badge"), col("Paid on", "paid_date", "date")]
    actions = dict(pk="commission_id", extra=[
        dict(label="Mark as paid", ep="commissions.set_status", icon="cash-stack", cls="outline-success", if_k="status", if_v=["Pending"],
             value="Paid", confirm="Mark this commission as paid?", show=is_admin()),
        dict(label="Revert to pending", ep="commissions.set_status", icon="arrow-counterclockwise", cls="outline-secondary",
             if_k="status", if_v=["Paid"], value="Pending", confirm="Revert this commission to pending?", show=is_admin())])
    filters = [F("status", "Status", "select", options=[("Pending", "Pending"), ("Paid", "Paid")], col=2),
               F("type", "Type", "select", options=[("Sale", "Sale"), ("Rental", "Rental")], col=2), F("month", "Month", "month", col=2)]
    if not is_agent():
        filters.append(F("agent_id", "Agent", "select", options=options("SELECT agent_id, full_name FROM agents ORDER BY full_name"), col=3))
    return render_template("commissions/list.html", title="Commissions", subtitle="Earned on every sale and rental",
                           page=page, filters=filters, columns=columns, actions=actions, totals=tot,
                           by_agent=commission_service.agent_totals(db, aid), by_month=commission_service.monthly_totals(db, aid))


@bp.post("/<int:item_id>/status")
@role_required("Admin")
def set_status(item_id):
    db = get_db()
    try:
        commission_service.set_commission_status(db, item_id, request.form.get("value"))
        db.commit()
        flash("Commission updated.", "success")
    except BusinessError as e:
        db.rollback()
        flash(str(e), "danger")
    return redirect(request.referrer or url_for("commissions.index"))
