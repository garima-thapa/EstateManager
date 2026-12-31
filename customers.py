import glob, sqlite3

names = {"Alice Johnson": "Aasha Sharma", "Brian Cho": "Bikash Chaudhary",
         "Carla Mendes": "Kabita Maharjan", "Daniel Reyes": "Deepak Rijal",
         "Eva Lindqvist": "Ishwori Limbu", "Farid Hassan": "Prakash Yadav",
         "Grace Liu": "Gyanu Lama", "Hugo Martin": "Hemant Mahato",
         "Ines Costa": "Isha Basnet", "Jamal Brooks": "Jeevan Khadka",
         "Kira Novak": "Kiran Neupane", "Leo Park": "Lokendra Bista",
         "Nina Patel": "Nirmala Pandey", "Victor Alvarez": "Bishal Ghimire",
         "Mia Torres": "Mina Tamang", "Noah Evans": "Nabin Subedi"}

for path in glob.glob("**/*.db", recursive=True):
    db = sqlite3.connect(path)
    tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    count = 0
    for table, col in (("customers", "full_name"), ("users", "full_name"), ("inquiries", "name")):
        if table in tables:
            for old, new in names.items():
                count += db.execute(f"UPDATE {table} SET {col}=? WHERE {col}=?", (new, old)).rowcount
    db.commit()
    db.close()
    print(path, "names changed:", count)
