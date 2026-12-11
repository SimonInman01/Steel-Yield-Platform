"""The steel catalogue: what each section costs, by item and grade.

Each line is one section in one grade - UB310*40 in 300PLUS - priced per tonne
by default or per metre where that is how it is bought, with the stock lengths
held and any premium on a length (a 15 m bar dearer than a 12 m one). Prices
are COST, in the rates file's currency, like every other rate; the quote adds
its markup on top.

A quote prices each part's steel from here where the catalogue holds its
section and grade: by weight or by length at the base price, plus the premium
of the shortest stock length the part can be cut from. Anything the catalogue
does not hold falls back to the rates file, and says so.

Where the master catalogue is loaded (quoting/master.py), every line is tied
to a master section and a global grade: a line is stored under the master's
name for its section (UB310*32, RSA100*100*8) and grade, and shown under the
user's region's names. A section or grade from a drawing, in any region's
name, finds the same line.
"""

from __future__ import annotations

import csv
import io
import re

from .db import DB

BASES = ("tonne", "metre")


class CatalogueError(ValueError):
    pass


def norm(designation: str) -> str:
    return re.sub(r"\s+", "", str(designation or "")).upper()


def _num(v, what, allow_none=True):
    if v in (None, ""):
        if allow_none:
            return None
        raise CatalogueError(f"Enter {what}.")
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise CatalogueError(f"{what.capitalize()} must be a number.") from None
    if x < 0:
        raise CatalogueError(f"{what.capitalize()} cannot be negative.")
    return x


class Catalogue:
    def __init__(self, db: DB, master=None):
        self.db = db
        self.master = master

    def canon(self, designation, grade) -> dict:
        """A section and grade as the catalogue stores them: the master's names
        where the master knows them, else as written."""
        sec = self.master.section(designation) if self.master else None
        g = self.master.grade(grade) if self.master and (grade or "").strip() else None
        return {"designation": norm(sec["name"]) if sec else norm(designation),
                "section": sec["name"] if sec else "", "kg_per_m": sec["kg_per_m"] if sec else None,
                "prefix": (sec["prefix"] or "").upper() if sec else "",
                "grade": g["name"].upper() if g else (grade or "").strip().upper(), "grade_id": g["id"] if g else ""}

    def relink(self) -> int:
        """Tie lines saved before the master was loaded to its sections and
        grades. A line whose master form is already in the catalogue is left."""
        n = 0
        for r in self.db.rows("SELECT * FROM catalogue"):
            c = self.canon(r["designation"], r["grade"])
            if (c["designation"], c["grade"], c["section"], c["grade_id"]) == \
                    (r["designation"], r["grade"], r["section"], r["grade_id"]):
                continue
            try:
                with self.db.tx() as x:
                    x.execute("UPDATE catalogue SET designation=?, grade=?, section=?, grade_id=?, "
                              "kg_per_m=coalesce(kg_per_m, ?) WHERE id=?",
                              (c["designation"], c["grade"], c["section"], c["grade_id"], c["kg_per_m"], r["id"]))
                n += 1
            except Exception as exc:                       # the master form is already a line
                if "UNIQUE" not in str(exc):
                    raise
        return n

    # -- reading ------------------------------------------------------------------

    def items(self, q: str = "") -> list[dict]:
        rows = self.db.rows("SELECT * FROM catalogue ORDER BY family, designation, grade")
        lengths = self.db.rows("SELECT * FROM stock_lengths ORDER BY length_mm")
        by: dict = {}
        for L in lengths:
            by.setdefault(L["item_id"], []).append(L)
        out = []
        needle = (q or "").strip().upper()
        region = self.master.region() if self.master else ""
        for r in rows:
            r["lengths"] = by.get(r["id"], [])
            # Shown by the region's own name for the section, where it has one.
            m = self.master.describe(r["section"], region) if self.master and r["section"] else None
            r["name"] = m["alias"] if m else r["designation"]
            r["section_type"] = m["type"] if m else ""
            r["in_region"] = bool(m and m["in_region"])
            r["master_kg_per_m"] = m["kg_per_m"] if m else None
            if needle and needle not in f"{r['name']} {r['designation']} {r['grade']} {r['family']} {r['grade_id']}".upper():
                continue
            out.append(r)
        return out

    def find(self, designation: str, grade: str) -> dict | None:
        c = self.canon(designation, grade)
        d, g = c["designation"], c["grade"]
        hit = self.db.one("SELECT * FROM catalogue WHERE designation = ? AND upper(grade) = ?", (d, g)) \
            or (c["grade_id"] and self.db.one("SELECT * FROM catalogue WHERE designation = ? AND grade_id = ?",
                                              (d, c["grade_id"]))) \
            or self.db.one("SELECT * FROM catalogue WHERE designation = ? AND grade = ''", (d,))
        if hit:
            hit["lengths"] = self.db.rows(
                "SELECT * FROM stock_lengths WHERE item_id = ? ORDER BY length_mm", (hit["id"],))
        return hit

    # -- changing -----------------------------------------------------------------

    def save(self, item: dict) -> dict:
        if not norm(item.get("designation")):
            raise CatalogueError("Enter the section, e.g. UB310*40.")
        cn = self.canon(item.get("designation"), item.get("grade"))
        d, grade = cn["designation"], cn["grade"]
        basis = item.get("basis") or "tonne"
        if basis not in BASES:
            raise CatalogueError("Price per tonne or per metre.")
        price = _num(item.get("price"), "the price")
        kgm = _num(item.get("kg_per_m"), "the mass per metre")
        if kgm is None:
            kgm = cn["kg_per_m"]                         # the master's, from the section's sizes
        fam = (item.get("family") or cn["prefix"] or re.match(r"[A-Z]*", d).group(0) or "").upper()
        with self.db.tx() as c:
            if item.get("id"):
                c.execute("""UPDATE catalogue SET designation=?, family=?, grade=?, basis=?, price=?,
                             kg_per_m=?, notes=?, section=?, grade_id=?, updated=datetime('now') WHERE id=?""",
                          (d, fam, grade, basis, price, kgm, item.get("notes") or "", cn["section"], cn["grade_id"],
                           int(item["id"])))
                iid = int(item["id"])
            else:
                try:
                    cur = c.execute("""INSERT INTO catalogue(designation, family, grade, basis, price,
                                       kg_per_m, notes, section, grade_id, updated) VALUES(?,?,?,?,?,?,?,?,?,datetime('now'))""",
                                    (d, fam, grade, basis, price, kgm, item.get("notes") or "", cn["section"], cn["grade_id"]))
                except Exception as exc:
                    if "UNIQUE" in str(exc):
                        raise CatalogueError(f"{d} {grade} is already in the catalogue.") from None
                    raise
                iid = cur.lastrowid
            if "lengths" in item:
                c.execute("DELETE FROM stock_lengths WHERE item_id = ?", (iid,))
                for L in item["lengths"] or []:
                    mm = _num(L.get("length_mm"), "the stock length", allow_none=False)
                    if mm <= 0:
                        raise CatalogueError("A stock length must be more than 0.")
                    c.execute("INSERT OR REPLACE INTO stock_lengths(item_id, length_mm, premium, available) "
                              "VALUES(?,?,?,?)", (iid, mm, _num(L.get("premium"), "the premium") or 0,
                                                 1 if L.get("available", True) else 0))
        return next(i for i in self.items() if i["id"] == iid)

    def remove(self, ids: list[int]) -> int:
        with self.db.tx() as c:
            n = 0
            for i in ids:
                n += c.execute("DELETE FROM catalogue WHERE id = ?", (int(i),)).rowcount
            return n

    def bulk(self, ids: list[int], action: str, value=None, premium=None) -> int:
        """One change to many lines: set_price, adjust_percent, set_basis,
        add_length, remove_length, available, unavailable."""
        ids = [int(i) for i in ids]
        if not ids:
            raise CatalogueError("Select the lines to change.")
        marks = ",".join("?" * len(ids))
        with self.db.tx() as c:
            if action == "set_price":
                v = _num(value, "the price", allow_none=False)
                c.execute(f"UPDATE catalogue SET price=?, updated=datetime('now') WHERE id IN ({marks})", (v, *ids))
            elif action == "adjust_percent":
                v = _num(abs(float(value or 0)), "the percentage") * (1 if float(value or 0) >= 0 else -1)
                c.execute(f"UPDATE catalogue SET price=round(price*(1+?/100.0), 2), updated=datetime('now') "
                          f"WHERE id IN ({marks}) AND price IS NOT NULL", (v, *ids))
            elif action == "set_basis":
                if value not in BASES:
                    raise CatalogueError("Price per tonne or per metre.")
                c.execute(f"UPDATE catalogue SET basis=?, updated=datetime('now') WHERE id IN ({marks})", (value, *ids))
            elif action == "add_length":
                mm = _num(value, "the stock length", allow_none=False)
                pr = _num(premium, "the premium") or 0
                for i in ids:
                    c.execute("INSERT INTO stock_lengths(item_id, length_mm, premium, available) VALUES(?,?,?,1) "
                              "ON CONFLICT(item_id, length_mm) DO UPDATE SET premium=excluded.premium, available=1",
                              (i, mm, pr))
            elif action == "remove_length":
                mm = _num(value, "the stock length", allow_none=False)
                c.execute(f"DELETE FROM stock_lengths WHERE length_mm=? AND item_id IN ({marks})", (mm, *ids))
            elif action in ("available", "unavailable"):
                mm = _num(value, "the stock length", allow_none=False)
                c.execute(f"UPDATE stock_lengths SET available=? WHERE length_mm=? AND item_id IN ({marks})",
                          (1 if action == "available" else 0, mm, *ids))
            else:
                raise CatalogueError(f"Unknown change {action!r}.")
        return len(ids)

    def seed_from_quotes(self, default_lengths=(6000.0, 9000.0, 12000.0)) -> int:
        """Add every section and grade the quotes use that the catalogue lacks,
        with no price yet (so nothing is priced from a guess)."""
        used = self.db.rows("""SELECT profile, grade, max(kg_per_m) AS kgm, max(family) AS family
                               FROM bill_lines WHERE line='PART' AND profile <> ''
                               GROUP BY profile, grade""")
        n = 0
        for u in used:
            if self.find(u["profile"], u["grade"] or ""):
                continue
            if norm(u["profile"]).startswith(("PLT", "PL", "FL", "BL")):
                continue                                  # plate is not bought in lengths
            if u["kgm"] is None and (u["family"] or "").upper() in ("", "SO", "RU", "BOLT", "NUT"):
                continue                                  # a fitting (nut, stud), not a section
            self.save({"designation": u["profile"], "grade": u["grade"] or "", "family": u["family"],
                       "kg_per_m": u["kgm"], "basis": "tonne", "price": None,
                       "lengths": [{"length_mm": L, "premium": 0} for L in default_lengths]})
            n += 1
        return n

    # -- CSV ------------------------------------------------------------------------

    COLS = ["designation", "grade", "family", "basis", "price", "kg_per_m", "lengths", "notes"]

    def export_csv(self) -> bytes:
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";")
        w.writerow(self.COLS)
        for i in self.items():
            lengths = " ".join(f"{L['length_mm']:g}" + (f"+{L['premium']:g}" if L["premium"] else "")
                               + ("" if L["available"] else "(n/a)") for L in i["lengths"])
            w.writerow([i["designation"], i["grade"], i["family"], i["basis"],
                        "" if i["price"] is None else i["price"],
                        "" if i["kg_per_m"] is None else i["kg_per_m"], lengths, i["notes"]])
        return ("﻿" + buf.getvalue()).encode("utf-8")

    def _parse(self, data) -> tuple[list[dict], list[str]]:
        """Lines of a CSV laid out like the export. Lengths are written
        ``6000 12000+40 15000+60(n/a)``: length, premium, availability."""
        text = data.decode("utf-8-sig") if isinstance(data, bytes) else str(data).lstrip("\ufeff")
        delim = ";" if text.count(";") >= text.count(",") else ","
        items, errors, seen = [], [], set()
        for n, r in enumerate(csv.DictReader(io.StringIO(text), delimiter=delim), 2):
            r = {(k or "").strip().lower(): (v or "").strip() for k, v in r.items()}
            try:
                d = norm(r.get("designation"))
                if not d:
                    raise CatalogueError("no section")
                g = (r.get("grade") or "").upper()
                if (d, g) in seen:
                    raise CatalogueError(f"{d} {g} is in the file twice")
                seen.add((d, g))
                basis = (r.get("basis") or "tonne").lower()
                if basis not in BASES:
                    raise CatalogueError(f"basis {basis!r} is not tonne or metre")
                item = {"designation": d, "grade": g, "family": r.get("family") or "",
                        "basis": basis, "price": _num(r.get("price"), "the price"),
                        "kg_per_m": _num(r.get("kg_per_m"), "the mass per metre"),
                        "notes": r.get("notes") or "", "line": n}
                if "lengths" in r:
                    item["lengths"] = []
                    for tok in (r.get("lengths") or "").split():
                        m = re.fullmatch(r"(\d+(?:\.\d+)?)(?:\+(\d+(?:\.\d+)?))?(\(n/a\))?", tok)
                        if not m:
                            raise CatalogueError(f"cannot read length {tok!r}")
                        item["lengths"].append({"length_mm": float(m.group(1)),
                                                "premium": float(m.group(2) or 0),
                                                "available": 0 if m.group(3) else 1})
                items.append(item)
            except CatalogueError as exc:
                errors.append(f"line {n}: {exc}")
        return items, errors

    def key(self, designation, grade) -> str:
        c = self.canon(designation, grade)
        return f"{c['designation']}|{c['grade']}"

    def import_preview(self, data) -> dict:
        """What an import would do, line by line, before anything is saved:
        new items, items whose price, basis, mass or lengths change, items
        the same as now, and catalogue items the file does not have."""
        items, errors = self._parse(data)
        have = {self.key(i["designation"], i["grade"]): i for i in self.items()}
        rows, in_file = [], set()
        for it in items:
            k = self.key(it["designation"], it["grade"])
            in_file.add(k)
            old = have.get(k)
            row = {"key": k, "designation": it["designation"], "grade": it["grade"], "new": _show(it)}
            if not old:
                row.update(action="add", changes=[])
            else:
                changes = [f for f in ("basis", "price", "kg_per_m", "family", "notes")
                           if (it.get(f) or None) != (old.get(f) or None) and not (f == "family" and not it.get(f))]
                if "lengths" in it and _lengths(it["lengths"]) != _lengths(old["lengths"]):
                    changes.append("lengths")
                row.update(action="change" if changes else "same", changes=changes, old=_show(old), id=old["id"])
            rows.append(row)
        for k, old in have.items():
            if k not in in_file:
                rows.append({"key": k, "action": "remove", "designation": old["designation"],
                             "grade": old["grade"], "old": _show(old), "id": old["id"], "changes": []})
        count = {a: sum(1 for r in rows if r["action"] == a) for a in ("add", "change", "same", "remove")}
        return {"rows": rows, "errors": errors, "count": count}

    def import_apply(self, data, accept: list[str], remove: list[int]) -> dict:
        """Add or change the chosen lines from the file; delete the chosen
        catalogue lines the file does not have. Nothing else is touched."""
        items, errors = self._parse(data)
        want = set(accept or [])
        added = changed = 0
        for it in items:
            k = self.key(it["designation"], it["grade"])
            if k not in want:
                continue
            old = self.find(it["designation"], it["grade"])
            if old and self.key(old["designation"], old["grade"]) == k:
                it = {**it, "id": old["id"], "family": it["family"] or old["family"]}
                changed += 1
            else:
                added += 1
            self.save(it)
        removed = self.remove(remove or [])
        return {"added": added, "changed": changed, "removed": removed, "errors": errors}

    def import_csv(self, data: bytes) -> dict:
        """Add every new line and apply every change; remove nothing."""
        p = self.import_preview(data)
        r = self.import_apply(data, [x["key"] for x in p["rows"] if x["action"] in ("add", "change")], [])
        return {"added": r["added"], "updated": r["changed"], "errors": r["errors"]}

    # -- pricing --------------------------------------------------------------------

    def price_steel(self, row: dict) -> dict | None:
        """Cost of one part line's steel from the catalogue, or None where the
        catalogue does not price it."""
        hit = self.find(row.get("profile"), row.get("grade"))
        if not hit or hit["price"] is None:
            return None
        qty = _f(row.get("qty_total")) or 0
        L = _f(row.get("length_mm"))
        kg = _f(row.get("kg_total"))
        stock = [s for s in hit["lengths"] if s["available"]]
        fits = [s for s in stock if L is None or s["length_mm"] >= L]
        bar = min(fits, key=lambda s: s["length_mm"]) if fits else None
        premium = bar["premium"] if bar else 0.0
        note = f"stock {bar['length_mm']:g}" + (f" +{premium:g}" if premium else "") if bar else (
            "longer than any stock length held" if stock and L else "no stock lengths held")
        if hit["basis"] == "metre":
            if L is None:
                return None
            q = L / 1000 * qty
            unit, rate = "m", hit["price"] + premium
        else:
            if kg is None:
                kgm = hit["kg_per_m"] or _f(row.get("kg_per_m"))
                if not (kgm and L):
                    return None
                kg = kgm * L / 1000 * qty
            q = kg / 1000
            unit, rate = "t", hit["price"] + premium
        return {"quantity": round(q, 4), "unit": unit, "rate": round(rate, 4),
                "cost": round(q * rate, 2), "long": bar is None and bool(stock and L),
                "rule": f"catalogue {hit['designation']} {hit['grade'] or 'any grade'} per "
                        f"{hit['basis']}; {note}"}


def _f(v):
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _lengths(ls) -> list:
    return sorted((round(float(x["length_mm"]), 1), round(float(x.get("premium") or 0), 2),
                   1 if x.get("available", 1) else 0) for x in ls or [])


def _show(i: dict) -> dict:
    return {"basis": i.get("basis"), "price": i.get("price"), "kg_per_m": i.get("kg_per_m"),
            "family": i.get("family"), "notes": i.get("notes"),
            "lengths": [{"length_mm": a, "premium": b, "available": c} for a, b, c in _lengths(i.get("lengths"))]}
