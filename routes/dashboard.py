"""Admin / Agent dashboard: KPI cards, recent activity and Plotly charts."""
from flask import Blueprint, redirect, render_template, url_for

from database import get_db
from services import report_service
from utils.decorators import login_required
from utils.helpers import current_agent_id, scope, today
from flask import g

bp = Blueprint("dashboard", __name__)


@bp.get("/dashboard")
@login_required
def index():
    if g.user["role"] == "Customer":
        return redirect(url_for("portal.index"))
    db, aid = get_db(), current_agent_id()

    def recent(kind, alias, sql, extra="", params=None):
        clause, p = scope(kind, alias)
        return db.execute(sql.format(w=clause + extra), {**p, **(params or {})}).fetchall()

    visits = recent("visits", "v",
                    "SELECT v.*, c.full_name AS customer_name, p.title AS property_title FROM visits v JOIN customers c ON c.customer_id=v.customer_id "
                    "JOIN properties p ON p.property_id=v.property_id WHERE {w} ORDER BY v.visit_date, v.visit_time LIMIT 6",
                    " AND v.status='Scheduled' AND v.visit_date >= :today", {"today": today()})
    bookings = recent("bookings", "b",
                      "SELECT b.*, c.full_name AS customer_name, p.title AS property_title FROM bookings b JOIN customers c ON c.customer_id=b.customer_id "
                      "JOIN properties p ON p.property_id=b.property_id WHERE {w} ORDER BY b.booking_id DESC LIMIT 5")
    sales = recent("sales", "s",
                   "SELECT s.*, c.full_name AS customer_name, p.title AS property_title FROM sales s JOIN customers c ON c.customer_id=s.buyer_id "
                   "JOIN properties p ON p.property_id=s.property_id WHERE {w} ORDER BY s.sale_id DESC LIMIT 5")
    rentals = recent("rentals", "r",
                     "SELECT r.*, c.full_name AS customer_name, p.title AS property_title FROM rentals r JOIN customers c ON c.customer_id=r.tenant_id "
                     "JOIN properties p ON p.property_id=r.property_id WHERE {w} ORDER BY r.rental_id DESC LIMIT 5")
    new_inquiries = recent("inquiries", "i", "SELECT COUNT(*) AS n FROM inquiries i WHERE {w}", " AND i.status='New'")[0]["n"]
    return render_template("dashboard.html", k=report_service.kpis(aid), charts=report_service.dashboard_charts(aid),
                           visits=visits, bookings=bookings, sales=sales, rentals=rentals, new_inquiries=new_inquiries)
