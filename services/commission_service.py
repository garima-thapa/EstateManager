"""Agent commission rules. Functions take an open sqlite3 connection and never commit."""
from datetime import date

from utils.validators import BusinessError


def create_commission(db, agent_id, transaction_type, transaction_id, base_amount, created=None):
    """Commission = base amount x agent's commission rate / 100.

    Sale   -> base is the sale price.
    Rental -> base is the total contract rent (monthly rent x number of months).
    """
    row = db.execute("SELECT commission_rate FROM agents WHERE agent_id=?", (agent_id,)).fetchone()
    if not row:
        raise BusinessError("Agent not found.")
    rate = row["commission_rate"]
    amount = round(base_amount * rate / 100.0, 2)
    cur = db.execute(
        """INSERT INTO commissions (agent_id, transaction_type, transaction_id, commission_rate,
                                    commission_amount, status, created_date)
           VALUES (?, ?, ?, ?, ?, 'Pending', ?)""",
        (agent_id, transaction_type, transaction_id, rate, amount, created or date.today().isoformat()),
    )
    return cur.lastrowid


def remove_pending_commission(db, transaction_type, transaction_id):
    """Drop the commission of a cancelled deal. Paid commissions are protected."""
    row = db.execute(
        "SELECT commission_id, status FROM commissions WHERE transaction_type=? AND transaction_id=?",
        (transaction_type, transaction_id),
    ).fetchone()
    if not row:
        return
    if row["status"] == "Paid":
        raise BusinessError("The agent commission for this deal has already been paid and cannot be reversed here.")
    db.execute("DELETE FROM commissions WHERE commission_id=?", (row["commission_id"],))


def set_commission_status(db, commission_id, status):
    if status not in ("Pending", "Paid"):
        raise BusinessError("Invalid commission status.")
    paid_date = date.today().isoformat() if status == "Paid" else None
    cur = db.execute(
        "UPDATE commissions SET status=?, paid_date=? WHERE commission_id=?", (status, paid_date, commission_id)
    )
    if cur.rowcount == 0:
        raise BusinessError("Commission not found.")


def agent_totals(db, agent_id=None):
    """Pending / paid / total commission per agent."""
    where, params = ("WHERE c.agent_id = ?", (agent_id,)) if agent_id else ("", ())
    return db.execute(
        f"""SELECT a.agent_id, a.full_name,
                   COUNT(c.commission_id) AS deals,
                   COALESCE(SUM(CASE WHEN c.status='Pending' THEN c.commission_amount END),0) AS pending,
                   COALESCE(SUM(CASE WHEN c.status='Paid' THEN c.commission_amount END),0) AS paid,
                   COALESCE(SUM(c.commission_amount),0) AS total
            FROM commissions c JOIN agents a ON a.agent_id = c.agent_id
            {where} GROUP BY a.agent_id ORDER BY total DESC""",
        params,
    ).fetchall()


def monthly_totals(db, agent_id=None):
    where, params = ("WHERE agent_id = ?", (agent_id,)) if agent_id else ("", ())
    return db.execute(
        f"""SELECT substr(created_date,1,7) AS month, COUNT(*) AS deals, SUM(commission_amount) AS total,
                   SUM(CASE WHEN status='Paid' THEN commission_amount ELSE 0 END) AS paid
            FROM commissions {where} GROUP BY month ORDER BY month DESC""",
        params,
    ).fetchall()
