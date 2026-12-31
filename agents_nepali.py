import sqlite3

agents = [("sarah", "sita", "Sita Sharma"), ("david", "dipak", "Dipak Thapa"),
          ("priya", "priya", "Priya Shrestha"), ("tom", "tek", "Tek Bahadur Rai")]
db = sqlite3.connect("real_estate.db")
for old, new, name in agents:
    a = (old + "@agency.example", new + "@agency.example")
    db.execute("UPDATE agents SET full_name=?, email=? WHERE email IN (?,?)", (name, a[1], *a))
    n = db.execute("UPDATE users SET full_name=?, username=? WHERE username IN (?,?)",
                   (name, "agent." + new, "agent." + old, "agent." + new)).rowcount
    db.execute("UPDATE users SET email=? WHERE email=?", (a[1], a[0]))
    print("agent." + new, name, "-", "changed" if n else "not found")
db.commit()
db.close()
