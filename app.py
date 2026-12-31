"""Application factory for the Real Estate Management System."""
import hmac
import secrets
import sqlite3
from datetime import datetime

import click
from flask import Flask, abort, flash, g, jsonify, redirect, render_template, request, session, url_for
from markupsafe import Markup
from werkzeug.security import generate_password_hash

import database
from config import Config

BADGES = {
    "Available": "success", "Reserved": "warning", "Sold": "primary", "Rented": "info",
    "Pending": "warning", "Confirmed": "info", "Cancelled": "secondary", "Completed": "success",
    "Scheduled": "primary", "Active": "success", "Inactive": "secondary", "Suspended": "secondary",
    "Rejected": "danger", "Paid": "success", "Partial": "warning", "Unpaid": "danger",
    "New": "primary", "Handled": "success", "Failed": "danger", "Admin": "dark", "Agent": "info",
    "Customer": "secondary",
}


def create_app(config_overrides=None):
    app = Flask(__name__)
    app.config.from_object(Config)
    if config_overrides:
        app.config.update(config_overrides)

    database.init_db(app)
    app.teardown_appcontext(database.close_db)

    register_blueprints(app)
    register_hooks(app)
    register_template_helpers(app)
    register_error_handlers(app)
    register_cli(app)
    return app


def register_blueprints(app):
    from routes import (agents, api, auth, bookings, commissions, customers, dashboard, owners, payments,
                        portal, properties, public, rentals, reports, sales, users, visits)

    for module in (public, auth, portal, dashboard, properties, owners, customers, agents, visits, bookings,
                   sales, rentals, payments, commissions, reports, users, api):
        app.register_blueprint(module.bp)


def register_hooks(app):
    @app.before_request
    def load_user():
        g.user = None
        uid = session.get("user_id")
        if uid:
            row = database.query_one("SELECT * FROM users WHERE user_id=? AND status='Active'", (uid,))
            if row is None:
                session.clear()  # deleted or suspended while signed in
            else:
                g.user = row
        if (g.user and g.user["must_change_password"]
                and request.endpoint not in ("auth.change_password", "auth.logout", "static")):
            return redirect(url_for("auth.change_password"))

    @app.before_request
    def csrf_protect():
        if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
            return None
        if request.path.startswith("/api/"):
            # Browsers cannot send cross-site JSON without a CORS preflight, so requiring JSON is enough.
            if request.method != "DELETE" and not request.is_json:
                return jsonify(error="Write requests must use Content-Type: application/json."), 415
            return None
        token = request.form.get("csrf_token", "")
        if not token or not hmac.compare_digest(token, session.get("_csrf", "")):
            abort(400, description="Your session expired or the form was invalid. Please go back, reload and try again.")
        return None

    @app.after_request
    def security_headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        return resp


def register_template_helpers(app):
    @app.get("/vendor/plotly.min.js")
    def vendor_plotly():
        """Serve the plotly.js bundle that ships with the installed plotly package (matches the Python version, works offline)."""
        from plotly.offline import get_plotlyjs

        resp = app.response_class(get_plotlyjs(), mimetype="application/javascript")
        resp.headers["Cache-Control"] = "public, max-age=86400"
        return resp

    def csrf_token():
        if "_csrf" not in session:
            session["_csrf"] = secrets.token_hex(16)
        return session["_csrf"]

    @app.context_processor
    def inject():
        staff = bool(g.get("user")) and g.user["role"] in ("Admin", "Agent") and request.blueprint not in ("public", "auth")
        pending = 0
        if g.get("user") and g.user["role"] == "Admin":
            pending = database.query_one(
                "SELECT (SELECT COUNT(*) FROM users WHERE status='Pending') + (SELECT COUNT(*) FROM password_requests WHERE status='Open')")[0]
        return {
            "csrf_field": lambda: Markup(f'<input type="hidden" name="csrf_token" value="{csrf_token()}">'),
            "staff_layout": staff,
            "pending_users": pending,
            "currency": app.config["CURRENCY"],
        }

    @app.template_filter("money")
    def money(value):
        try:
            return f"{app.config['CURRENCY']}{float(value or 0):,.2f}"
        except (TypeError, ValueError):
            return value

    @app.template_filter("num")
    def num(value):
        try:
            return f"{float(value):,.0f}"
        except (TypeError, ValueError):
            return value or "—"

    @app.template_filter("dt")
    def dt(value):
        if not value:
            return "—"
        for fmt, out in (("%Y-%m-%d", "%d %b %Y"), ("%Y-%m-%d %H:%M:%S", "%d %b %Y, %H:%M")):
            try:
                return datetime.strptime(str(value), fmt).strftime(out)
            except ValueError:
                continue
        return value

    @app.template_filter("badge")
    def badge(value):
        return BADGES.get(value, "secondary")

    @app.template_filter("thumb")
    def thumb(path):
        return url_for("static", filename=f"images/properties/{path}") if path else url_for("static", filename="images/no-image.svg")


def register_error_handlers(app):
    def respond(code, title, message):
        if request.path.startswith("/api/"):
            return jsonify(error=message), code
        return render_template("errors/error.html", code=code, title=title, message=message), code

    @app.errorhandler(400)
    def bad_request(e):
        return respond(400, "Request rejected", getattr(e, "description", "Bad request."))

    @app.errorhandler(403)
    def forbidden(e):
        return respond(403, "Access denied", "You do not have permission to view this page.")

    @app.errorhandler(404)
    def not_found(e):
        return respond(404, "Page not found", "The page or record you asked for does not exist.")

    @app.errorhandler(413)
    def too_large(e):
        return respond(413, "Upload too large", "The uploaded files exceed the 16 MB limit.")

    @app.errorhandler(sqlite3.IntegrityError)
    def integrity(e):
        database.close_db()
        app.logger.warning("Integrity error: %s", e)
        return respond(409, "Constraint violated", "That change conflicts with existing data (duplicate value or a record that is still in use).")

    @app.errorhandler(500)
    def server_error(e):
        return respond(500, "Something went wrong", "An unexpected error occurred. The team has been notified in the logs.")


def register_cli(app):
    @app.cli.command("reset-password")
    @click.argument("username")
    @click.password_option()
    def reset_password(username, password):
        """Set a new password for USERNAME (recovery tool)."""
        conn = database.connect(app.config["DATABASE"])
        cur = conn.execute("UPDATE users SET password_hash=?, must_change_password=0, status='Active' WHERE username=?",
                           (generate_password_hash(password), username))
        conn.commit()
        conn.close()
        click.echo("Password updated." if cur.rowcount else "No such user.")


if __name__ == "__main__":
    import os

    create_app().run(host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", 5000)),
                     debug=os.environ.get("FLASK_DEBUG", "0") == "1")

'''
removing demo data

Remove-Item real_estate.db*
Remove-Item static\images\properties\demo_*
$env:SEED_DEMO_DATA="false"
$env:INITIAL_ADMIN_PASS="ChooseYourOwn123"
python app.py
'''

'''
adding back the demo data

Remove-Item real_estate.db*
$env:SEED_DEMO_DATA="true"
python app.py
'''

'''
cd C:\estate_manager
python app.py
'''


'''
fresh system

$d = "C:\first_run_$(Get-Date -Format HHmmss)"
robocopy C:\estate_repair2 $d /E /XF *.db* /NFL /NDL /NJH /NJS
cd $d
$env:SEED_DEMO_DATA = "false"
$env:INITIAL_ADMIN_PASS = $null
python app.py
'''

'''
to see how the password is stored

python -c "import sqlite3; print(sqlite3.connect('real_estate.db').execute('select username, password_hash from users where role=?', ['Admin']).fetchall())"
'''


