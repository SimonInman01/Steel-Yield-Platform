"""The master catalogue: every section the shop could buy, with the names each
region calls it by, and the global material grades.

Loaded from two files: the master catalogue workbook (sheets Definitions and
Aliases) and the global material grade catalogue (CSV). A section is one
master definition - IPE200, UB310*32 - and each region has its own names for
it (aliases). A grade is one Global Grade ID - Y300_T+20_27J.AS.PLUS - with
the name each standard gives it (300PLUS) and the regions that use it.

The user picks their region. The steel catalogue's lines are tied to a master
section and a global grade, and shown by the region's names; a section or
grade read off a drawing is matched through every region's names, the user's
first, so a drawing from another region still finds its price.
"""

from __future__ import annotations

import csv
import io
import json
import math
import re
from datetime import datetime, timezone

from .db import DB
from .xlsx import sheets

SCHEMA = """
CREATE TABLE IF NOT EXISTS master_sections (
  name TEXT PRIMARY KEY, type TEXT NOT NULL, prefix TEXT DEFAULT '', dims TEXT NOT NULL,
  kg_per_m REAL);
CREATE TABLE IF NOT EXISTS master_aliases (
  norm TEXT NOT NULL, alias TEXT NOT NULL, region TEXT NOT NULL, name TEXT NOT NULL, loose TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS master_aliases_norm ON master_aliases(norm);
CREATE INDEX IF NOT EXISTS master_aliases_name ON master_aliases(name, region);
CREATE INDEX IF NOT EXISTS master_aliases_loose ON master_aliases(loose);
CREATE TABLE IF NOT EXISTS master_grades (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, norm TEXT NOT NULL, region TEXT, regions TEXT,
  category TEXT, yield_mpa REAL, uts_mpa REAL, standard TEXT, form TEXT, density REAL);
CREATE INDEX IF NOT EXISTS master_grades_norm ON master_grades(norm);
"""

#: The master's section types, as the shop says them.
TYPES = {"ProfileI": "I and H sections", "ProfileU": "Channels", "ProfileL": "Angles", "ProfileT": "Tees",
         "ProfileM": "Square and rectangular hollow", "ProfileRO": "Circular hollow",
         "ProfileRU": "Round bar", "ProfileB": "Flats and square bar", "ProfileSheet": "Plate and sheet"}
#: The master's type to the DSTV code the nest engine uses.
DSTV = {"ProfileI": "I", "ProfileU": "U", "ProfileL": "L", "ProfileT": "T", "ProfileM": "M",
        "ProfileRO": "RO", "ProfileRU": "RU", "ProfileB": "B", "ProfileSheet": "B"}
#: Regions of the master catalogue, by name.
REGIONS = {"UK": "United Kingdom", "USA_IMP": "United States (imperial)", "CA": "Canada", "AU": "Australia",
           "NZ": "New Zealand", "ZA": "South Africa", "IN": "India", "CN": "China", "JP": "Japan",
           "KR": "South Korea", "RU": "Russia", "NL": "Netherlands", "DE": "Germany", "AT": "Austria",
           "CH": "Switzerland", "ES": "Spain", "IT": "Italy", "SE": "Sweden", "NO": "Norway", "FI": "Finland",
           "EE": "Estonia", "HU": "Hungary", "PL": "Poland", "RO": "Romania"}
#: A section region to the region its grades are named in. Regions with no grade
#: names of their own see every grade.
GRADE_REGION = {"UK": "UK", "USA_IMP": "US", "CA": "CA", "AU": "AU", "NZ": "AU", "ZA": "ZA", "CN": "CN",
                "JP": "JP", **{r: "EU" for r in ("NL", "DE", "AT", "CH", "ES", "IT", "SE", "NO", "FI", "EE",
                                                "HU", "PL", "RO")}}
DIMS = {"Height": "h", "Width": "b", "Web Thickness": "tw", "Flange Thickness": "tf", "Leg Thickness": "t",
        "Root Radius": "r", "Toe Radius": "r2", "External Radius": "ro", "Internal Radius": "ri",
        "Flange Taper": "taper", "Outside Diameter": "d", "Thickness": "t"}


class MasterError(ValueError):
    pass


def norm(s) -> str:
    return re.sub(r"\s+", "", str(s or "")).upper()


def loose(s) -> str:
    """A name with its size separators made the same: SHS80X80X8 = SHS80*80*8."""
    return re.sub(r"(?<=\d)[X*/](?=\d)", "*", norm(s))


_SIZE = r"(\d+(?:[.,]\d+)?)"
_TWO_SIZES = re.compile(rf"[A-Z]+{_SIZE}[X*]{_SIZE}")          # FL100*8, FLA100*18
_FLAT = re.compile(rf"(?:FL|FLA|FLAT|FLB|BFL|FB|FLT){_SIZE}[X*]{_SIZE}")


def _two_sizes(pattern, name) -> tuple[float, float] | None:
    m = pattern.fullmatch(norm(name))
    return tuple(float(x.replace(",", ".")) for x in m.groups()) if m else None


def misnamed(alias, kind: str, dims: dict) -> bool:
    """A flat's name on a square bar. The master workbook lists FL100*8 as a name
    of the 100 square bar, which would weigh the flat at 78.5 kg/m, not 6.28."""
    if kind != "ProfileB" or not dims.get("h") or dims.get("h") != dims.get("b"):
        return False
    two = _two_sizes(_TWO_SIZES, alias)
    return bool(two) and two[0] != two[1]


def _f(v):
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def kg_per_m(kind: str, d: dict, density: float = 7850.0) -> float | None:
    """Mass per metre from the section's dimensions: the area of the shape,
    root fillets included, times the density. Tapered flanges are taken as
    parallel, so a tapered section reads within a few per cent."""
    h, b, tw, tf, t, r = (d.get(k) for k in ("h", "b", "tw", "tf", "t", "r"))
    r = r or 0.0
    a = None
    if kind == "ProfileI" and h and b and tw and tf:
        a = 2 * b * tf + (h - 2 * tf) * tw + (4 - math.pi) * r * r
    elif kind == "ProfileU" and h and b and tw and tf:
        a = 2 * b * tf + (h - 2 * tf) * tw + (2 - math.pi / 2) * r * r
    elif kind == "ProfileT" and h and b and tw and tf:
        a = b * tf + (h - tf) * tw + (2 - math.pi / 2) * r * r
    elif kind == "ProfileL" and h and b and t:
        a = t * (h + b - t) + (1 - math.pi / 4) * r * r
    elif kind == "ProfileM" and h and b and t:
        ro, ri = d.get("ro") or 0.0, d.get("ri") or 0.0
        a = 2 * t * (h + b - 2 * t) - (4 - math.pi) * (ro * ro - ri * ri)
    elif kind == "ProfileRO" and d.get("d") and t and t < d["d"] / 2:
        a = math.pi * t * (d["d"] - t)
    elif kind == "ProfileRU" and d.get("d"):
        a = math.pi * d["d"] ** 2 / 4
    elif kind == "ProfileB" and h and b:
        a = h * b
    return round(a * density / 1e6, 3) if a and a > 0 else None


class Master:
    def __init__(self, db: DB):
        self.db = db
        with db.tx() as c:
            cols = {r["name"] for r in c.execute("PRAGMA table_info(master_aliases)")}
            if cols and "loose" not in cols:
                c.execute("ALTER TABLE master_aliases ADD COLUMN loose TEXT NOT NULL DEFAULT ''")
            c.executescript(SCHEMA)
            stale = c.execute("SELECT rowid, alias FROM master_aliases WHERE loose = ''").fetchall()
            if stale:                                   # aliases loaded before loose names were kept
                c.executemany("UPDATE master_aliases SET loose = ? WHERE rowid = ?",
                              [(loose(r[1]), r[0]) for r in stale])
            wrong = [(r["rowid"],) for r in c.execute(      # loaded before flats' names were kept off square bars
                "SELECT a.rowid AS rowid, a.alias, s.type, s.dims FROM master_sections s "
                "JOIN master_aliases a ON a.name = s.name WHERE s.type = 'ProfileB'").fetchall()
                if misnamed(r["alias"], r["type"], json.loads(r["dims"]))]
            c.executemany("DELETE FROM master_aliases WHERE rowid = ?", wrong)

    # -- loading ------------------------------------------------------------------

    def load_sections(self, data: bytes) -> dict:
        try:
            got = sheets(data, {"Definitions", "Aliases"})
        except (ValueError, KeyError) as e:
            raise MasterError(str(e) or "That workbook could not be read.") from None
        if "Definitions" not in got or "Aliases" not in got:
            raise MasterError("The master catalogue workbook needs a Definitions sheet and an Aliases sheet.")
        head, *rows = got["Definitions"]
        col = {h: i for i, h in enumerate(head) if h}
        for need in ("CatalogueItemType", "Name"):
            if need not in col:
                raise MasterError(f"The Definitions sheet has no {need} column.")
        cell = lambda r, k: r[col[k]] if k in col and col[k] < len(r) else None
        secs = []
        for r in rows:
            name, kind = (cell(r, "Name") or "").strip(), (cell(r, "CatalogueItemType") or "").strip()
            if not name or kind not in TYPES:
                continue
            d = {}
            for k, short in DIMS.items():
                v = _f(cell(r, k))
                if v is not None:
                    d[short] = v
            secs.append((name, kind, cell(r, "Prefix") or "", json.dumps(d), kg_per_m(kind, d)))
        ahead, *arows = got["Aliases"]
        acol = {h: i for i, h in enumerate(ahead) if h}
        for need in ("DefinitionName", "Region", "Alias"):
            if need not in acol:
                raise MasterError(f"The Aliases sheet has no {need} column.")
        known = {s[0]: (s[1], json.loads(s[3])) for s in secs}
        aliases, seen = [], set()
        for r in arows:
            g = lambda k: (r[acol[k]] if acol[k] < len(r) else None) or ""
            name, region, alias = g("DefinitionName").strip(), g("Region").strip(), g("Alias").strip()
            if name in known and alias and (norm(alias), region, name) not in seen and not misnamed(alias, *known[name]):
                seen.add((norm(alias), region, name))
                aliases.append((norm(alias), alias, region, name, loose(alias)))
        if not secs:
            raise MasterError("No sections were found in the Definitions sheet.")
        with self.db.tx() as c:
            c.execute("DELETE FROM master_aliases")
            c.execute("DELETE FROM master_sections")
            c.executemany("INSERT OR REPLACE INTO master_sections VALUES(?,?,?,?,?)", secs)
            c.executemany("INSERT INTO master_aliases(norm, alias, region, name, loose) VALUES(?,?,?,?,?)", aliases)
        st = self._status()
        st["sections"] = {"count": len(secs), "aliases": len(aliases),
                          "loaded": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        self.db.set_setting("master", st)
        return st

    def load_grades(self, data: bytes) -> dict:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("latin-1")
        rows = list(csv.DictReader(io.StringIO(text)))
        need = ("Global Grade ID", "Source grade name")
        if not rows or any(k not in rows[0] for k in need):
            raise MasterError("The grade catalogue needs the columns Global Grade ID and Source grade name.")
        out = []
        for r in rows:
            gid, name = (r.get("Global Grade ID") or "").strip(), (r.get("Source grade name") or "").strip()
            if not gid or not name:
                continue
            out.append((gid, name, norm(name), r.get("Region") or "", r.get("Regions using this name") or "",
                        r.get("Category") or "", _f(r.get("Yield strength (MPa)")), _f(r.get("Ultimate strength (MPa)")),
                        r.get("Standard family") or "", r.get("Product form") or "", _f(r.get("Density")) or 7850.0))
        if not out:
            raise MasterError("No grades were found in that file.")
        with self.db.tx() as c:
            c.execute("DELETE FROM master_grades")
            c.executemany("INSERT OR REPLACE INTO master_grades VALUES(?,?,?,?,?,?,?,?,?,?,?)", out)
        st = self._status()
        st["grades"] = {"count": len(out), "loaded": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        self.db.set_setting("master", st)
        return st

    def _status(self) -> dict:
        return dict(self.db.settings().get("master") or {})

    def status(self) -> dict:
        s = self.db.settings()
        region = s.get("region") or ""
        return {**self._status(), "region": region, "regions": REGIONS, "types": TYPES,
                "loaded": bool(self.db.one("SELECT 1 AS x FROM master_sections LIMIT 1"))}

    def region(self) -> str:
        return self.db.settings().get("region") or ""

    # -- finding ------------------------------------------------------------------

    def section(self, designation, region: str | None = None) -> dict | None:
        """The master section a name means: the user's region's names first, then
        any region's, then the master's own name. A flat goes by FL, FB, FLAT ...
        as well as the master's FLT, width x thickness or the other way round."""
        n = norm(designation)
        if not n:
            return None
        region = self.region() if region is None else region
        hits = self.db.rows("SELECT name, region FROM master_aliases WHERE norm = ?", (n,)) \
            or self.db.rows("SELECT name, region FROM master_aliases WHERE loose = ?", (loose(n),))
        pick = next((h for h in hits if h["region"] == region), None) or (hits[0] if hits else None)
        name = pick["name"] if pick else None
        if not name:
            own = self.db.one("SELECT name, type, dims FROM master_sections WHERE upper(replace(name, ' ', '')) = ?", (n,))
            if own and not misnamed(n, own["type"], json.loads(own["dims"])):     # BFL1000*4 is listed 1000 square
                name = own["name"]
        if not name and (two := _two_sizes(_FLAT, n)):
            flat = f"FLT{max(two):g}*{min(two):g}"
            name = flat if self.db.one("SELECT 1 AS x FROM master_sections WHERE name = ?", (flat,)) else None
        return self.describe(name, region) if name else None

    def describe(self, name: str, region: str | None = None) -> dict | None:
        s = self.db.one("SELECT * FROM master_sections WHERE name = ?", (name,))
        if not s:
            return None
        region = self.region() if region is None else region
        own = self.db.rows("SELECT alias FROM master_aliases WHERE name = ? AND region = ? ORDER BY length(alias)",
                           (name, region)) if region else []
        s["dims"] = json.loads(s["dims"])
        s["alias"] = own[0]["alias"] if own else name
        s["in_region"] = bool(own)
        s["code"] = DSTV.get(s["type"], "")
        return s

    def search(self, q: str = "", kind: str = "", region: str | None = None, limit: int = 60) -> list[dict]:
        """Sections by any name, the region's own first."""
        region = self.region() if region is None else region
        n = norm(q)
        args: list = []
        sql = ("SELECT DISTINCT a.name FROM master_aliases a JOIN master_sections s ON s.name = a.name WHERE 1=1")
        if n:
            sql += " AND a.norm LIKE ?"
            args.append(f"%{n}%")
        if kind:
            sql += " AND s.type = ?"
            args.append(kind)
        if region:
            sql += " ORDER BY (a.region = ?) DESC, length(a.alias), a.alias"
            args.append(region)
        else:
            sql += " ORDER BY length(a.alias), a.alias"
        names = [r["name"] for r in self.db.rows(sql + " LIMIT ?", args + [limit * 3])]
        out, seen = [], set()
        for name in names:
            if name in seen:
                continue
            seen.add(name)
            out.append(self.describe(name, region))
            if len(out) >= limit:
                break
        return out

    def grades(self, region: str | None = None) -> list[dict]:
        """Grades named in the region (every grade where the region names none)."""
        region = self.region() if region is None else region
        rows = self.db.rows("SELECT * FROM master_grades ORDER BY category DESC, yield_mpa, name")
        g = GRADE_REGION.get(region)
        if g:
            mine = [r for r in rows if g in [x.strip() for x in (r["regions"] or r["region"] or "").split(",")]]
            if mine:
                return mine
        return rows

    def grade(self, name, region: str | None = None) -> dict | None:
        """The global grade a grade name means, the region's name first."""
        n = norm(name)
        if not n:
            return None
        hits = self.db.rows("SELECT * FROM master_grades WHERE norm = ? OR upper(id) = ?", (n, n))
        if not hits:
            return None
        g = GRADE_REGION.get(self.region() if region is None else region)
        return next((h for h in hits if g and g in (h["regions"] or "")), hits[0])
