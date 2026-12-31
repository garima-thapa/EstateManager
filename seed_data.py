"""Demo data. Runs only on an empty database (and only when SEED_DEMO_DATA is true).

Everything is created through the same service functions the application uses, so the demo
data obeys every business rule (statuses, balances, commissions...).
"""
import os
import random
import secrets
from datetime import date, timedelta

from werkzeug.security import generate_password_hash

from services import commission_service, transaction_service as tx

TODAY = date.today()
AREAS = ["Riverside", "Hillcrest", "Old Town", "Lakeview", "Greenfield", "Harbor District"]
PALETTE = [("#1d6a72", "#9fd3d8"), ("#b98a2e", "#f0dba5"), ("#3c5a8a", "#b7c8e6"), ("#7a5195", "#d8c3e6"), ("#4f7f5f", "#bfe0c8")]


def ago(days):
    return (TODAY - timedelta(days=days)).isoformat()


def ahead(days):
    return (TODAY + timedelta(days=days)).isoformat()


def placeholder_svg(folder, name, title, ptype, idx):
    """Write a simple illustrated placeholder photo (no binary assets needed)."""
    dark, light = PALETTE[idx % len(PALETTE)]
    shapes = {
        "Land": '<path d="M0 230 Q200 170 400 230 T800 220 V400 H0Z" fill="{d}" opacity=".55"/>',
        "Shop": '<rect x="250" y="170" width="300" height="170" fill="{d}"/><rect x="250" y="150" width="300" height="30" fill="#fff" opacity=".8"/>',
    }
    body = shapes.get(ptype, '<rect x="260" y="170" width="280" height="180" fill="{d}"/><path d="M230 175 L400 90 L570 175Z" fill="{d}" opacity=".85"/>'
                      '<rect x="370" y="260" width="60" height="90" fill="#fff" opacity=".85"/><rect x="290" y="215" width="50" height="40" fill="#fff" opacity=".6"/>'
                      '<rect x="460" y="215" width="50" height="40" fill="#fff" opacity=".6"/>')
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 450"><defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1">'
           f'<stop offset="0" stop-color="{light}"/><stop offset="1" stop-color="#fff"/></linearGradient></defs>'
           f'<rect width="800" height="450" fill="url(#g)"/><circle cx="660" cy="90" r="40" fill="#fff" opacity=".7"/>'
           f'{body.format(d=dark)}<rect y="350" width="800" height="100" fill="{dark}" opacity=".25"/>'
           f'<text x="400" y="410" text-anchor="middle" font-family="sans-serif" font-size="26" fill="{dark}">{ptype}</text></svg>')
    with open(os.path.join(folder, name), "w", encoding="utf-8") as fh:
        fh.write(svg)


def seed_demo_data(db, cfg):
    rnd = random.Random(7)
    folder = cfg["UPLOAD_FOLDER"]
    os.makedirs(folder, exist_ok=True)
    demo_pw = cfg.get("DEMO_USER_PASS") or secrets.token_urlsafe(9)
    pw_hash = generate_password_hash(demo_pw)

    # ---- agents (+ logins)
    agents = []
    for i, (name, rate) in enumerate([("Sarah Mitchell", 2.0), ("David Okoye", 2.5), ("Priya Nair", 3.0), ("Tom Becker", 1.5)], 1):
        aid = db.execute("INSERT INTO agents (full_name, phone, email, address, license_no, joining_date, commission_rate) VALUES (?,?,?,?,?,?,?)",
                         (name, f"+1 555 010{i}", f"{name.split()[0].lower()}@agency.example", f"{10 + i} Market Street",
                          f"LIC-{1000 + i}", ago(600 - i * 70), rate)).lastrowid
        db.execute("INSERT INTO users (username, email, full_name, phone, license_no, password_hash, role, status, linked_agent_id) "
                   "VALUES (?,?,?,?,?,?, 'Agent','Active',?)",
                   (f"agent.{name.split()[0].lower()}", f"{name.split()[0].lower()}@agency.example", name, f"+1 555 010{i}",
                    f"LIC-{1000 + i}", pw_hash, aid))
        agents.append(aid)

    # ---- owners
    owners = [db.execute("INSERT INTO owners (full_name, phone, email, address, id_number, registration_date, notes) VALUES (?,?,?,?,?,?,?)",
                         (n, f"+1 555 02{i:02d}", f"{n.split()[0].lower()}.owner@example.com", f"{i * 7} Orchard Lane", f"ID-{5000 + i}",
                          ago(500 - i * 30), "Prefers email contact." if i % 2 else None)).lastrowid
              for i, n in enumerate(["Helen Carter", "Marcus Webb", "Aiko Tanaka", "Luis Fernandez", "Grace Mwangi", "Oliver Grant"], 1)]

    # ---- customers (first three also get portal logins)
    people = [("Alice Johnson", "Buyer", "Lakeview", "House", 250000, 600000), ("Brian Cho", "Tenant", "Old Town", "Apartment", 800, 2200),
              ("Carla Mendes", "Buyer", "Riverside", "Apartment", 150000, 400000), ("Daniel Reyes", "Both", "Hillcrest", None, 500, 500000),
              ("Eva Lindqvist", "Tenant", "Harbor District", "Office", 1000, 3500), ("Farid Hassan", "Buyer", "Greenfield", "Land", 60000, 250000),
              ("Grace Liu", "Buyer", "Old Town", "Shop", 100000, 350000), ("Hugo Martin", "Tenant", "Lakeview", "House", 1200, 3000),
              ("Ines Costa", "Buyer", "Riverside", "House", 300000, 800000), ("Jamal Brooks", "Tenant", "Greenfield", "Apartment", 700, 1800),
              ("Kira Novak", "Buyer", "Hillcrest", "Commercial building", 400000, 900000), ("Leo Park", "Both", None, None, None, None)]
    customers = []
    for i, (n, t, loc, pt, lo, hi) in enumerate(people):
        email = f"{n.split()[0].lower()}@mail.example"
        cid = db.execute("INSERT INTO customers (full_name, phone, email, address, customer_type, preferred_location, preferred_property_type, "
                         "min_budget, max_budget, requirements, registration_date, agent_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                         (n, f"+1 555 03{i:02d}", email, f"{i + 3} Willow Road", t, loc, pt, lo, hi,
                          "Needs parking and a quiet street." if i % 3 == 0 else None, ago(300 - i * 20), agents[i % 4])).lastrowid
        customers.append(cid)
        if i < 3:
            db.execute("INSERT INTO users (username, email, full_name, phone, password_hash, role, status, linked_customer_id) "
                       "VALUES (?,?,?,?,?, 'Customer','Active',?)", (f"customer.{n.split()[0].lower()}", email, n, f"+1 555 03{i:02d}", pw_hash, cid))
    # Pending registrations for the approval queue demo
    db.execute("INSERT INTO users (username, email, full_name, phone, password_hash, role, status) VALUES "
               "('new.customer','new.customer@mail.example','Nina Patel','+1 555 0400',?, 'Customer','Pending')", (pw_hash,))
    db.execute("INSERT INTO users (username, email, full_name, phone, license_no, password_hash, role, status) VALUES "
               "('new.agent','new.agent@agency.example','Victor Alvarez','+1 555 0401','LIC-2001',?, 'Agent','Pending')", (pw_hash,))

    # ---- properties
    sale_types, rent_types = ["House", "Apartment", "Land", "Commercial building", "Shop", "House"], ["Apartment", "Office", "Shop", "House"]
    props = []
    for i in range(24):
        rent = i % 3 == 2
        ptype = (rent_types if rent else sale_types)[(i // 3) % (4 if rent else 6)]
        area = {"Land": rnd.randint(3000, 9000), "Commercial building": rnd.randint(4000, 9000)}.get(ptype, rnd.randint(600, 3200))
        price = rnd.randrange(900, 3800, 50) if rent else rnd.randrange(90, 850, 5) * 1000
        beds = 0 if ptype in ("Land", "Shop", "Office", "Commercial building") else rnd.randint(1, 5)
        loc = AREAS[i % len(AREAS)]
        title = f"{ptype} in {loc}" + (" — to let" if rent else "")
        pid = db.execute(
            "INSERT INTO properties (title, property_type, category, owner_id, agent_id, location, address, description, price, area, bedrooms, bathrooms, floor, status, listing_date) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?, 'Available', ?)",
            (title, ptype, "For Rent" if rent else "For Sale", owners[i % 6], agents[i % 4], loc, f"{10 + i * 3} {loc} Avenue",
             f"A well-kept {ptype.lower()} in {loc}, close to transport, shops and schools. Viewings by appointment.",
             price, area, beds, max(0, beds - 1) or (1 if beds else 0), rnd.randint(0, 6) if ptype in ("Apartment", "Office") else 0,
             ago(rnd.randint(20, 300)))).lastrowid
        props.append((pid, rent, agents[i % 4], price))
        for j in range(2):
            fname = f"demo_{pid}_{j}.jpg"            # ready-made JPEG photos shipped in static/images/properties
            if not os.path.exists(os.path.join(folder, fname)):  # fall back to a generated SVG placeholder
                fname = f"demo_{pid}_{j}.svg"
                placeholder_svg(folder, fname, title, ptype, i + j)
            db.execute("INSERT INTO property_images (property_id, file_path, is_primary) VALUES (?,?,?)", (pid, fname, int(j == 0)))

    sale_props = [p for p in props if not p[1]]
    rent_props = [p for p in props if p[1]]

    # ---- sales (spread over the last 7 months, some partly paid)
    for n, (pid, _, aid, price) in enumerate(sale_props[:9]):
        buyer = customers[(n * 2 + 3) % len(customers)]
        when = ago(200 - n * 22)
        first = round(price * (1.0 if n % 3 == 0 else 0.4), 2)
        sid = tx.create_sale(db, pid, buyer, aid, when, price, first, rnd.choice(["Bank transfer", "Cash"]), "Demo sale")
        if n % 3 == 1:
            tx.record_payment(db, "Sale", sid, round(price * 0.6, 2), "Bank transfer", ago(max(1, 200 - n * 22 - 40)), remarks="Balance")
        if n < 4:
            commission_service.set_commission_status(db, db.execute("SELECT commission_id FROM commissions WHERE transaction_id=? AND transaction_type='Sale'", (sid,)).fetchone()[0], "Paid")

    # ---- rentals
    for n, (pid, _, aid, rent) in enumerate(rent_props[:5]):
        tenant = customers[(n + 1) % len(customers)]
        start = ago(150 - n * 25)
        end = (date.fromisoformat(start) + timedelta(days=365)).isoformat()
        rid = tx.create_rental(db, pid, tenant, aid, rent, rent * 2, start, end, "12-month lease, utilities excluded.", rent * 3, "Bank transfer")
        if n == 0:
            tx.record_payment(db, "Rental", rid, rent, "Bank transfer", ago(60), remarks="Monthly rent")
    tx.set_rental_status(db, db.execute("SELECT rental_id FROM rentals ORDER BY rental_id DESC LIMIT 1").fetchone()[0], "Completed")

    # ---- bookings on remaining sale properties
    remaining = sale_props[9:]
    for n, (pid, _, aid, price) in enumerate(remaining[:4]):
        cust = customers[(n + 5) % len(customers)]
        bid = tx.create_booking(db, pid, cust, aid, ago(12 - n * 3), round(price * 0.02, 2) if n < 2 else 0, "Pending", "Interested after viewing")
        if n == 0:
            tx.apply_booking_status(db, bid, "Confirmed")
            tx.record_payment(db, "Booking", bid, round(price * 0.01, 2), "Cash", ago(10), remarks="Deposit")
        elif n == 3:
            tx.apply_booking_status(db, bid, "Cancelled")

    # ---- visits: past (completed/cancelled) and upcoming (scheduled, no clashes)
    open_props = [p for p in props if db.execute("SELECT status FROM properties WHERE property_id=?", (p[0],)).fetchone()[0] == "Available"]
    for n in range(10):
        pid, _, aid, _ = open_props[n % len(open_props)]
        db.execute("INSERT INTO visits (customer_id, property_id, agent_id, visit_date, visit_time, status, notes) VALUES (?,?,?,?,?,?,?)",
                   (customers[n % len(customers)], pid, aid, ago(5 + n * 4), f"{9 + n % 8:02d}:00", "Cancelled" if n % 5 == 4 else "Completed", None))
    for n in range(6):
        pid, _, aid, _ = open_props[(n + 3) % len(open_props)]
        db.execute("INSERT INTO visits (customer_id, property_id, agent_id, visit_date, visit_time, status, notes) VALUES (?,?,?,?,?,'Scheduled',?)",
                   (customers[(n + 4) % len(customers)], pid, aid, ahead(1 + n * 2), f"{10 + n}:30", "Wants to see the garden." if n == 0 else None))

    # ---- storefront inquiries
    for n, (name, msg) in enumerate([("Mia Torres", "Is this still available for a viewing this weekend?"), ("Noah Evans", "Could you share the floor plan?")]):
        db.execute("INSERT INTO inquiries (property_id, name, email, phone, message) VALUES (?,?,?,?,?)",
                   (open_props[n][0], name, f"{name.split()[0].lower()}@mail.example", "+1 555 0500", msg))
    db.commit()

    print("-" * 64)
    print("  Demo data loaded. Demo logins (all share one password):")
    print("    agents:    agent.sarah, agent.david, agent.priya, agent.tom")
    print("    customers: customer.alice, customer.brian, customer.carla")
    print(f"    password:  {demo_pw}")
    print("  Pending registrations 'new.customer' and 'new.agent' await approval.")
    print("-" * 64)

#remove the demo data

'''
Remove-Item real_estate.db*
Remove-Item static\images\properties\demo_*
$env:SEED_DEMO_DATA="false"
$env:INITIAL_ADMIN_PASS="ChooseYourOwn123"
python app.py
'''

#add back the demo data
'''
Remove-Item real_estate.db*
$env:SEED_DEMO_DATA="true"
python app.py
'''

#update the admin password through powershell
'''
python -m flask --app app reset-password admin

'''