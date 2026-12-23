#!/usr/bin/env python3
"""Compare a snapshot (latest.json or a downloaded backup) with the saved copy site/data/albums.json.

  python3 tools/check-snapshot.py https://<account>.blob.core.windows.net/catalog/latest.json
  python3 tools/check-snapshot.py C:/Downloads/albums-20261221-040000.json

Prints the album counts and which artist/album pairs are only on one side.
Uses only the standard library.
"""
import json
import sys
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SAVED = REPO / "site" / "data" / "albums.json"


def load(source: str):
    if source.startswith(("http://", "https://")):
        req = urllib.request.Request(source, headers={"User-Agent": "entckidu-check-snapshot"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))
    return json.loads(Path(source).read_text(encoding="utf-8"))


def pairs(rows):
    if not isinstance(rows, list):
        sys.exit("The file is not a JSON list of albums.")
    return {(r["artist"], r["album"]) for r in rows}


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    snap_rows = load(sys.argv[1])
    saved_rows = load(str(SAVED))
    snap, saved = pairs(snap_rows), pairs(saved_rows)

    print(f"snapshot: {len(snap_rows)} rows ({len(snap)} distinct albums)")
    print(f"saved copy ({SAVED.name}): {len(saved_rows)} rows ({len(saved)} distinct albums)")

    only_snap = sorted(snap - saved)
    only_saved = sorted(saved - snap)
    print(f"only in the snapshot: {len(only_snap)}")
    for a, b in only_snap[:20]:
        print(f"  + {a} - {b}")
    print(f"only in the saved copy: {len(only_saved)}")
    for a, b in only_saved[:20]:
        print(f"  - {a} - {b}")
    if len(only_snap) > 20 or len(only_saved) > 20:
        print("  (first 20 of each shown)")
    print("identical" if not only_snap and not only_saved else "differs (not necessarily a problem: the database may be newer)")


if __name__ == "__main__":
    main()
