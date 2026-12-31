"""Login, logout, public registration and password change."""
import time
from collections import defaultdict
from urllib.parse import urlparse

from flask import Blueprint, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from database import get_db
from utils.decorators import login_required
from utils.helpers import flash_errors
from utils.validators import USERNAME_RE, FormValidator, validate_password

bp = Blueprint("auth", __name__)

_RESETS = defaultdict(list)  # per-IP limit for "forgot password" requests
_FAILS = defaultdict(list)  # (ip, username) -> timestamps; simple in-memory brute-force throttle
MAX_FAILS, WINDOW = 5, 300


def _throttled(key):
    now = time.time()
    _FAILS[key] = [t for t in _FAILS[key] if now - t < WINDOW]
    return len(_FAILS[key]) >= MAX_FAILS


def _safe_next(target):
    if target and target.startswith("/") and not target.startswith("//") and not urlparse(target).netloc:
        return target
    return None


def home_for(user):
    return url_for("portal.index") if user["role"] == "Customer" else url_for("dashboard.index")


@bp.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(home_for(g.user))
    if request.method == "POST":
        ident = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        key = (request.remote_addr, ident.lower())
        if _throttled(key):
            flash("Too many failed attempts. Please wait a few minutes and try again.", "danger")
            return render_template("auth/login.html"), 429
        user = get_db().execute("SELECT * FROM users WHERE username=? OR email=?", (ident, ident)).fetchone()
        if not user or not check_password_hash(user["password_hash"], password):
            _FAILS[key].append(time.time())
            flash("Invalid username or password.", "danger")
        elif user["status"] == "Pending":
            flash("Your account is awaiting administrator approval. You will be able to sign in once it is approved.", "warning")
        elif user["status"] == "Rejected":
            flash("Your registration was not approved. Please contact the agency.", "danger")
        elif user["status"] == "Suspended":
            flash("This account is suspended. Please contact an administrator.", "danger")
        else:
            _FAILS.pop(key, None)
            session.clear()  # new session id on login (prevents fixation)
            session["user_id"] = user["user_id"]
            flash(f"Welcome back, {user['full_name']}.", "success")
            return redirect(_safe_next(request.args.get("next")) or home_for(user))
    return render_template("auth/login.html")


@bp.post("/logout")
def logout():
    session.clear()
    flash("You have been signed out.", "info")
    return redirect(url_for("public.home"))


@bp.route("/register", methods=["GET", "POST"])
def register():
    if g.user:
        return redirect(home_for(g.user))
    if request.method == "POST":
        db = get_db()
        v = FormValidator(request.form)
        v.text("full_name", "Full name", max_len=100)
        username = v.text("username", "Username", max_len=30)
        if username and not USERNAME_RE.match(username):
            v.errors.append("Username must be 3-30 characters: letters, numbers, dot, dash or underscore.")
        v.email("email", "Email")
        v.phone("phone", "Phone")
        role = v.choice("role", "Role", ("Customer", "Agent"))
        if role == "Agent":
            v.text("license_no", "License / employee ID", max_len=50)
        password = request.form.get("password", "")
        err = validate_password(password)
        if err:
            v.errors.append(err)
        if password != request.form.get("confirm_password", ""):
            v.errors.append("Passwords do not match.")
        if v.ok:
            if db.execute("SELECT 1 FROM users WHERE username=? OR email=?", (username, v.values["email"])).fetchone():
                v.errors.append("That username or email is already registered.")
            elif role == "Agent" and db.execute("SELECT 1 FROM agents WHERE license_no=?", (v.values["license_no"],)).fetchone():
                v.errors.append("An agent with that license / employee ID already exists.")
        if v.ok:
            db.execute(
                "INSERT INTO users (username, email, full_name, phone, license_no, password_hash, role, status) "
                "VALUES (?,?,?,?,?,?,?, 'Pending')",
                (username, v.values["email"], v.values["full_name"], v.values["phone"],
                 v.values.get("license_no") if role == "Agent" else None, generate_password_hash(password), role))
            db.commit()
            flash("Registration received! An administrator must approve your account before you can sign in.", "success")
            return redirect(url_for("auth.login"))
        flash_errors(v.errors)
        return render_template("auth/register.html", values=request.form), 400
    return render_template("auth/register.html", values={})


@bp.route("/change-password", methods=["GET", "POST"])
@login_required
def change_password():
    if request.method == "POST":
        current, new = request.form.get("current_password", ""), request.form.get("new_password", "")
        err = validate_password(new)
        if not check_password_hash(g.user["password_hash"], current):
            flash("Your current password is incorrect.", "danger")
        elif err:
            flash(err, "danger")
        elif new != request.form.get("confirm_password", ""):
            flash("The new passwords do not match.", "danger")
        elif check_password_hash(g.user["password_hash"], new):
            flash("Choose a password different from the current one.", "danger")
        else:
            db = get_db()
            db.execute("UPDATE users SET password_hash=?, must_change_password=0 WHERE user_id=?",
                       (generate_password_hash(new), g.user["user_id"]))
            db.commit()
            flash("Password updated.", "success")
            return redirect(home_for(g.user))
    return render_template("auth/change_password.html", forced=bool(g.user["must_change_password"]))


@bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    """Users cannot reset passwords themselves (no e-mail server). They ask; an administrator issues a temporary password."""
    if g.user:
        return redirect(home_for(g.user))
    if request.method == "POST":
        ident, now = request.form.get("identifier", "").strip(), time.time()
        _RESETS[request.remote_addr] = [x for x in _RESETS[request.remote_addr] if now - x < 3600]
        if len(_RESETS[request.remote_addr]) >= 5:
            flash("Too many requests. Please try again later.", "danger")
            return render_template("auth/forgot.html"), 429
        _RESETS[request.remote_addr].append(now)
        db = get_db()
        user = db.execute("SELECT user_id FROM users WHERE (username=? OR email=?) AND status='Active'", (ident, ident)).fetchone()
        if user and not db.execute("SELECT 1 FROM password_requests WHERE user_id=? AND status='Open'", (user["user_id"],)).fetchone():
            db.execute("INSERT INTO password_requests (user_id) VALUES (?)", (user["user_id"],))
            db.commit()
        # Same message whether or not the account exists, so nobody can probe for usernames.
        flash("If that account exists, an administrator has been notified. Contact the agency to receive a temporary password.", "info")
        return redirect(url_for("auth.login"))
    return render_template("auth/forgot.html")


_ADMIN_SENT = {}

@bp.before_request
def admin_email_reset():
    import secrets, time
    from flask import flash, redirect, request, url_for
    from werkzeug.security import generate_password_hash
    from database import get_db
    from utils.mailer import send_temp_password
    if request.endpoint != "auth.forgot_password" or request.method != "POST":
        return
    db = get_db()
    for value in request.form.values():
        value = value.strip().lower()
        row = db.execute("SELECT user_id, email FROM users WHERE role='Admin' AND (lower(username)=? OR lower(email)=?)", (value, value)).fetchone()
        if not row:
            continue
        if time.time() - _ADMIN_SENT.get(row["user_id"], 0) > 300:
            temp = secrets.token_urlsafe(9)
            try:
                send_temp_password(row["email"], temp)
                db.execute("UPDATE users SET password_hash=?, must_change_password=1 WHERE user_id=?", (generate_password_hash(temp), row["user_id"]))
                db.commit()
                _ADMIN_SENT[row["user_id"]] = time.time()
            except Exception as error:
                print("Email error:", error)
        flash("If that account exists, check your email or contact the agency.", "info")
        return redirect(url_for("auth.login"))
