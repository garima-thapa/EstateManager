import re

lines = open("config.py", encoding="utf-8").read().split("\n")
for i, line in enumerate(lines):
    if "CURRENCY" in line:
        lines[i] = re.sub(r"""(["'])\$\1""", '"Rs "', line)
        print(lines[i].strip())
open("config.py", "w", encoding="utf-8").write("\n".join(lines))
