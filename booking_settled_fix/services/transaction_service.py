"""Core business rules for bookings, sales, rentals and payments.

All functions receive an open sqlite3 connection and DO NOT commit; the caller (route or seeder)
commits on success or rolls back on error. Rule violations raise BusinessError.
"""
import uuid
from datetime import date

from services import commission_service
from utils.validators import BusinessError

EPS = 0.004


# ------------------------------------------------------------------------------ helpers
def get_property(db, property_id):
    prop = db.execute("SELECT * FROM properties WHERE property_id=?", (property_id,)).fetchone()
    if not prop:
        raise BusinessError("Property not found.")
    return prop


def set_property_status(db, property_id, status):
    db.execute("UPDATE properties SET status=? WHERE property_id=?", (status, property_id))


def rental_months(start, end):
    days = (date.fromisoformat(end) - date.fromisoformat(start)).days
    return max(1, round(days / 30.4375))


def rental_total_due(row):
    return round(row["security_deposit"] + row["monthly_rent"] * rental_months(row["start_date"], row["end_date"]), 2)


def _confirmed_booking_by(db, property_id, customer_id):
    return db.execute(
        "SELECT 1 FROM bookings WHERE property_id=? AND customer_id=? AND booking_status='Confirmed'",
        (property_id, customer_id),
    ).fetchone()


def _check_dealable(db, prop, customer_id, expected_category, verb):
    """A property can be sold/rented when Available, or Reserved *for this customer*."""
    if prop["category"] != expected_category:
        raise BusinessError(f"This property is listed '{prop['category']}' and cannot be {verb}.")
    if prop["status"] == "Sold":
        raise BusinessError("This property has already been sold.")
    if prop["status"] == "Rented":
        raise BusinessError("This property is currently rented.")
    if prop["status"] == "Reserved" and not _confirmed_booking_by(db, prop["property_id"], customer_id):
        raise BusinessError("This property is reserved for another customer.")


def _close_bookings(db, property_id, customer_id):
    """After a deal: the winner's bookings complete, everybody else's are cancelled."""
    db.execute(
        "UPDATE bookings SET booking_status='Completed' WHERE property_id=? AND customer_id=? "
        "AND booking_status IN ('Pending','Confirmed')",
        (property_id, customer_id),
    )
    db.execute(
        "UPDATE bookings SET booking_status='Cancelled' WHERE property_id=? AND customer_id<>? "
        "AND booking_status IN ('Pending','Confirmed')",
        (property_id, customer_id),
    )


# ------------------------------------------------------------------------------ payments
def _parent(db, ttype, tid):
    """Return dict(row, due, customer_id, property_id, cancelled) for the paid-against record."""
    if ttype == "Booking":
        r = db.execute("SELECT * FROM bookings WHERE booking_id=?", (tid,)).fetchone()
        if r:
            return dict(row=r, due=r["booking_amount"], customer_id=r["customer_id"],
                        property_id=r["property_id"], cancelled=r["booking_status"] == "Cancelled")
    elif ttype == "Sale":
        r = db.execute("SELECT * FROM sales WHERE sale_id=?", (tid,)).fetchone()
        if r:
            return dict(row=r, due=r["sale_price"], customer_id=r["buyer_id"],
                        property_id=r["property_id"], cancelled=r["sale_status"] == "Cancelled")
    elif ttype == "Rental":
        r = db.execute("SELECT * FROM rentals WHERE rental_id=?", (tid,)).fetchone()
        if r:
            return dict(row=r, due=rental_total_due(r), customer_id=r["tenant_id"],
                        property_id=r["property_id"], cancelled=r["rental_status"] == "Cancelled")
    raise BusinessError(f"{ttype} #{tid} was not found.")


def paid_total(db, ttype, tid, exclude_payment=None):
    row = db.execute(
        "SELECT COALESCE(SUM(amount),0) FROM payments WHERE transaction_type=? AND transaction_id=? "
        "AND status='Completed' AND payment_id<>?",
        (ttype, tid, exclude_payment or 0),
    ).fetchone()
    return round(row[0], 2)


def balance(db, ttype, tid):
    """Return (due, paid, remaining) for a transaction."""
    p = _parent(db, ttype, tid)
    paid = paid_total(db, ttype, tid)
    return round(p["due"], 2), paid, round(p["due"] - paid, 2)


def recompute_payment_status(db, ttype, tid):
    """Refresh payment_status (and amount_paid / remaining_amount for sales) on the parent."""
    p = _parent(db, ttype, tid)
    if ttype == "Booking" and p["row"]["booking_status"] == "Completed":
        return p["row"]["payment_status"]       # closed booking: its deposit was applied to the final deal
    due, paid = round(p["due"], 2), paid_total(db, ttype, tid)
    paid = min(paid, due) if due > 0 else paid
    status = "Paid" if due > 0 and due - paid <= EPS else ("Partial" if paid > 0 else "Unpaid")
    if ttype == "Booking":
        db.execute("UPDATE bookings SET payment_status=? WHERE booking_id=?", (status, tid))
    elif ttype == "Sale":
        db.execute(
            "UPDATE sales SET payment_status=?, amount_paid=?, remaining_amount=? WHERE sale_id=?",
            (status, paid, max(0.0, round(due - paid, 2)), tid),
        )
    else:
        db.execute("UPDATE rentals SET payment_status=? WHERE rental_id=?", (status, tid))
    return status


def _new_reference(db, pay_date):
    stamp = pay_date.replace("-", "")
    while True:
        ref = f"PAY-{stamp}-{uuid.uuid4().hex[:6].upper()}"
        if not db.execute("SELECT 1 FROM payments WHERE reference_no=?", (ref,)).fetchone():
            return ref


def record_payment(db, ttype, tid, amount, method, pay_date, status="Completed", remarks=None):
    """Validate and store a payment, then refresh the parent's payment status."""
    p = _parent(db, ttype, tid)
    if p["cancelled"]:
        raise BusinessError(f"{ttype} #{tid} is cancelled; payments cannot be recorded against it.")
    if ttype == "Booking" and p["row"]["booking_status"] == "Completed":
        raise BusinessError("This booking is completed and its deposit was applied to the final sale or rental. Record further payments on that sale or rental instead.")
    amount = round(float(amount), 2)
    if amount <= 0:
        raise BusinessError("Payment amount must be greater than zero.")
    if p["due"] <= 0:
        raise BusinessError("Nothing is due on this booking yet. Set a booking amount first.")
    remaining = round(p["due"] - paid_total(db, ttype, tid), 2)
    if amount > remaining + EPS:
        raise BusinessError(f"Payment of {amount:,.2f} exceeds the remaining balance of {remaining:,.2f}.")
    cur = db.execute(
        """INSERT INTO payments (reference_no, customer_id, property_id, transaction_type, transaction_id,
                                 payment_date, amount, payment_method, status, remarks)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (_new_reference(db, pay_date), p["customer_id"], p["property_id"], ttype, tid,
         pay_date, amount, method, status, remarks),
    )
    recompute_payment_status(db, ttype, tid)
    return cur.lastrowid


def update_payment(db, payment_id, pay_date, method, status, remarks):
    pay = db.execute("SELECT * FROM payments WHERE payment_id=?", (payment_id,)).fetchone()
    if not pay:
        raise BusinessError("Payment not found.")
    ttype, tid = pay["transaction_type"], pay["transaction_id"]
    if status == "Completed":
        due = _parent(db, ttype, tid)["due"]
        if paid_total(db, ttype, tid, exclude_payment=payment_id) + pay["amount"] > due + EPS:
            raise BusinessError("Marking this payment as completed would exceed the amount due.")
    db.execute(
        "UPDATE payments SET payment_date=?, payment_method=?, status=?, remarks=? WHERE payment_id=?",
        (pay_date, method, status, remarks, payment_id),
    )
    recompute_payment_status(db, ttype, tid)


def delete_payment(db, payment_id):
    pay = db.execute("SELECT * FROM payments WHERE payment_id=?", (payment_id,)).fetchone()
    if not pay:
        raise BusinessError("Payment not found.")
    db.execute("DELETE FROM payments WHERE payment_id=?", (payment_id,))
    recompute_payment_status(db, pay["transaction_type"], pay["transaction_id"])


def _apply_booking_deposit(db, property_id, customer_id, ttype, tid, due):
    """Real-world rule: money already paid as a booking deposit counts towards the final price.

    Completed payments made against this customer's bookings for the property are moved onto the
    new sale/rental (as far as the amount still due allows) and are flagged in their remarks.
    """
    rows = db.execute(
        "SELECT py.payment_id, py.amount, py.remarks, b.booking_id FROM payments py JOIN bookings b ON b.booking_id = py.transaction_id "
        "WHERE py.transaction_type='Booking' AND py.status='Completed' AND b.property_id=? AND b.customer_id=? "
        "ORDER BY py.payment_date, py.payment_id", (property_id, customer_id)).fetchall()
    room = round(due - paid_total(db, ttype, tid), 2)
    for r in rows:
        if r["amount"] > room + EPS:
            continue
        note = ((r["remarks"] + " · ") if r["remarks"] else "") + f"Booking deposit applied to {ttype.lower()} #{tid}"
        db.execute("UPDATE payments SET transaction_type=?, transaction_id=?, remarks=? WHERE payment_id=?", (ttype, tid, note, r["payment_id"]))
        room = round(room - r["amount"], 2)
        # the deposit now lives on the sale, so the booking itself is settled
        db.execute("UPDATE bookings SET payment_status='Paid', notes=COALESCE(notes || ' · ', '') || ? "
                   "WHERE booking_id=(SELECT booking_id FROM bookings WHERE booking_id=?)",
                   (f"Deposit {r['amount']:,.2f} applied to {ttype.lower()} #{tid}", r["booking_id"]))


# ------------------------------------------------------------------------------ bookings
def create_booking(db, property_id, customer_id, agent_id, booking_date, amount, status="Pending", notes=None):
    prop = get_property(db, property_id)
    if prop["status"] in ("Sold", "Rented"):
        raise BusinessError(f"This property is {prop['status'].lower()} and cannot be booked.")
    if prop["status"] == "Reserved":
        raise BusinessError("This property is already reserved by another booking.")
    if db.execute(
        "SELECT 1 FROM bookings WHERE property_id=? AND customer_id=? AND booking_status IN ('Pending','Confirmed')",
        (property_id, customer_id),
    ).fetchone():
        raise BusinessError("This customer already has an open booking for the property.")
    cur = db.execute(
        """INSERT INTO bookings (property_id, customer_id, agent_id, booking_date, booking_amount,
                                 payment_status, booking_status, notes)
           VALUES (?,?,?,?,?,'Unpaid','Pending',?)""",
        (property_id, customer_id, agent_id, booking_date, amount, notes),
    )
    bid = cur.lastrowid
    if status != "Pending":
        apply_booking_status(db, bid, status)
    return bid


def apply_booking_status(db, booking_id, new_status):
    """Move a booking to `new_status`, keeping the property's status consistent."""
    b = db.execute("SELECT * FROM bookings WHERE booking_id=?", (booking_id,)).fetchone()
    if not b:
        raise BusinessError("Booking not found.")
    old = b["booking_status"]
    if new_status == old:
        return
    prop = get_property(db, b["property_id"])
    if new_status == "Confirmed":
        if prop["status"] in ("Sold", "Rented"):
            raise BusinessError(f"Cannot confirm: the property is {prop['status'].lower()}.")
        if prop["status"] != "Available":
            raise BusinessError("Cannot confirm: the property is already reserved.")
        set_property_status(db, prop["property_id"], "Reserved")
    elif old == "Confirmed" and new_status in ("Cancelled", "Pending") and prop["status"] == "Reserved":
        set_property_status(db, prop["property_id"], "Available")
    db.execute("UPDATE bookings SET booking_status=? WHERE booking_id=?", (new_status, booking_id))


def update_booking(db, booking_id, booking_date, amount, notes, status):
    b = db.execute("SELECT * FROM bookings WHERE booking_id=?", (booking_id,)).fetchone()
    if not b:
        raise BusinessError("Booking not found.")
    if amount + EPS < paid_total(db, "Booking", booking_id):
        raise BusinessError("Booking amount cannot be lower than the payments already received.")
    db.execute("UPDATE bookings SET booking_date=?, booking_amount=?, notes=? WHERE booking_id=?",
               (booking_date, amount, notes, booking_id))
    apply_booking_status(db, booking_id, status)
    recompute_payment_status(db, "Booking", booking_id)


def delete_booking(db, booking_id):
    b = db.execute("SELECT * FROM bookings WHERE booking_id=?", (booking_id,)).fetchone()
    if not b:
        raise BusinessError("Booking not found.")
    if db.execute("SELECT 1 FROM payments WHERE transaction_type='Booking' AND transaction_id=?", (booking_id,)).fetchone():
        raise BusinessError("This booking has payments recorded. Delete or void those payments first.")
    if b["booking_status"] == "Confirmed":
        apply_booking_status(db, booking_id, "Cancelled")
    db.execute("DELETE FROM bookings WHERE booking_id=?", (booking_id,))


# ------------------------------------------------------------------------------ sales
def create_sale(db, property_id, buyer_id, agent_id, sale_date, sale_price, initial_payment=0.0,
                method="Cash", notes=None):
    prop = get_property(db, property_id)
    _check_dealable(db, prop, buyer_id, "For Sale", "sold")
    if sale_price <= 0:
        raise BusinessError("Sale price must be greater than zero.")
    if initial_payment < 0 or initial_payment > sale_price + EPS:
        raise BusinessError("Initial payment must be between zero and the sale price.")
    cur = db.execute(
        """INSERT INTO sales (property_id, buyer_id, owner_id, agent_id, sale_date, sale_price, amount_paid,
                              remaining_amount, payment_status, sale_status, notes)
           VALUES (?,?,?,?,?,?,0,?,'Unpaid','Completed',?)""",
        (property_id, buyer_id, prop["owner_id"], agent_id, sale_date, sale_price, sale_price, notes),
    )
    sid = cur.lastrowid
    set_property_status(db, property_id, "Sold")
    _close_bookings(db, property_id, buyer_id)
    _apply_booking_deposit(db, property_id, buyer_id, "Sale", sid, sale_price)
    recompute_payment_status(db, "Sale", sid)
    if initial_payment > 0:
        record_payment(db, "Sale", sid, initial_payment, method, sale_date, remarks="Initial payment")
    commission_service.create_commission(db, agent_id, "Sale", sid, sale_price, created=sale_date)
    return sid


def cancel_sale(db, sale_id):
    s = db.execute("SELECT * FROM sales WHERE sale_id=?", (sale_id,)).fetchone()
    if not s:
        raise BusinessError("Sale not found.")
    if s["sale_status"] == "Cancelled":
        raise BusinessError("This sale is already cancelled.")
    commission_service.remove_pending_commission(db, "Sale", sale_id)
    db.execute("UPDATE sales SET sale_status='Cancelled' WHERE sale_id=?", (sale_id,))
    set_property_status(db, s["property_id"], "Available")


def delete_sale(db, sale_id):
    s = db.execute("SELECT * FROM sales WHERE sale_id=?", (sale_id,)).fetchone()
    if not s:
        raise BusinessError("Sale not found.")
    if s["sale_status"] != "Cancelled":
        raise BusinessError("Cancel the sale before deleting it.")
    if db.execute("SELECT 1 FROM payments WHERE transaction_type='Sale' AND transaction_id=?", (sale_id,)).fetchone():
        raise BusinessError("This sale has payments recorded. Delete or void those payments first.")
    db.execute("DELETE FROM sales WHERE sale_id=?", (sale_id,))


# ------------------------------------------------------------------------------ rentals
def create_rental(db, property_id, tenant_id, agent_id, monthly_rent, deposit, start_date, end_date,
                  agreement=None, initial_payment=0.0, method="Cash"):
    prop = get_property(db, property_id)
    _check_dealable(db, prop, tenant_id, "For Rent", "rented")
    if end_date <= start_date:
        raise BusinessError("The end date must be after the start date.")
    cur = db.execute(
        """INSERT INTO rentals (property_id, tenant_id, owner_id, agent_id, monthly_rent, security_deposit,
                                start_date, end_date, payment_status, rental_status, agreement_details)
           VALUES (?,?,?,?,?,?,?,?, 'Unpaid','Active',?)""",
        (property_id, tenant_id, prop["owner_id"], agent_id, monthly_rent, deposit, start_date, end_date, agreement),
    )
    rid = cur.lastrowid
    set_property_status(db, property_id, "Rented")
    _close_bookings(db, property_id, tenant_id)
    row = db.execute("SELECT * FROM rentals WHERE rental_id=?", (rid,)).fetchone()
    total = rental_total_due(row)
    _apply_booking_deposit(db, property_id, tenant_id, "Rental", rid, total)
    recompute_payment_status(db, "Rental", rid)
    if initial_payment < 0 or initial_payment > total + EPS:
        raise BusinessError(f"Initial payment must be between zero and the total due ({total:,.2f}).")
    if initial_payment > 0:
        record_payment(db, "Rental", rid, initial_payment, method, start_date, remarks="Initial payment")
    commission_service.create_commission(
        db, agent_id, "Rental", rid, monthly_rent * rental_months(start_date, end_date), created=start_date
    )
    return rid


def set_rental_status(db, rental_id, new_status):
    r = db.execute("SELECT * FROM rentals WHERE rental_id=?", (rental_id,)).fetchone()
    if not r:
        raise BusinessError("Rental not found.")
    if new_status not in ("Completed", "Cancelled"):
        raise BusinessError("Invalid rental status.")
    if r["rental_status"] != "Active":
        raise BusinessError("Only active rentals can be completed or cancelled.")
    if new_status == "Cancelled":
        commission_service.remove_pending_commission(db, "Rental", rental_id)
    db.execute("UPDATE rentals SET rental_status=? WHERE rental_id=?", (new_status, rental_id))
    prop = get_property(db, r["property_id"])
    if prop["status"] == "Rented":
        set_property_status(db, r["property_id"], "Available")


def update_rental(db, rental_id, end_date, agreement):
    r = db.execute("SELECT * FROM rentals WHERE rental_id=?", (rental_id,)).fetchone()
    if not r:
        raise BusinessError("Rental not found.")
    if end_date <= r["start_date"]:
        raise BusinessError("The end date must be after the start date.")
    new_total = r["security_deposit"] + r["monthly_rent"] * rental_months(r["start_date"], end_date)
    if new_total + EPS < paid_total(db, "Rental", rental_id):
        raise BusinessError("That end date would put the total due below the amount already paid.")
    db.execute("UPDATE rentals SET end_date=?, agreement_details=? WHERE rental_id=?", (end_date, agreement, rental_id))
    recompute_payment_status(db, "Rental", rental_id)


def delete_rental(db, rental_id):
    r = db.execute("SELECT * FROM rentals WHERE rental_id=?", (rental_id,)).fetchone()
    if not r:
        raise BusinessError("Rental not found.")
    if r["rental_status"] != "Cancelled":
        raise BusinessError("Cancel the rental before deleting it.")
    if db.execute("SELECT 1 FROM payments WHERE transaction_type='Rental' AND transaction_id=?", (rental_id,)).fetchone():
        raise BusinessError("This rental has payments recorded. Delete or void those payments first.")
    db.execute("DELETE FROM rentals WHERE rental_id=?", (rental_id,))
