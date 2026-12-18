"""Updates the version label (bottom of every page) to the next version and today's date.

Run from the repo root before you commit a release:
    python3 tools/bump-version.py            v0.9.16 -> v0.9.17, date = today
    python3 tools/bump-version.py v0.10.0    set an exact version instead

It rewrites   <div class="version">v0.9.15<span>6 Dec 2026</span></div>
in every page of site/ that has one, so the three pages never disagree.
"""
import datetime, glob, re, sys

PAT = re.compile(r'(<div class="version">)v(\d+)\.(\d+)\.(\d+)(<span>)[^<]*(</span></div>)')
pages = sorted(glob.glob("site/*.html"))

# current version = the highest one found on any page
found = [tuple(map(int, m.groups()[1:4])) for p in pages
         for m in PAT.finditer(open(p, encoding="utf-8", newline="").read())]
if not found:
    sys.exit("No version label found in site/*.html - run this from the repo root.")
cur = max(found)

if len(sys.argv) > 1:
    new = tuple(int(x) for x in sys.argv[1].lstrip("v").split("."))
else:
    new = (cur[0], cur[1], cur[2] + 1)

today = datetime.date.today()
label = "v%d.%d.%d" % new
date = "%d %s %d" % (today.day, today.strftime("%b"), today.year)

for p in pages:
    s = open(p, encoding="utf-8", newline="").read()
    s2, n = PAT.subn(lambda m: "%s%s%s%s%s" % (m.group(1), label, m.group(5), date, m.group(6)), s)
    if n:
        open(p, "w", encoding="utf-8", newline="").write(s2)
        print("%-22s %s, %s" % (p, label, date))
print("v%d.%d.%d -> %s" % (cur + (label,)))
