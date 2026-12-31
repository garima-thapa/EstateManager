import glob, sqlite3

FACTOR = 20   # new price = old price x 20
agents = {"Sarah Mitchell": "Sita Sharma", "David Okoye": "Dipak Thapa",
          "Priya Nair": "Priya Shrestha", "Tom Becker": "Tek Bahadur Rai"}
owners = {"Helen Carter": "Hari Prasad Adhikari", "Marcus Webb": "Manoj Karki",
          "Aiko Tanaka": "Anita Gurung", "Luis Fernandez": "Laxman Bhandari",
          "Grace Mwangi": "Gita Poudel", "Oliver Grant": "Om Bahadur Magar"}
places = {"Riverside": "Kathmandu", "Hillcrest": "Lalitpur", "Old Town": "Bhaktapur",
          "Lakeview": "Pokhara", "Greenfield": "Chitwan", "Harbor District": "Butwal"}
money = ["price", "min_budget", "max_budget", "booking_amount", "sale_price", "amount_paid",
         "remaining_amount", "monthly_rent", "security_deposit", "amount", "commission_amount"]

for path in glob.glob("**/*.db", recursive=True):
    db = sqlite3.connect(path)
    tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    if "agents" not in tables:
        continue
    backup = sqlite3.connect(path + ".backup_names")
    db.backup(backup)
    backup.close()

    # prices and places: only once
    if db.execute("SELECT 1 FROM agents WHERE full_name='Sarah Mitchell'").fetchone():
        for t in tables:
            cols = [r[1] for r in db.execute(f"PRAGMA table_info({t})")]
            change = [c for c in cols if c in money]
            if change:
                db.execute(f"UPDATE {t} SET " + ", ".join(f"{c}={c}*{FACTOR}" for c in change))
            for c in ["title", "location", "address", "description", "preferred_location"]:
                if c in cols:
                    for old, new in places.items():
                        db.execute(f"UPDATE {t} SET {c}=REPLACE({c}, ?, ?)", (old, new))
        for old, new in agents.items():
            for t in ["agents", "users"]:
                db.execute(f"UPDATE {t} SET full_name=? WHERE full_name=?", (new, old))
        print("Agents, properties and prices changed.")
    else:
        print("Agents, properties and prices were already changed.")

    for old, new in owners.items():
        email = new.split()[0].lower() + ".owner@example.com"
        db.execute("UPDATE owners SET full_name=?, email=? WHERE full_name=?", (new, email, old))
    db.commit()
    db.close()
    print("Owners done:", path)
