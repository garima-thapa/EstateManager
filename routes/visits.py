"""Property visit scheduling with double-booking protection."""
import sqlite3
from datetime import date

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, url_for

from database import get_db, paginate
from utils.decorators import role_required
from utils.helpers import (F, col, current_agent_id, flash_errors, integrity_message, is_admin, is_agent, options,
                           page_number, require_access, scope, today)
from utils.validators import BusinessError, FormValidator

bp = Blueprint("visits", __name__, url_prefix="/visits")
STAFF = ("Admin", "Agent")
STATUSES = ["Scheduled", "Completed", "Cancelled"]


def check_conflicts(db, agent_id, property_id, visit_date, visit_time, exclude=None):
    """Raise BusinessError if the agent or the property already has a scheduled visit in that slot."""
    for who, column, value in (("agent", "agent_id", agent_id), ("property", "property_id", property_id)):
        row = db.execute(
            f"SELECT visit_id FROM visits WHERE {column}=? AND visit_date=? AND visit_time=? AND status='Scheduled' AND visit_id<>?",
            (value, visit_date, visit_time, exclude or 0)).fetchone()
        if row:
            raise BusinessError(f"Double booking: this {who} already has a visit scheduled on {visit_date} at {visit_time}.")


def _fields():
    cust_clause, cp = scope("customers", "c")
    return [
        F("customer_id", "Customer", "select", required=True, options=options(
            f"SELECT c.customer_id, c.full_name FROM customers c WHERE {cust_clause} ORDER BY c.full_name", cp)),
        F("property_id", "Property", "select", required=True, options=options(
            "SELECT p.property_id, p.title || ' — ' || p.location FROM properties p WHERE p.status IN ('Available','Reserved') "
            + ("AND p.agent_id=:aid " if is_agent() else "") + "ORDER BY p.title", {"aid": current_agent_id()} if is_agent() else {})),
        *([F("agent_id", "Agent", "select", required=True, options=options("SELECT agent_id, full_name FROM agents WHERE status='Active' ORDER BY full_name"))] if not is_agent() else []),
        F("visit_date", "Date", "date", required=True, col=3), F("visit_time", "Time", "time", required=True, col=3),
        F("status", "Status", "select", options=[(s, s) for s in STATUSES], required=True, col=3),
        F("notes", "Notes", "textarea", rows=3, col=12)]


@bp.get("/")
@role_required(*STAFF)
def index():
    clause, params = scope("visits", "v")
    where, a = [clause], request.args
    if a.get("status") in STATUSES:
        where.append("v.status=:st"); params["st"] = a["status"]
    if a.get("start"):
        where.append("v.visit_date >= :s"); params["s"] = a["start"]
    if a.get("end"):
        where.append("v.visit_date <= :e"); params["e"] = a["end"]
    if a.get("agent_id", "").isdigit() and not is_agent():
        where.append("v.agent_id=:ag"); params["ag"] = int(a["agent_id"])
    if a.get("q"):
        where.append("(c.full_name LIKE :q OR p.title LIKE :q)"); params["q"] = f"%{a['q'].strip()}%"
    sql = ("SELECT v.*, c.full_name AS customer_name, p.title AS property_title, ag.full_name AS agent_name FROM visits v "
           "JOIN customers c ON c.customer_id=v.customer_id JOIN properties p ON p.property_id=v.property_id "
           f"JOIN agents ag ON ag.agent_id=v.agent_id WHERE {' AND '.join(where)} ORDER BY v.visit_date DESC, v.visit_time DESC")
    page = paginate(sql, params, page_number(), current_app.config["PER_PAGE"])
    filters = [F("q", "Search", placeholder="Customer or property", col=3), F("status", "Status", "select", options=[(s, s) for s in STATUSES], col=2),
               F("start", "From", "date", col=2), F("end", "To", "date", col=2)]
    if not is_agent():
        filters.append(F("agent_id", "Agent", "select", options=options("SELECT agent_id, full_name FROM agents ORDER BY full_name"), col=3))
    columns = [col("Date", "visit_date", "date"), col("Time", "visit_time"),
               col("Customer", "customer_name", "link", ep="customers.detail", id="customer_id"),
               col("Property", "property_title", "link", ep="properties.detail", id="property_id"),
               col("Agent", "agent_name"), col("Status", "status", "badge")]
    actions = dict(pk="visit_id", edit="visits.edit", delete="visits.delete", can_edit=True, can_delete=is_admin(),
                   extra=[dict(label="Mark completed", ep="visits.set_status", icon="check2-circle", cls="outline-success", if_k="status", if_v=["Scheduled"], value="Completed"),
                          dict(label="Cancel visit", ep="visits.set_status", icon="x-circle", cls="outline-warning", if_k="status", if_v=["Scheduled"], value="Cancelled", confirm="Cancel this visit?")])
    return render_template("visits/list.html", title="Visits", subtitle="Scheduled, completed and cancelled property viewings",
                           new_url=url_for("visits.new"), new_label="Schedule visit", page=page, filters=filters,
                           columns=columns, actions=actions)


def _form(item_id=None):
    db = get_db()
    existing = None
    if item_id:
        require_access("visits", "visits", "visit_id", item_id)
        existing = db.execute("SELECT * FROM visits WHERE visit_id=?", (item_id,)).fetchone()
    if request.method == "POST":
        v = FormValidator(request.form)
        v.foreign_key(db, "customer_id", "Customer", "customers", "customer_id")
        v.foreign_key(db, "property_id", "Property", "properties", "property_id")
        v.date("visit_date", "Visit date"); v.time("visit_time", "Visit time")
        v.choice("status", "Status", STATUSES, default="Scheduled")
        v.text("notes", "Notes", required=False, max_len=500)
        if is_agent():
            v.values["agent_id"] = current_agent_id()
        else:
            v.foreign_key(db, "agent_id", "Agent", "agents", "agent_id")
        d = v.values
        try:
            if v.ok:
                if is_agent():  # agents may only schedule customers/properties within their own scope
                    require_access("customers", "customers", "customer_id", d["customer_id"])
                    require_access("properties", "properties", "property_id", d["property_id"])
                if not existing and d["status"] == "Scheduled" and d["visit_date"] < today():
                    raise BusinessError("A new visit cannot be scheduled in the past.")
                if d["status"] == "Scheduled":
                    check_conflicts(db, d["agent_id"], d["property_id"], d["visit_date"], d["visit_time"], item_id)
                cols = ("customer_id", "property_id", "agent_id", "visit_date", "visit_time", "status", "notes")
                if existing:
                    db.execute(f"UPDATE visits SET {', '.join(c + '=?' for c in cols)} WHERE visit_id=?", [d[c] for c in cols] + [item_id])
                else:
                    db.execute(f"INSERT INTO visits ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", [d[c] for c in cols])
                db.commit()
                flash("Visit saved.", "success")
                return redirect(url_for("visits.index"))
            flash_errors(v.errors)
        except BusinessError as e:
            db.rollback(); flash(str(e), "danger")
        except sqlite3.IntegrityError as e:
            db.rollback(); flash(integrity_message(e), "danger")
        values = request.form
    else:
        values = dict(existing) if existing else {"status": "Scheduled", "visit_date": today(), "visit_time": "10:00",
                                                  "customer_id": request.args.get("customer_id", ""), "property_id": request.args.get("property_id", "")}
    return render_template("visits/form.html", title="Edit visit" if item_id else "Schedule a visit", fields=_fields(),
                           values=values, cancel_url=url_for("visits.index"))


@bp.route("/new", methods=["GET", "POST"])
@role_required(*STAFF)
def new():
    return _form()


@bp.route("/<int:item_id>/edit", methods=["GET", "POST"])
@role_required(*STAFF)
def edit(item_id):
    return _form(item_id)


@bp.post("/<int:item_id>/status")
@role_required(*STAFF)
def set_status(item_id):
    require_access("visits", "visits", "visit_id", item_id)
    new_status = request.form.get("value")
    if new_status not in STATUSES:
        abort(400)
    db = get_db()
    v = db.execute("SELECT * FROM visits WHERE visit_id=?", (item_id,)).fetchone()
    try:
        if new_status == "Scheduled":
            check_conflicts(db, v["agent_id"], v["property_id"], v["visit_date"], v["visit_time"], item_id)
        db.execute("UPDATE visits SET status=? WHERE visit_id=?", (new_status, item_id))
        db.commit()
        flash(f"Visit marked as {new_status.lower()}.", "success")
    except (BusinessError, sqlite3.IntegrityError) as e:
        db.rollback(); flash(str(e), "danger")
    return redirect(request.referrer or url_for("visits.index"))


@bp.post("/<int:item_id>/delete")
@role_required("Admin")
def delete(item_id):
    db = get_db()
    db.execute("DELETE FROM visits WHERE visit_id=?", (item_id,))
    db.commit()
    flash("Visit deleted.", "info")
    return redirect(url_for("visits.index"))
