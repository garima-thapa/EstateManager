import glob, os, re, shutil

total = 0
for path in glob.glob("**/*.py", recursive=True) + glob.glob("templates/**/*.html", recursive=True):
    if path == "rupees.py":
        continue
    old = open(path, encoding="utf-8").read()
    if path.endswith(".py"):
        new, n = re.subn(r"\$(?=\{|%)", "Rs ", old)
    else:
        new, n = re.subn(r"""\$(?=\s*\{[{%]|\d|%|["']\s*[~+%])""", "Rs ", old)
    new, a = re.subn(r"\(\$\)", "(Rs)", new)
    new, b = re.subn(r"bi-currency-dollar", "bi-cash", new)
    if n + a + b:
        backup = os.path.join("currency_backup", path)
        os.makedirs(os.path.dirname(backup), exist_ok=True)
        shutil.copy(path, backup)
        open(path, "w", encoding="utf-8").write(new)
        print(path, n + a + b)
        total += n + a + b
print("Total changes:", total)
