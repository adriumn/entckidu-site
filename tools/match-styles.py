"""Looks up genres and styles for the albums in site/data/albums.json
in a Discogs masters dump (CC0, https://data.discogs.com/).

Run:  python3 tools/match-styles.py <path to discogs_..._masters.xml.gz>
Writes tools/album-styles.json. Albums already listed there are not looked up again.
"""
import gzip, html, json, os, re, sys, unicodedata

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "tools", "album-styles.json")

def norm(t):
    t = unicodedata.normalize("NFKD", t.casefold())
    t = "".join(c for c in t if not unicodedata.combining(c)).replace("&", " and ")
    t = " ".join(re.sub(r"[^\w]+", " ", t.replace("'", "").replace("’", "")).split())
    return t[4:] if t.startswith("the ") else t

def artist_key(t):
    return norm(re.sub(r"\s*\(\d+\)$|\*$", "", t)).replace(" ", "")   # Discogs writes "Name (2)"

def artist_loose(t):
    """Ignores "and", "his", "the": "X & His Magic Band" = "X And The Magic Band"."""
    k = norm(re.sub(r"\s*\(\d+\)$|\*$", "", t))
    return "".join(w for w in k.split() if w not in ("and", "his", "the"))

def title_keys(title, artists):
    """The ways a title may be written, with a rank: 0 = as written, 1 = without text in
    brackets or without the artist's name in front ("Led Zeppelin III" = "III")."""
    keys = {}
    def add(k, rank):
        k = k.replace(" ", "")
        if k:
            keys[k] = min(rank, keys.get(k, rank))
    full = norm(title)
    add(full, 0)
    short = norm(re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", title))
    add(short, 1)
    add(norm(re.split(r" - |: ", title)[0]), 2)     # without a subtitle
    for name in artists:
        n = norm(name)
        for k in (full, short):
            if n and k.startswith(n + " "):
                add(k[len(n) + 1:], 1)
    return keys

TITLE = re.compile(r"<title>([^<]*)</title><data_quality>")
ARTISTS = re.compile(r"<artists>(.*?)</artists>", re.S)

def masters(path):
    rest = ""
    with gzip.open(path, "rt", encoding="utf-8") as f:
        while True:
            chunk = f.read(1 << 22)
            parts = (rest + chunk).split("<master id=")
            rest = parts.pop()
            yield from parts
            if not chunk:
                yield rest
                return

def main(path):
    dump = os.path.basename(path)
    with open(os.path.join(ROOT, "site", "data", "albums.json"), encoding="utf-8") as f:
        albums = json.load(f)
    done = {}
    if os.path.exists(OUT):
        with open(OUT, encoding="utf-8") as f:
            done = json.load(f)
    wanted = {}   # title key -> [(album key, artist keys, rank, part)]
    parts_of = {}
    for a in albums:
        key = a["artist"] + "|" + a["album"]
        old = done.get(key)
        if old and (old.get("discogsMaster") or old.get("notFoundIn") == dump):
            continue
        credits = [a["artist"]] + a["artists"]
        names = {artist_loose(n) for n in credits}
        if "variousartists" in names:
            names.add("various")
        # "A / B" is two albums on one record: the whole title first, then each half
        titles = [a["album"]]
        if " / " in a["album"]:
            titles += a["album"].split(" / ")
        parts_of[key] = len(titles)
        for part, title in enumerate(titles):
            for t, rank in title_keys(title, credits).items():
                wanted.setdefault(t, []).append((key, names, rank, part))
    best, count = {}, 0   # (album key, part) -> (score, entry)
    for block in masters(path):
        m = TITLE.search(block)
        if not m:
            continue
        count += 1
        credit = ARTISTS.search(block)
        if not credit:
            continue
        their_names = [html.unescape(n) for n in re.findall(r"<(?:name|anv)>([^<]*)</", credit.group(1))]
        title = html.unescape(m.group(1))
        theirs = None
        for t, their_rank in title_keys(title, their_names).items():
            for key, names, rank, part in wanted.get(t, ()):
                if theirs is None:
                    theirs = {artist_loose(n) for n in their_names}
                    # one band split in two, "Captain Beefheart" + "His Magic Band"
                    pairs = [(x[0] or x[1]) for x in (
                        (re.search(r"<anv>([^<]*)</", p), re.search(r"<name>([^<]*)</", p))
                        for p in re.findall(r"<artist>(.*?)</artist>", credit.group(1), re.S))
                        for x in [(x[0] and x[0].group(1), x[1] and x[1].group(1))] if x[0] or x[1]]
                    theirs.add("".join(artist_loose(html.unescape(n)) for n in pairs))
                if not names & theirs:
                    continue
                entry = {
                    "genres": [html.unescape(g) for g in re.findall(r"<genre>([^<]*)</genre>", block)],
                    "styles": [html.unescape(x) for x in re.findall(r"<style>([^<]*)</style>", block)],
                    "discogsMaster": int(re.match(r'"(\d+)"', block.lstrip()).group(1)),
                    "discogsTitle": title,
                }
                score = (-(rank + their_rank), bool(entry["styles"]), len(entry["styles"]))
                if (key, part) not in best or score > best[(key, part)][0]:
                    best[(key, part)] = (score, entry)
    found = {}
    for key, n in parts_of.items():
        if (key, 0) in best:
            found[key] = best[(key, 0)][1]
            continue
        halves = [best[(key, p)][1] for p in range(1, n) if (key, p) in best]
        if halves:
            found[key] = {f: list(dict.fromkeys(x for h in halves for x in h[f])) for f in ("genres", "styles")}
            found[key]["discogsMaster"] = halves[0]["discogsMaster"]
            found[key]["discogsTitle"] = " / ".join(h["discogsTitle"] for h in halves)
    for key in parts_of:
        done[key] = found.get(key) or {"genres": [], "styles": [], "discogsMaster": None, "notFoundIn": dump}
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        json.dump(done, f, ensure_ascii=False, indent=1, sort_keys=True)
    done_found = {k: v for k, v in done.items() if v.get("discogsMaster")}
    missing = [a["artist"] + "|" + a["album"] for a in albums if a["artist"] + "|" + a["album"] not in done_found]
    done = done_found
    styled = sum(1 for v in done.values() if v["styles"])
    many = sum(1 for v in done.values() if len(v["styles"]) > 1)
    print(count, "masters read")
    print("%d albums: %d matched, %d with a style, %d with 2 or more, %d not found"
          % (len(albums), len(done), styled, many, len(missing)))
    from collections import Counter
    print("top styles:", Counter(s for v in done.values() for s in v["styles"]).most_common(15))
    print("distinct styles:", len({s for v in done.values() for s in v["styles"]}))
    print("not found:", "; ".join(missing))

if __name__ == "__main__":
    main(sys.argv[1])
