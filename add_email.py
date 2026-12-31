import re, shutil

path = "routes/users.py"
code = open(path, encoding="utf-8").read()
if "_mail_temp" in code:
    raise SystemExit("Already added.")
shutil.copy(path, path + ".before_email")

call = ""
def add(m):
    pad = m[1]
    who = 'u["username"]' if 'u[\'username\']' in m[0] else 'req["username"]'
    return f"{m[0]}\n{pad}_mail_temp({who}, temp)"

code, count = re.subn(r'^([ \t]+)flash\(f"Temporary password for .*$', add, code, flags=re.M)
code += '''

def _mail_temp(username, temp):
    from database import get_db
    from utils.mailer import send_temp_password
    row = get_db().execute("SELECT email FROM users WHERE username=?", (username,)).fetchone()
    try:
        send_temp_password(row["email"], temp)
        flash("The temporary password was also emailed to " + row["email"], "success")
    except Exception as error:
        print("Email error:", error)
        flash("Email could not be sent. Give the password to the user yourself.", "danger")
'''
compile(code, path, "exec")
open(path, "w", encoding="utf-8").write(code)
print("Email added in", count, "places")
