"""Admin user management: approval queue, suspension and password reset."""
import secrets
import sqlite3

from flask import Blueprint, flash, g, redirect, render_template, request, url_for
from werkzeug.security import generate_password_hash

from database import get_db, query_all
from utils.decorators import role_required

bp = Blueprint("users", __name__, url_prefix="/users")
DEFAULT_COMMISSION = 2.0


@bp.get("/")
@role_required("Admin")
def index():
    pending = query_all("SELECT * FROM users WHERE status='Pending' ORDER BY created_at")
    users = query_all(
        "SELECT u.*, a.full_name AS agent_name, c.full_name AS customer_name FROM users u "
        "LEFT JOIN agents a ON a.agent_id=u.linked_agent_id LEFT JOIN customers c ON c.customer_id=u.linked_customer_id "
        "WHERE u.status <> 'Pending' ORDER BY u.role, u.username")
    reset_requests = query_all(
        "SELECT r.request_id, r.requested_at, u.username, u.full_name, u.role, u.email FROM password_requests r "
        "JOIN users u ON u.user_id = r.user_id WHERE r.status='Open' ORDER BY r.requested_at")
    return render_template("users/index.html", pending=pending, users=users, reset_requests=reset_requests)


def _get_user(user_id):
    return get_db().execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()


@bp.post("/<int:item_id>/approve")
@role_required("Admin")
def approve(item_id):
    db, u = get_db(), _get_user(item_id)
    if not u or u["status"] != "Pending":
        flash("That registration is no longer pending.", "warning")
        return redirect(url_for("users.index"))
    try:
        agent_id = customer_id = None
        if u["role"] == "Customer":
            existing = db.execute("SELECT customer_id FROM customers WHERE email=?", (u["email"],)).fetchone()
            if existing:  # a profile created earlier by staff: link instead of duplicating
                customer_id = existing["customer_id"]
            else:
                customer_id = db.execute(
                    "INSERT INTO customers (full_name, phone, email, customer_type) VALUES (?,?,?, 'Buyer')",
                    (u["full_name"], u["phone"] or "n/a", u["email"])).lastrowid
        elif u["role"] == "Agent":
            agent_id = db.execute(
                "INSERT INTO agents (full_name, phone, email, license_no, commission_rate) VALUES (?,?,?,?,?)",
                (u["full_name"], u["phone"] or "n/a", u["email"], u["license_no"] or f"AUTO-{u['user_id']}",
                 DEFAULT_COMMISSION)).lastrowid
        db.execute("UPDATE users SET status='Active', linked_agent_id=?, linked_customer_id=?, approved_by=? WHERE user_id=?",
                   (agent_id, customer_id, g.user["user_id"], item_id))
        db.commit()
        flash(f"{u['full_name']} approved as {u['role']}.", "success")
    except sqlite3.IntegrityError:
        db.rollback()
        flash("Could not create the profile: the email or license number already exists in the agents list.", "danger")
    return redirect(url_for("users.index"))


@bp.post("/<int:item_id>/reject")
@role_required("Admin")
def reject(item_id):
    db = get_db()
    db.execute("UPDATE users SET status='Rejected', approved_by=? WHERE user_id=? AND status='Pending'",
               (g.user["user_id"], item_id))
    db.commit()
    flash("Registration rejected.", "info")
    return redirect(url_for("users.index"))


@bp.post("/<int:item_id>/status")
@role_required("Admin")
def set_status(item_id):
    new = request.form.get("status")
    u = _get_user(item_id)
    if not u or new not in ("Active", "Suspended"):
        flash("Invalid request.", "danger")
    elif u["user_id"] == g.user["user_id"]:
        flash("You cannot suspend your own account.", "danger")
    elif u["status"] not in ("Active", "Suspended"):
        flash("Only approved accounts can be suspended or reactivated.", "warning")
    else:
        db = get_db()
        db.execute("UPDATE users SET status=? WHERE user_id=?", (new, item_id))
        db.commit()
        flash(f"{u['username']} is now {new.lower()}.", "success")
    return redirect(url_for("users.index"))


@bp.post("/<int:item_id>/reset-password")
@role_required("Admin")
def reset_password(item_id):
    u = _get_user(item_id)
    if not u:
        flash("User not found.", "danger")
    else:
        temp = secrets.token_urlsafe(9)
        db = get_db()
        db.execute("UPDATE users SET password_hash=?, must_change_password=1 WHERE user_id=?",
                   (generate_password_hash(temp), item_id))
        db.commit()
        db.execute("UPDATE password_requests SET status='Done' WHERE user_id=? AND status='Open'", (item_id,))
        db.commit()
        flash(f"Temporary password for {u['username']}: {temp}  (shown once; they must change it at next sign-in)", "warning")
        _mail_temp(u["username"], temp)
    return redirect(url_for("users.index"))


@bp.post("/requests/<int:item_id>/resolve")
@role_required("Admin")
def resolve_request(item_id):
    """Answer a 'forgot password' request: issue a one-time temporary password."""
    db = get_db()
    req = db.execute("SELECT r.*, u.username FROM password_requests r JOIN users u ON u.user_id=r.user_id "
                     "WHERE r.request_id=? AND r.status='Open'", (item_id,)).fetchone()
    if not req:
        flash("That request is no longer open.", "warning")
    else:
        temp = secrets.token_urlsafe(9)
        db.execute("UPDATE users SET password_hash=?, must_change_password=1 WHERE user_id=?", (generate_password_hash(temp), req["user_id"]))
        db.execute("UPDATE password_requests SET status='Done' WHERE request_id=?", (item_id,))
        db.commit()
        flash(f"Temporary password for {req['username']}: {temp}  (give it to the user; they must change it at next sign-in)", "warning")
        _mail_temp(req["username"], temp)
    return redirect(url_for("users.index"))


@bp.post("/requests/<int:item_id>/dismiss")
@role_required("Admin")
def dismiss_request(item_id):
    db = get_db()
    db.execute("UPDATE password_requests SET status='Done' WHERE request_id=?", (item_id,))
    db.commit()
    flash("Request dismissed.", "info")
    return redirect(url_for("users.index"))


def _mail_temp(username, temp):
    from database import get_db
    from utils.mailer import send_temp_password
    row = get_db().execute("SELECT email FROM users WHERE username=?", (username,)).fetchone()
    try:
        send_temp_password(row["email"], temp)
        flash("The temporary password was also emailed to " + row["email"], "success")
    except Exception as error:
        print("Email error:", error)
        flash("Email could not be sent. Give the password to the user yourself.", "danger")
