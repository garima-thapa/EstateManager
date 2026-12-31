"""Agent management (Admin) and agent profile / performance (Admin or the agent themself)."""
import sqlite3

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, url_for
from werkzeug.security import generate_password_hash

from database import get_db, paginate
from services import commission_service
from utils.decorators import role_required
from utils.helpers import F, col, flash_errors, integrity_message, is_admin, is_agent, page_number, save_row
from utils.validators import USERNAME_RE, FormValidator, validate_password

bp = Blueprint("agents", __name__, url_prefix="/agents")
COLUMNS = ("full_name", "phone", "email", "address", "license_no", "joining_date", "status", "commission_rate")


def validate_agent(data):
    v = FormValidator(data)
    v.text("full_name", "Full name", max_len=100)
    v.phone("phone", "Phone")
    v.email("email", "Email")
    v.text("address", "Address", required=False)
    v.text("license_no", "License / employee ID", max_len=50)
    v.date("joining_date", "Joining date")
    v.choice("status", "Status", ("Active", "Inactive"), default="Active")
    v.number("commission_rate", "Commission rate (%)", minimum=0, maximum=100)
    return v


def _fields(creating):
    f = [F("full_name", "Full name", required=True), F("license_no", "License / employee ID", required=True),
         F("phone", "Phone", "tel", required=True), F("email", "Email", "email", required=True),
         F("joining_date", "Joining date", "date", required=True, col=4),
         F("commission_rate", "Commission rate (%)", "number", step="0.01", min="0", max="100", required=True, col=4),
         F("status", "Status", "select", options=[("Active", "Active"), ("Inactive", "Inactive")], required=True, col=4),
         F("address", "Address", col=12)]
    if creating:
        f += [F("username", "Login username (optional)", col=6, help="Leave empty to create the agent profile without a login."),
              F("temp_password", "Temporary password", "password", col=6, help="The agent must change it at first sign-in.")]
    return f


@bp.get("/")
@role_required("Admin")
def index():
    where, params = ["1=1"], {}
    if request.args.get("q"):
        where.append("(a.full_name LIKE :q OR a.email LIKE :q OR a.phone LIKE :q OR a.license_no LIKE :q)")
        params["q"] = f"%{request.args['q'].strip()}%"
    if request.args.get("status") in ("Active", "Inactive"):
        where.append("a.status=:st")
        params["st"] = request.args["status"]
    sql = ("SELECT a.*, (SELECT COUNT(*) FROM properties p WHERE p.agent_id=a.agent_id) AS properties, "
           "(SELECT COUNT(*) FROM sales s WHERE s.agent_id=a.agent_id AND s.sale_status='Completed') + "
           "(SELECT COUNT(*) FROM rentals r WHERE r.agent_id=a.agent_id AND r.rental_status<>'Cancelled') AS deals "
           f"FROM agents a WHERE {' AND '.join(where)} ORDER BY a.full_name")
    page = paginate(sql, params, page_number(), current_app.config["PER_PAGE"])
    columns = [col("Name", "full_name", "link", ep="agents.detail", id="agent_id"), col("License", "license_no"),
               col("Phone", "phone"), col("Email", "email"), col("Commission", "commission_rate", "percent"),
               col("Properties", "properties", "number"), col("Deals", "deals", "number"), col("Status", "status", "badge")]
    return render_template("agents/list.html", title="Agents", subtitle="Team, commission rates and performance",
                           new_url=url_for("agents.new"), new_label="Add agent", page=page,
                           filters=[F("q", "Search", col=4), F("status", "Status", "select", options=[("Active", "Active"), ("Inactive", "Inactive")], col=2)],
                           columns=columns,
                           actions=dict(pk="agent_id", view="agents.detail", edit="agents.edit", delete="agents.delete",
                                        can_edit=True, can_delete=True))


@bp.get("/<int:item_id>")
@role_required("Admin", "Agent")
def detail(item_id):
    if is_agent() and g.user["linked_agent_id"] != item_id:
        abort(403)
    db = get_db()
    a = db.execute("SELECT * FROM agents WHERE agent_id=?", (item_id,)).fetchone()
    if not a:
        abort(404)
    q = lambda sql: db.execute(sql, {"aid": item_id}).fetchall()
    metrics = db.execute(
        "SELECT (SELECT COUNT(*) FROM properties WHERE agent_id=:aid) AS properties, "
        "(SELECT COUNT(*) FROM sales WHERE agent_id=:aid AND sale_status='Completed') AS sales, "
        "(SELECT COALESCE(SUM(sale_price),0) FROM sales WHERE agent_id=:aid AND sale_status='Completed') AS sales_value, "
        "(SELECT COUNT(*) FROM rentals WHERE agent_id=:aid AND rental_status<>'Cancelled') AS rentals, "
        "(SELECT COUNT(*) FROM visits WHERE agent_id=:aid AND status='Completed') AS visits_done, "
        "(SELECT COUNT(*) FROM visits WHERE agent_id=:aid AND status='Scheduled') AS visits_open", {"aid": item_id}).fetchone()
    return render_template(
        "agents/detail.html", a=a, m=metrics,
        properties=q("SELECT * FROM properties WHERE agent_id=:aid ORDER BY property_id DESC LIMIT 15"),
        customers=q("SELECT DISTINCT c.customer_id, c.full_name, c.phone, c.customer_type FROM customers c WHERE c.agent_id=:aid OR c.customer_id IN "
                    "(SELECT customer_id FROM visits WHERE agent_id=:aid UNION SELECT customer_id FROM bookings WHERE agent_id=:aid "
                    "UNION SELECT buyer_id FROM sales WHERE agent_id=:aid UNION SELECT tenant_id FROM rentals WHERE agent_id=:aid) "
                    "ORDER BY c.full_name LIMIT 15"),
        visits=q("SELECT v.*, p.title, c.full_name AS customer_name FROM visits v JOIN properties p ON p.property_id=v.property_id "
                 "JOIN customers c ON c.customer_id=v.customer_id WHERE v.agent_id=:aid ORDER BY v.visit_date DESC LIMIT 10"),
        sales=q("SELECT s.*, p.title FROM sales s JOIN properties p ON p.property_id=s.property_id WHERE s.agent_id=:aid ORDER BY s.sale_date DESC LIMIT 10"),
        rentals=q("SELECT r.*, p.title FROM rentals r JOIN properties p ON p.property_id=r.property_id WHERE r.agent_id=:aid ORDER BY r.start_date DESC LIMIT 10"),
        commissions=q("SELECT * FROM commissions WHERE agent_id=:aid ORDER BY created_date DESC LIMIT 10"),
        totals=commission_service.agent_totals(db, item_id))


def _form(item_id=None):
    db = get_db()
    existing = db.execute("SELECT * FROM agents WHERE agent_id=?", (item_id,)).fetchone() if item_id else None
    if item_id and not existing:
        abort(404)
    if request.method == "POST":
        v = validate_agent(request.form)
        username = (request.form.get("username") or "").strip()
        temp = request.form.get("temp_password", "")
        if not item_id and (username or temp):
            if not USERNAME_RE.match(username):
                v.errors.append("Username must be 3-30 characters: letters, numbers, dot, dash or underscore.")
            err = validate_password(temp)
            if err:
                v.errors.append(err.replace("Password", "Temporary password"))
        if v.ok:
            try:
                aid = save_row(db, "agents", COLUMNS, v.values, "agent_id", item_id)
                if not item_id and username:
                    db.execute(
                        "INSERT INTO users (username, email, full_name, phone, license_no, password_hash, role, status, "
                        "must_change_password, linked_agent_id, approved_by) VALUES (?,?,?,?,?,?, 'Agent','Active',1,?,?)",
                        (username, v.values["email"], v.values["full_name"], v.values["phone"], v.values["license_no"],
                         generate_password_hash(temp), aid, g.user["user_id"]))
                if item_id and v.values["status"] == "Inactive":  # deactivated agents lose their login
                    db.execute("UPDATE users SET status='Suspended' WHERE linked_agent_id=? AND status='Active'", (aid,))
                db.commit()
                flash("Agent saved." + (" Login created; the agent must change the temporary password at first sign-in." if username and not item_id else ""), "success")
                return redirect(url_for("agents.detail", item_id=aid))
            except sqlite3.IntegrityError as e:
                db.rollback()
                flash(integrity_message(e), "danger")
        else:
            flash_errors(v.errors)
        values = request.form
    else:
        values = dict(existing) if existing else {"status": "Active", "commission_rate": 2.0, "joining_date": __import__("datetime").date.today().isoformat()}
    return render_template("agents/form.html", title="Edit agent" if item_id else "New agent",
                           fields=_fields(not item_id), values=values, cancel_url=url_for("agents.index"))


@bp.route("/new", methods=["GET", "POST"])
@role_required("Admin")
def new():
    return _form()


@bp.route("/<int:item_id>/edit", methods=["GET", "POST"])
@role_required("Admin")
def edit(item_id):
    return _form(item_id)


@bp.post("/<int:item_id>/delete")
@role_required("Admin")
def delete(item_id):
    db = get_db()
    try:
        db.execute("UPDATE users SET status='Suspended' WHERE linked_agent_id=?", (item_id,))
        db.execute("DELETE FROM agents WHERE agent_id=?", (item_id,))
        db.commit()
        flash("Agent deleted and their login suspended.", "success")
    except sqlite3.IntegrityError:
        db.rollback()
        flash("This agent has properties, deals or commissions. Reassign them or set the agent to Inactive instead.", "danger")
        return redirect(url_for("agents.detail", item_id=item_id))
    return redirect(url_for("agents.index"))
