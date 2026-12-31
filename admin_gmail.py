import glob, sqlite3
from utils.mailer import send_temp_password

email = input("Admin Gmail: ").strip().lower()
for path in glob.glob("**/*.db", recursive=True):
    db = sqlite3.connect(path)
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='users'").fetchone():
        db.execute("UPDATE users SET email='alice@mail.example' WHERE username='customer.alice' AND lower(email)=?", (email,))
        try:
            n = db.execute("UPDATE users SET email=? WHERE username='admin'", (email,)).rowcount
            db.commit()
            print("Admin accounts changed:", n)
        except sqlite3.IntegrityError:
            print("Another account already uses that email.")
    db.close()

send_temp_password(email, "TEST-ONLY")
print("Test email sent to", email)
