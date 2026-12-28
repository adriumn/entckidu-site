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
sql/010-styles.sql fills genres and styles (run after 006). tools/album-styles.json holds what was
found in the Discogs dump, tools/main-styles.json and tools/fine-styles.json the hand-made choices.
tools/artist-countries.json gives each artist's countries of origin (where a band
formed, where a person was born) as two-letter codes.

Run after adding records:  python3 tools/make-albums.py
Then run sql/update.sql (all four scripts in one) in the portal Query editor.
"""
import glob, importlib.util, json, os, re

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
    "AT": "Austria", "AU": "Australia", "BA": "Bosnia and Herzegovina", "BE": "Belgium", "CA": "Canada", "CH": "Switzerland",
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

def look_up_styles(rows):
    """Looks up in the Discogs dump (folder "discogs" next to the repo) the albums not looked up yet."""
    dumps = sorted(glob.glob(os.path.join(os.path.dirname(ROOT), "discogs", "*masters.xml.gz")))
    path = os.path.join(ROOT, "tools", "album-styles.json")
    known = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            known = json.load(f)
    dump = os.path.basename(dumps[-1]) if dumps else None
    new = [a + "|" + b for a, b in rows
           if not (known.get(a + "|" + b, {}).get("discogsMaster") or (dump and known.get(a + "|" + b, {}).get("notFoundIn") == dump))]
    if not new:
        return
    if not dumps:
        print("warning: no Discogs dump found, %d albums not looked up" % len(new))
        return
    print("looking up %d albums in %s ..." % (len(new), dump))
    spec = importlib.util.spec_from_file_location("match_styles", os.path.join(ROOT, "tools", "match-styles.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.main(dumps[-1])

def styles_for(rows, artists):
    """Returns parents {style: parent}, artist links, album style links and album genre links.
    Discogs styles come from album-styles.json, main styles from main-styles.json,
    fine styles (and their parents) from fine-styles.json."""
    def load(name):
        with open(os.path.join(ROOT, "tools", name), encoding="utf-8") as f:
            return json.load(f)
    disc, mains, fine = load("album-styles.json"), load("main-styles.json"), load("fine-styles.json")
    parents, spelling = dict(fine["parents"]), {}
    def style(name):   # the database ignores capitals, so keep one spelling per name
        return spelling.setdefault(name.lower(), name)
    for child, parent in fine["parents"].items():
        style(child)
        if parent:
            style(parent)
    used = {n for names in artists for n in names}
    artist_links = []
    for name, v in mains.items():
        if name in used:
            by = v.get("source", "Claude")   # "Adi" where he chose the styles
            artist_links.append((name, style(v["main"]), 1, 1, by))
            artist_links += [(name, style(s), 0, i, by) for i, s in enumerate(v["also"], 2)]
    album_links, genre_links = [], []
    for (credit, title), names in zip(rows, artists):
        found = disc.get(credit + "|" + title, {})
        genre_links += [(credit, title, g, i) for i, g in enumerate(found.get("genres", []), 1)]
        links = {}   # style -> (is main, source)
        listed = next((n for n in names if n in mains), None)
        if listed:
            by = mains[listed].get("source", "Claude")
            links[style(mains[listed]["albums"].get(title, mains[listed]["main"]))] = (1, by)
            if by == "Adi":
                for s in mains[listed]["also"]:
                    links.setdefault(style(s), (0, by))
        finer = next((n for n in names if n in fine["artists"]), None)
        if finer:
            for s in fine["artists"][finer]["albums"].get(title, fine["artists"][finer]["styles"]):
                links.setdefault(style(s), (0, "Claude"))
        for s in found.get("styles", []):
            links.setdefault(style(s), (0, "Discogs"))
        album_links += [(credit, title, s, is_main, i, source)
                        for i, (s, (is_main, source)) in enumerate(links.items(), 1)]
    for name in spelling.values():
        parents.setdefault(name, None)
    return parents, artist_links, album_links, genre_links

def families():
    """The entry boxes of the styles page: {box: [main styles in it]}."""
    with open(os.path.join(ROOT, "tools", "style-families.json"), encoding="utf-8") as f:
        return json.load(f)

def album_styles(rows, artists):
    """Per album (credit, title): main style, the other styles; and the parents of all styles."""
    parents, _, album_links, _ = styles_for(rows, artists)
    out = {}
    for credit, title, name, is_main, _, _ in album_links:
        entry = out.setdefault((credit, title), {"style": None, "also": []})
        if is_main:
            entry["style"] = name
        else:
            entry["also"].append(name)
    return out, parents

def write_styles_json(rows, artists):
    """site/data/styles.json: the entry boxes and which style is under which."""
    styles, parents = album_styles(rows, artists)
    boxes = families()
    mapped = {s for names in boxes.values() for s in names}
    unmapped = sorted({v["style"] for v in styles.values() if v["style"]} - mapped)
    if unmapped:
        print("warning: main styles in no box of style-families.json (put under Other):", ", ".join(unmapped))
        boxes.setdefault("Other", []).extend(unmapped)
    without = [a + " – " + b for a, b in rows if not styles.get((a, b), {}).get("style")]
    if without:
        print("no main style (add the artist to tools/main-styles.json):", "; ".join(without))
    with open(os.path.join(ROOT, "site", "data", "styles.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump({"families": boxes, "parents": {k: v for k, v in sorted(parents.items()) if v}},
                  f, ensure_ascii=False, separators=(",", ":"))

def write_styles_sql(rows, artists):
    q = lambda t: "NULL" if t is None else "N'" + t.replace("'", "''") + "'"
    value = lambda v: str(v) if isinstance(v, int) else q(v)
    parents, artist_links, album_links, genre_links = styles_for(rows, artists)

    def insert(table, columns, data):
        return ["INSERT INTO %s (%s) VALUES\n" % (table, columns)
                + ",\n".join("    (%s)" % ", ".join(value(v) for v in r) for r in data[i:i + 500]) + ";"
                for i in range(0, len(data), 500)]

    lines = [
        "-- 010: genres and styles of albums and artists (%d styles, %d album links)." % (len(parents), len(album_links)),
        "-- Made by tools/make-albums.py. Run after 006. Safe to run again: the links are rebuilt.",
        "-- Run the whole file at once.", "",
        "SET XACT_ABORT ON;   -- any error undoes everything",
        "BEGIN TRANSACTION;", "",
        STYLE_TABLES,
        "CREATE TABLE #Style (Name NVARCHAR(100), Parent NVARCHAR(100));",
        "CREATE TABLE #ArtistStyle (Artist NVARCHAR(200), Style NVARCHAR(100), IsMain BIT, Position INT, Source NVARCHAR(20));",
        "CREATE TABLE #AlbumStyle (Credit NVARCHAR(200), Title NVARCHAR(300), Style NVARCHAR(100), IsMain BIT, Position INT, Source NVARCHAR(20));",
        "CREATE TABLE #AlbumGenre (Credit NVARCHAR(200), Title NVARCHAR(300), Genre NVARCHAR(100), Position INT);", ""]
    boxes = families()
    lines.append("CREATE TABLE #Family (Style NVARCHAR(100), Family NVARCHAR(50));")
    lines += insert("#Family", "Style, Family", [(s, box) for box, names in boxes.items() for s in names if s in parents])
    lines += insert("#Style", "Name, Parent", sorted(parents.items()))
    lines += insert("#ArtistStyle", "Artist, Style, IsMain, Position, Source", artist_links)
    lines += insert("#AlbumStyle", "Credit, Title, Style, IsMain, Position, Source", album_links)
    lines += insert("#AlbumGenre", "Credit, Title, Genre, Position", genre_links)
    lines.append(STYLE_FILL)
    with open(os.path.join(ROOT, "sql", "010-styles.sql"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    main_albums = sum(1 for x in album_links if x[3])
    print("%d styles, %d album style links, %d albums with a main style, %d genre links -> sql/010-styles.sql"
          % (len(parents), len(album_links), main_albums, len(genre_links)))

STYLE_TABLES = """IF OBJECT_ID(N'dbo.Styles', N'U') IS NULL
    CREATE TABLE dbo.Styles (
        Id        INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_Styles PRIMARY KEY,
        Name      NVARCHAR(100)     NOT NULL CONSTRAINT UQ_Styles_Name UNIQUE,
        ParentId  INT               NULL CONSTRAINT FK_Styles_Parent REFERENCES dbo.Styles (Id)
    );

IF COL_LENGTH(N'dbo.Styles', N'Family') IS NULL
    ALTER TABLE dbo.Styles ADD Family NVARCHAR(50) NULL;

IF OBJECT_ID(N'dbo.Genres', N'U') IS NULL
    CREATE TABLE dbo.Genres (
        Id    INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_Genres PRIMARY KEY,
        Name  NVARCHAR(100)     NOT NULL CONSTRAINT UQ_Genres_Name UNIQUE
    );

IF OBJECT_ID(N'dbo.ArtistStyles', N'U') IS NULL
    CREATE TABLE dbo.ArtistStyles (
        ArtistId  INT          NOT NULL CONSTRAINT FK_ArtistStyles_Artists REFERENCES dbo.Artists (Id) ON DELETE CASCADE,
        StyleId   INT          NOT NULL CONSTRAINT FK_ArtistStyles_Styles  REFERENCES dbo.Styles (Id),
        IsMain    BIT          NOT NULL,
        Position  INT          NOT NULL,
        Source    NVARCHAR(20) NOT NULL,
        CONSTRAINT PK_ArtistStyles PRIMARY KEY (ArtistId, StyleId)
    );

IF OBJECT_ID(N'dbo.AlbumStyles', N'U') IS NULL
    CREATE TABLE dbo.AlbumStyles (
        AlbumId   INT          NOT NULL CONSTRAINT FK_AlbumStyles_Albums REFERENCES dbo.Albums (Id) ON DELETE CASCADE,
        StyleId   INT          NOT NULL CONSTRAINT FK_AlbumStyles_Styles REFERENCES dbo.Styles (Id),
        IsMain    BIT          NOT NULL,
        Position  INT          NOT NULL,
        Source    NVARCHAR(20) NOT NULL,
        CONSTRAINT PK_AlbumStyles PRIMARY KEY (AlbumId, StyleId)
    );

IF OBJECT_ID(N'dbo.AlbumGenres', N'U') IS NULL
    CREATE TABLE dbo.AlbumGenres (
        AlbumId   INT NOT NULL CONSTRAINT FK_AlbumGenres_Albums REFERENCES dbo.Albums (Id) ON DELETE CASCADE,
        GenreId   INT NOT NULL CONSTRAINT FK_AlbumGenres_Genres REFERENCES dbo.Genres (Id),
        Position  INT NOT NULL,
        CONSTRAINT PK_AlbumGenres PRIMARY KEY (AlbumId, GenreId)
    );
"""

STYLE_FILL = """
INSERT INTO dbo.Styles (Name)
SELECT s.Name FROM #Style s
WHERE NOT EXISTS (SELECT 1 FROM dbo.Styles x WHERE x.Name = s.Name);

UPDATE x SET ParentId = p.Id
FROM dbo.Styles x
JOIN #Style s ON s.Name = x.Name
LEFT JOIN dbo.Styles p ON p.Name = s.Parent;

-- EXEC: the new column can only be used by code that is read after it exists.
EXEC (N'UPDATE x SET Family = f.Family FROM dbo.Styles x LEFT JOIN #Family f ON f.Style = x.Name;');

INSERT INTO dbo.Genres (Name)
SELECT DISTINCT g.Genre FROM #AlbumGenre g
WHERE NOT EXISTS (SELECT 1 FROM dbo.Genres x WHERE x.Name = g.Genre);

DELETE FROM dbo.ArtistStyles;
DELETE FROM dbo.AlbumStyles;
DELETE FROM dbo.AlbumGenres;

INSERT INTO dbo.ArtistStyles (ArtistId, StyleId, IsMain, Position, Source)
SELECT a.Id, s.Id, l.IsMain, l.Position, l.Source
FROM #ArtistStyle l
JOIN dbo.Artists a ON a.Name = l.Artist
JOIN dbo.Styles  s ON s.Name = l.Style;

INSERT INTO dbo.AlbumStyles (AlbumId, StyleId, IsMain, Position, Source)
SELECT al.Id, s.Id, l.IsMain, l.Position, l.Source
FROM #AlbumStyle l
JOIN dbo.Albums al ON al.Artist = l.Credit AND al.Album = l.Title
JOIN dbo.Styles s  ON s.Name = l.Style;

INSERT INTO dbo.AlbumGenres (AlbumId, GenreId, Position)
SELECT al.Id, g.Id, l.Position
FROM #AlbumGenre l
JOIN dbo.Albums al ON al.Artist = l.Credit AND al.Album = l.Title
JOIN dbo.Genres g  ON g.Name = l.Genre;

DROP TABLE #Family;
DROP TABLE #Style;
DROP TABLE #ArtistStyle;
DROP TABLE #AlbumStyle;
DROP TABLE #AlbumGenre;

IF EXISTS (SELECT 1 FROM sys.database_principals WHERE name = N'entckidu-web')
BEGIN
    GRANT SELECT ON OBJECT::dbo.Styles TO [entckidu-web];
    GRANT SELECT ON OBJECT::dbo.Genres TO [entckidu-web];
    GRANT SELECT ON OBJECT::dbo.ArtistStyles TO [entckidu-web];
    GRANT SELECT ON OBJECT::dbo.AlbumStyles TO [entckidu-web];
    GRANT SELECT ON OBJECT::dbo.AlbumGenres TO [entckidu-web];
END;

COMMIT;

SELECT (SELECT COUNT(*) FROM dbo.Styles)      AS Styles,
       (SELECT COUNT(*) FROM dbo.AlbumStyles) AS AlbumStyleLinks,
       (SELECT COUNT(*) FROM dbo.AlbumStyles WHERE IsMain = 1) AS AlbumsWithMainStyle;"""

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
    styles, _ = album_styles(rows, artists)
    data = [{**styles.get((a, b), {"style": None, "also": []}), "artist": a, "album": b, "artists": n, "sortNames": [listed.get(x, x) for x in n],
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
             ("008-countries.sql", "SELECT (SELECT COUNT(*) FROM dbo.ArtistCountries)"),
             ("010-styles.sql", "SELECT (SELECT COUNT(*) FROM dbo.Styles)")]
    lines = ["-- Everything to update the database, in one script (002, 006, 007, 008, 010).",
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
         WHERE NOT EXISTS (SELECT 1 FROM dbo.ArtistCountries x WHERE x.ArtistId = a.Id)) AS ArtistsWithoutCountry,
       (SELECT COUNT(*) FROM dbo.Styles)          AS Styles,
       (SELECT COUNT(*) FROM dbo.AlbumStyles)     AS AlbumStyleLinks,
       (SELECT COUNT(*) FROM dbo.AlbumStyles WHERE IsMain = 1) AS AlbumsWithMainStyle;"""]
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
    write_json(rows, artists)      # the lookup reads the album list from albums.json ...
    look_up_styles(rows)
    write_json(rows, artists)      # ... which then gets the styles just found
    write_styles_json(rows, artists)
    print("%d albums -> sql/002-seed-albums.sql, site/data/albums.json" % len(rows))
    write_styles_sql(rows, artists)
    write_all_sql()
