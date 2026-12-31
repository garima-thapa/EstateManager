import glob, json, os, re, shutil, sqlite3, urllib.parse, urllib.request

key = input("Paste your Pixabay API key and press Enter: ").strip()
folder = os.path.join("static", "images", "properties")
words = {"house": "house exterior", "apartment": "apartment building", "land": "empty land field",
         "shop": "shop front", "office": "office building", "commercial": "commercial building"}
found, used, count = {}, set(), 0

def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    return urllib.request.urlopen(req, timeout=30).read()

def photo(word):
    if word not in found:
        query = urllib.parse.urlencode({"key": key, "q": word, "image_type": "photo",
                 "orientation": "horizontal", "safesearch": "true", "per_page": 80})
        found[word] = json.loads(get("https://pixabay.com/api/?" + query))["hits"]
    for hit in found[word]:
        if hit["id"] not in used:
            used.add(hit["id"])
            return get(hit["webformatURL"])

for path in glob.glob("**/*.db", recursive=True):
    shutil.copy(path, path + ".before_photos")
    db = sqlite3.connect(path)
    tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    for table in tables:
        for col in [r[1] for r in db.execute(f'PRAGMA table_info("{table}")')]:
            rows = db.execute(f'SELECT rowid, "{col}" FROM "{table}" WHERE "{col}" LIKE ?', ("%demo_%.svg",)).fetchall()
            for rowid, value in rows:
                match = re.search(r"demo_(\d+)_\d+\.svg", value)
                if not match:
                    continue
                word = "house exterior"
                for idcol in ("property_id", "id"):
                    try:
                        r = db.execute(f"SELECT property_type FROM properties WHERE {idcol}=?", (match[1],)).fetchone()
                        if r:
                            word = next((v for k, v in words.items() if k in r[0].lower()), word)
                        break
                    except sqlite3.Error:
                        pass
                data = photo(word)
                if not data:
                    continue
                name = match[0].replace(".svg", ".jpg")
                with open(os.path.join(folder, name), "wb") as f:
                    f.write(data)
                db.execute(f'UPDATE "{table}" SET "{col}"=? WHERE rowid=?', (value.replace(match[0], name), rowid))
                count += 1
                print("Added", name)
    db.commit()
    db.close()
print("Done. Photos added:", count)
