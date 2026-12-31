import glob, shutil, sqlite3

path = "routes/auth.py"
code = open(path, encoding="utf-8").read()
if "admin_email_reset" in code:
    raise SystemExit("Already added.")

name, domain = input("Your Gmail: ").strip().lower().split("@")
email = name + "+admin@" + domain
for db_path in glob.glob("**/*.db", recursive=True):
    db = sqlite3.connect(db_path)
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='users'").fetchone():
        n = db.execute("UPDATE users SET email=? WHERE username='admin'", (email,)).rowcount
        db.commit()
        print("Admin accounts changed:", n)
    db.close()

shutil.copy(path, path + ".before_admin_email")
code += '''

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
'''
compile(code, path, "exec")
open(path, "w", encoding="utf-8").write(code)
print("Admin email reset added.")
