import os, smtplib
from email.message import EmailMessage

def send_temp_password(to, password):
    msg = EmailMessage()
    msg["Subject"] = "Your temporary password"
    msg["From"] = os.environ["MAIL_USER"]
    msg["To"] = to
    msg.set_content(f"Your temporary password is: {password}\nPlease log in and change it.")
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20) as server:
        server.login(os.environ["MAIL_USER"], os.environ["MAIL_PASS"])
        server.send_message(msg)
