import glob, sqlite3
from werkzeug.security import check_password_hash

pw = input("Paste the emailed password: ")
for path in glob.glob("**/*.db", recursive=True):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='users'").fetchone():
        for u in db.execute("SELECT * FROM users WHERE role='Admin'"):
            print("Database:", path)
            print("Username:", u["username"], "| Status:", u["status"])
            print("Password matches:", check_password_hash(u["password_hash"], pw.strip()))
    db.close()
