"""Builds the album list from the captions in site/index.html (var records).

Writes:
  sql/002-seed-albums.sql  - fills dbo.Albums in Azure SQL (safe to run again)
  site/data/albums.json    - the saved copy the albums page shows when the database sleeps
  sql/006-artists.sql      - creates and fills dbo.Artists and dbo.AlbumArtists (run after 002)

  sql/007-sort-names.sql   - fills dbo.Artists.SortName, for filing people by family name (run after 006)
  sql/008-countries.sql    - creates and fills dbo.Countries and dbo.ArtistCountries (run after 006)
  site/data/covers.json    - one cover photo per album, for the artist pages

tools/sort-names.json lists the names that are not filed as written.
tools/artists.json says which cover texts stand for which artists; a text not
listed there is one artist.
tools/artist-countries.json gives each artist's countries of origin (where a band
formed, where a person was born) as two-letter codes.

Run after adding records:  python3 tools/make-albums.py
Then run sql/update.sql (all four scripts in one) in the portal Query editor.
"""
import json, os, re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Captions without "Artist – Album": how to split them
SPECIAL = {
    "Mark-Almond II": ("Mark-Almond", "Mark-Almond II"),
    "Formații rock 4": ("Various Artists", "Formații rock 4"),
    "Never Never Land": ("Various Artists", "Never Never Land"),
    "Experimental": ("Unknown", "Experimental"),
}

def albums():
    s = open(os.path.join(ROOT, "site", "index.html"), encoding="utf-8").read()
    a = s.index("var records = [")
    b = s.index("];", a)
    rows = re.findall(r'\[\s*"([^"]+\.jpg)"\s*,\s*"([^"]*)"', s[a:b])
    seen, out = set(), []
    for _file, caption in rows:
        if " – " in caption:
            artist, album = caption.split(" – ", 1)
        else:
            artist, album = SPECIAL.get(caption, (caption, caption))   # self-titled
        artist, album = artist.strip(), album.strip()
        key = (artist.lower(), album.lower())
        if key not in seen:                     # LP + CD of the same album = one album
            seen.add(key)
            out.append((artist, album))
    out.sort(key=lambda x: (x[0].lower(), x[1].lower()))
    return out

def write_sql(rows):
    q = lambda t: "N'" + t.replace("'", "''") + "'"
    lines = ["-- 002: fill Albums from the captions on the music page (%d albums, doubles merged)." % len(rows),
             "-- Made by tools/make-albums.py. Safe to run again: albums already in the table are skipped.", ""]
    for i in range(0, len(rows), 150):
        lines.append("INSERT INTO dbo.Albums (Artist, Album)\nSELECT v.Artist, v.Album FROM (VALUES")
        lines.append(",\n".join("    (%s, %s)" % (q(a), q(b)) for a, b in rows[i:i + 150]))
        lines.append(") AS v(Artist, Album)\nWHERE NOT EXISTS (SELECT 1 FROM dbo.Albums a WHERE a.Artist = v.Artist AND a.Album = v.Album);\n")
    lines.append("SELECT COUNT(*) AS AlbumsInTable FROM dbo.Albums;")
    with open(os.path.join(ROOT, "sql", "002-seed-albums.sql"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")

def artists_for(rows):
    """The artists of each album, in the order they are listed (same order as rows)."""
    with open(os.path.join(ROOT, "tools", "artists.json"), encoding="utf-8") as f:
        listed = json.load(f)
    unused = sorted(set(listed) - {a for a, _ in rows})
    if unused:
        print("warning: in artists.json but on no album:", ", ".join(unused))
    spelling, out = {}, []   # the database ignores capitals, so keep one spelling per name
    for credit, _ in rows:
        names = []
        for name in listed.get(credit, [credit]):
            name = spelling.setdefault(name.strip().lower(), name.strip())
            if name not in names:
                names.append(name)
        out.append(names)
    return out

def write_artists_sql(rows, artists):
    q = lambda t: "N'" + t.replace("'", "''") + "'"
    links = [(credit, title, name, position)
             for (credit, title), names in zip(rows, artists)
             for position, name in enumerate(names, 1)]
    lines = [
        "-- 006: artists and which albums they are on (%d albums, %d links)." % (len(rows), len(links)),
        "-- Made by tools/make-albums.py. Run after 002. Safe to run again: the links are rebuilt.",
        "-- Run the whole file at once. dbo.Albums is not changed.", "",
        "SET XACT_ABORT ON;   -- any error undoes everything",
        "BEGIN TRANSACTION;", "",
        """IF OBJECT_ID(N'dbo.Artists', N'U') IS NULL
    CREATE TABLE dbo.Artists (
        Id    INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_Artists PRIMARY KEY,
        Name  NVARCHAR(200)     NOT NULL CONSTRAINT UQ_Artists_Name UNIQUE
    );

IF OBJECT_ID(N'dbo.AlbumArtists', N'U') IS NULL
    CREATE TABLE dbo.AlbumArtists (
        AlbumId   INT NOT NULL CONSTRAINT FK_AlbumArtists_Albums  REFERENCES dbo.Albums (Id) ON DELETE CASCADE,
        ArtistId  INT NOT NULL CONSTRAINT FK_AlbumArtists_Artists REFERENCES dbo.Artists (Id),
        Position  INT NOT NULL,
        CONSTRAINT PK_AlbumArtists PRIMARY KEY (AlbumId, ArtistId)
    );

CREATE TABLE #Links (Credit NVARCHAR(200), Title NVARCHAR(300), Name NVARCHAR(200), Position INT);
"""]
    for i in range(0, len(links), 500):
        lines.append("INSERT INTO #Links (Credit, Title, Name, Position) VALUES")
        lines.append(",\n".join("    (%s, %s, %s, %d)" % (q(c), q(t), q(n), p) for c, t, n, p in links[i:i + 500]) + ";\n")
    lines.append("""INSERT INTO dbo.Artists (Name)
SELECT DISTINCT l.Name FROM #Links l
WHERE NOT EXISTS (SELECT 1 FROM dbo.Artists a WHERE a.Name = l.Name);

DELETE FROM dbo.AlbumArtists;

INSERT INTO dbo.AlbumArtists (AlbumId, ArtistId, Position)
SELECT al.Id, ar.Id, l.Position
FROM #Links l
JOIN dbo.Albums  al ON al.Artist = l.Credit AND al.Album = l.Title
JOIN dbo.Artists ar ON ar.Name = l.Name;

DELETE FROM dbo.Artists
WHERE NOT EXISTS (SELECT 1 FROM dbo.AlbumArtists x WHERE x.ArtistId = dbo.Artists.Id);

DROP TABLE #Links;

IF EXISTS (SELECT 1 FROM sys.database_principals WHERE name = N'entckidu-web')
BEGIN
    GRANT SELECT ON OBJECT::dbo.Artists TO [entckidu-web];
    GRANT SELECT ON OBJECT::dbo.AlbumArtists TO [entckidu-web];
END;

COMMIT;

SELECT (SELECT COUNT(*) FROM dbo.Artists)      AS Artists,
       (SELECT COUNT(*) FROM dbo.AlbumArtists) AS Links,
       (SELECT COUNT(*) FROM dbo.Albums al
         WHERE NOT EXISTS (SELECT 1 FROM dbo.AlbumArtists x WHERE x.AlbumId = al.Id)) AS AlbumsWithoutArtist;""")
    with open(os.path.join(ROOT, "sql", "006-artists.sql"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    print("%d artists, %d links -> sql/006-artists.sql" % (len({n for names in artists for n in names}), len(links)))

def sort_names():
    with open(os.path.join(ROOT, "tools", "sort-names.json"), encoding="utf-8") as f:
        return json.load(f)

def write_sort_sql(artists):
    q = lambda t: "N'" + t.replace("'", "''") + "'"
    used = {n for names in artists for n in names}
    listed = sort_names()
    unused = sorted(set(listed) - used)
    if unused:
        print("warning: in sort-names.json but not an artist:", ", ".join(unused))
    rows = [(n, s) for n, s in listed.items() if n in used]
    lines = [
        "-- 007: the SortName of artists (%d are not filed as written)." % len(rows),
        "-- Made by tools/make-albums.py. Run after 006. Safe to run again. Run the whole file at once.", "",
        "IF COL_LENGTH(N'dbo.Artists', N'SortName') IS NULL",
        "    ALTER TABLE dbo.Artists ADD SortName NVARCHAR(200) NULL;", "",
        "CREATE TABLE #Sort (Name NVARCHAR(200), SortName NVARCHAR(200));",
        "INSERT INTO #Sort (Name, SortName) VALUES",
        ",\n".join("    (%s, %s)" % (q(n), q(s)) for n, s in rows) + ";", "",
        "-- EXEC: the new column can only be used by code that is read after it exists.",
        """EXEC (N'
    UPDATE a SET SortName = s.SortName
    FROM dbo.Artists a LEFT JOIN #Sort s ON s.Name = a.Name;

    SELECT COUNT(SortName) AS ArtistsWithSortName, COUNT(*) AS Artists FROM dbo.Artists;
');""", "",
        "DROP TABLE #Sort;"]
    with open(os.path.join(ROOT, "sql", "007-sort-names.sql"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    print("%d sort names -> sql/007-sort-names.sql" % len(rows))

COUNTRIES = {
    "AT": "Austria", "AU": "Australia", "BE": "Belgium", "CA": "Canada", "CH": "Switzerland",
    "CZ": "Czechia", "DE": "Germany", "ES": "Spain", "FI": "Finland", "FR": "France",
    "GB": "United Kingdom", "GR": "Greece", "HU": "Hungary", "IE": "Ireland", "IL": "Israel",
    "IS": "Iceland", "IT": "Italy", "LV": "Latvia", "NL": "Netherlands", "NO": "Norway", "PL": "Poland",
    "RO": "Romania", "RS": "Serbia", "SE": "Sweden", "SK": "Slovakia", "TM": "Turkmenistan",
    "TZ": "Tanzania", "US": "United States",
}

def write_countries_sql(artists):
    q = lambda t: "N'" + t.replace("'", "''") + "'"
    with open(os.path.join(ROOT, "tools", "artist-countries.json"), encoding="utf-8") as f:
        listed = json.load(f)
    used = {n for names in artists for n in names}
    unused = sorted(set(listed) - used)
    if unused:
        print("warning: in artist-countries.json but not an artist:", ", ".join(unused))
    missing = sorted(used - set(listed))
    if missing:
        print("no country yet:", ", ".join(missing))
    links = [(n, c, p) for n in sorted(listed) if n in used for p, c in enumerate(listed[n], 1)]
    codes = sorted({c for _, c, _ in links})
    lines = [
        "-- 008: countries of origin of artists (%d countries, %d links)." % (len(codes), len(links)),
        "-- Made by tools/make-albums.py. Run after 006. Safe to run again: the links are rebuilt.",
        "-- Run the whole file at once.", "",
        "SET XACT_ABORT ON;   -- any error undoes everything",
        "BEGIN TRANSACTION;", "",
        """IF OBJECT_ID(N'dbo.Countries', N'U') IS NULL
    CREATE TABLE dbo.Countries (
        Code  CHAR(2)       NOT NULL CONSTRAINT PK_Countries PRIMARY KEY,
        Name  NVARCHAR(100) NOT NULL CONSTRAINT UQ_Countries_Name UNIQUE
    );

IF OBJECT_ID(N'dbo.ArtistCountries', N'U') IS NULL
    CREATE TABLE dbo.ArtistCountries (
        ArtistId     INT     NOT NULL CONSTRAINT FK_ArtistCountries_Artists   REFERENCES dbo.Artists (Id) ON DELETE CASCADE,
        CountryCode  CHAR(2) NOT NULL CONSTRAINT FK_ArtistCountries_Countries REFERENCES dbo.Countries (Code),
        Position     INT     NOT NULL,
        CONSTRAINT PK_ArtistCountries PRIMARY KEY (ArtistId, CountryCode)
    );
""",
        "INSERT INTO dbo.Countries (Code, Name)",
        "SELECT v.Code, v.Name FROM (VALUES",
        ",\n".join("    ('%s', %s)" % (c, q(COUNTRIES[c])) for c in codes),
        ") AS v(Code, Name)",
        "WHERE NOT EXISTS (SELECT 1 FROM dbo.Countries c WHERE c.Code = v.Code);", "",
        "CREATE TABLE #Origin (Name NVARCHAR(200), CountryCode CHAR(2), Position INT);",
        "INSERT INTO #Origin (Name, CountryCode, Position) VALUES",
        ",\n".join("    (%s, '%s', %d)" % (q(n), c, p) for n, c, p in links) + ";", "",
        """DELETE FROM dbo.ArtistCountries;

INSERT INTO dbo.ArtistCountries (ArtistId, CountryCode, Position)
SELECT a.Id, o.CountryCode, o.Position
FROM #Origin o JOIN dbo.Artists a ON a.Name = o.Name;

DROP TABLE #Origin;

IF EXISTS (SELECT 1 FROM sys.database_principals WHERE name = N'entckidu-web')
BEGIN
    GRANT SELECT ON OBJECT::dbo.Countries TO [entckidu-web];
    GRANT SELECT ON OBJECT::dbo.ArtistCountries TO [entckidu-web];
END;

COMMIT;

SELECT (SELECT COUNT(*) FROM dbo.ArtistCountries) AS Links,
       (SELECT COUNT(*) FROM dbo.Artists a
         WHERE NOT EXISTS (SELECT 1 FROM dbo.ArtistCountries x WHERE x.ArtistId = a.Id)) AS ArtistsWithoutCountry;"""]
    with open(os.path.join(ROOT, "sql", "008-countries.sql"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    print("%d countries, %d links -> sql/008-countries.sql" % (len(codes), len(links)))

def write_covers(rows):
    """One photo per album (the first one listed), keyed by "cover text|album"."""
    s = open(os.path.join(ROOT, "site", "index.html"), encoding="utf-8").read()
    a = s.index("var records = [")
    first = {}
    for file, caption in re.findall(r'\[\s*"([^"]+\.jpg)"\s*,\s*"([^"]*)"', s[a:s.index("];", a)]):
        if " – " in caption:
            artist, album = caption.split(" – ", 1)
        else:
            artist, album = SPECIAL.get(caption, (caption, caption))
        first.setdefault((artist.strip().lower(), album.strip().lower()), file)
    covers = {a + "|" + b: first[(a.lower(), b.lower())] for a, b in rows}
    with open(os.path.join(ROOT, "site", "data", "covers.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(covers, f, ensure_ascii=False, separators=(",", ":"))
    print("%d covers -> site/data/covers.json" % len(covers))

def write_json(rows, artists):
    os.makedirs(os.path.join(ROOT, "site", "data"), exist_ok=True)
    listed = sort_names()
    with open(os.path.join(ROOT, "tools", "artist-countries.json"), encoding="utf-8") as f:
        origin = json.load(f)
    data = [{"artist": a, "album": b, "artists": n, "sortNames": [listed.get(x, x) for x in n],
             "countries": [origin.get(x, []) for x in n]}
            for (a, b), n in zip(rows, artists)]
    with open(os.path.join(ROOT, "site", "data", "albums.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))

def write_all_sql():
    """sql/update.sql: 002, 006, 007 and 008 in one file, to paste once into the portal's Query editor.
    No GO lines (the portal editor does not take them). One transaction: an error undoes everything."""
    # (file, where its own result query starts: left out, so only the counts at the end are shown)
    parts = [("002-seed-albums.sql", "SELECT COUNT(*) AS AlbumsInTable"),
             ("006-artists.sql", "SELECT (SELECT COUNT(*) FROM dbo.Artists)"),
             ("007-sort-names.sql", "    SELECT COUNT(SortName)"),
             ("008-countries.sql", "SELECT (SELECT COUNT(*) FROM dbo.ArtistCountries)")]
    lines = ["-- Everything to update the database, in one script (002, 006, 007, 008).",
             "-- Made by tools/make-albums.py. Safe to run again. Run the whole file at once.", "",
             "SET NOCOUNT ON;", "SET XACT_ABORT ON;   -- any error undoes everything", "BEGIN TRANSACTION;"]
    for name, result in parts:
        with open(os.path.join(ROOT, "sql", name), encoding="utf-8") as f:
            text = f.read()
        head, found, tail = text.partition("\n" + result)
        assert found, "result query not found in " + name
        rest = tail.split(";", 1)[1]           # what follows the result query
        lines += ["", "-- ===== %s =====" % name, head + rest.rstrip()]
    lines += ["", "COMMIT;", "",
              """SELECT (SELECT COUNT(*) FROM dbo.Albums)          AS Albums,
       (SELECT COUNT(*) FROM dbo.Artists)         AS Artists,
       (SELECT COUNT(*) FROM dbo.ArtistCountries) AS CountryLinks,
       (SELECT COUNT(*) FROM dbo.Artists a
         WHERE NOT EXISTS (SELECT 1 FROM dbo.ArtistCountries x WHERE x.ArtistId = a.Id)) AS ArtistsWithoutCountry;"""]
    with open(os.path.join(ROOT, "sql", "update.sql"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    print("all in one -> sql/update.sql")

if __name__ == "__main__":
    rows = albums()
    write_sql(rows)
    artists = artists_for(rows)
    write_artists_sql(rows, artists)
    write_sort_sql(artists)
    write_countries_sql(artists)
    write_covers(rows)
    write_json(rows, artists)
    print("%d albums -> sql/002-seed-albums.sql, site/data/albums.json" % len(rows))
    write_all_sql()
