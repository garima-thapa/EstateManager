"""Owner management."""
import sqlite3

from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for

from database import get_db, paginate
from utils.decorators import role_required
from utils.helpers import (F, col, flash_errors, integrity_message, is_admin, is_agent, current_agent_id, page_number,
                           save_row)
from utils.validators import FormValidator

bp = Blueprint("owners", __name__, url_prefix="/owners")
STAFF = ("Admin", "Agent")
COLUMNS = ("full_name", "phone", "email", "address", "id_number", "notes")


def _fields():
    return [F("full_name", "Full name", required=True), F("phone", "Phone", "tel", required=True),
            F("email", "Email", "email"), F("id_number", "ID / passport number"),
            F("address", "Address", col=12), F("notes", "Notes", "textarea", rows=3, col=12)]


def validate_owner(data):
    v = FormValidator(data)
    v.text("full_name", "Full name", max_len=100)
    v.phone("phone", "Phone")
    v.email("email", "Email", required=False)
    v.text("id_number", "ID number", required=False, max_len=40)
    v.text("address", "Address", required=False)
    v.text("notes", "Notes", required=False, max_len=1000)
    return v


@bp.get("/")
@role_required(*STAFF)
def index():
    where, params = ["1=1"], {}
    if request.args.get("q"):
        where.append("(o.full_name LIKE :q OR o.phone LIKE :q OR o.email LIKE :q OR o.id_number LIKE :q)")
        params["q"] = f"%{request.args['q'].strip()}%"
    sql = ("SELECT o.*, (SELECT COUNT(*) FROM properties p WHERE p.owner_id=o.owner_id) AS properties FROM owners o "
           f"WHERE {' AND '.join(where)} ORDER BY o.full_name")
    page = paginate(sql, params, page_number(), current_app.config["PER_PAGE"])
    columns = [col("Name", "full_name", "link", ep="owners.detail", id="owner_id"), col("Phone", "phone"),
               col("Email", "email"), col("Properties", "properties", "number"), col("Registered", "registration_date", "date")]
    return render_template("owners/list.html", title="Owners", subtitle="Property owners and their portfolios",
                           new_url=url_for("owners.new"), new_label="Add owner", page=page,
                           filters=[F("q", "Search", placeholder="Name, phone, email, ID…", col=4)], columns=columns,
                           actions=dict(pk="owner_id", view="owners.detail", edit="owners.edit", delete="owners.delete",
                                        can_edit=True, can_delete=is_admin()))


@bp.get("/<int:item_id>")
@role_required(*STAFF)
def detail(item_id):
    db = get_db()
    owner = db.execute("SELECT * FROM owners WHERE owner_id=?", (item_id,)).fetchone()
    if not owner:
        return render_template("errors/error.html", code=404, title="Owner not found", message="No such owner."), 404
    # Agents only see the part of an owner's portfolio that they manage themselves.
    ag, p = ("AND {a}agent_id = :aid", {"aid": current_agent_id()}) if is_agent() else ("", {})
    p["oid"] = item_id
    props = db.execute(f"SELECT * FROM properties p WHERE p.owner_id=:oid {ag.format(a='p.')} ORDER BY p.property_id DESC", p).fetchall()
    sales = db.execute(
        "SELECT s.*, pr.title, c.full_name AS customer_name FROM sales s JOIN properties pr ON pr.property_id=s.property_id "
        f"JOIN customers c ON c.customer_id=s.buyer_id WHERE s.owner_id=:oid {ag.format(a='s.')} ORDER BY s.sale_date DESC", p).fetchall()
    rentals = db.execute(
        "SELECT r.*, pr.title, c.full_name AS customer_name FROM rentals r JOIN properties pr ON pr.property_id=r.property_id "
        f"JOIN customers c ON c.customer_id=r.tenant_id WHERE r.owner_id=:oid {ag.format(a='r.')} ORDER BY r.start_date DESC", p).fetchall()
    return render_template("owners/detail.html", o=owner, properties=props, sales=sales, rentals=rentals)


def _form(item_id=None):
    db = get_db()
    existing = db.execute("SELECT * FROM owners WHERE owner_id=?", (item_id,)).fetchone() if item_id else None
    if item_id and not existing:
        return render_template("errors/error.html", code=404, title="Owner not found", message="No such owner."), 404
    if request.method == "POST":
        v = validate_owner(request.form)
        if v.ok:
            try:
                oid = save_row(db, "owners", COLUMNS, v.values, "owner_id", item_id)
                db.commit()
                flash("Owner saved.", "success")
                return redirect(url_for("owners.detail", item_id=oid))
            except sqlite3.IntegrityError as e:
                db.rollback()
                flash(integrity_message(e), "danger")
        else:
            flash_errors(v.errors)
        values = request.form
    else:
        values = dict(existing) if existing else {}
    return render_template("owners/form.html", title="Edit owner" if item_id else "New owner", fields=_fields(),
                           values=values, cancel_url=url_for("owners.index"))


@bp.route("/new", methods=["GET", "POST"])
@role_required(*STAFF)
def new():
    return _form()


@bp.route("/<int:item_id>/edit", methods=["GET", "POST"])
@role_required(*STAFF)
def edit(item_id):
    return _form(item_id)


@bp.post("/<int:item_id>/delete")
@role_required("Admin")
def delete(item_id):
    db = get_db()
    try:
        db.execute("DELETE FROM owners WHERE owner_id=?", (item_id,))
        db.commit()
        flash("Owner deleted.", "success")
    except sqlite3.IntegrityError:
        db.rollback()
        flash("This owner still has properties or transactions and cannot be deleted.", "danger")
        return redirect(url_for("owners.detail", item_id=item_id))
    return redirect(url_for("owners.index"))
