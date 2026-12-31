import glob, sqlite3

email = input("Your Gmail: ").strip().lower()
for path in glob.glob("**/*.db", recursive=True):
    db = sqlite3.connect(path)
    try:
        n = db.execute("UPDATE users SET email=? WHERE username='customer.alice'", (email,)).rowcount
        db.commit()
        print("Accounts changed:", n)
    except sqlite3.Error as error:
        print("Could not change:", error)
    db.close()
