"""Steel Yield's records in one SQLite file: <home>/steel_yield.db.

Holds what is searched, filtered, priced against and nested: customers and
their delivery locations, every quote's header and sales status, the bill of
work and the priced lines of each quote, sales orders and production batches,
the steel catalogue (price per item and grade, the stock lengths held and the
premium on each), and the settings. Drawings and what is read from them stay
as files in each quote's folder; the quote folder is still where a quote's own
record lives, and this file is kept in step with it on every save.
"""

from __future__ import annotations

import csv
import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS customers (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  contact TEXT DEFAULT '', email TEXT DEFAULT '', phone TEXT DEFAULT '',
  address TEXT DEFAULT '', status TEXT NOT NULL DEFAULT 'Open', notes TEXT DEFAULT '',
  created TEXT NOT NULL, updated TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS locations (
  id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
  label TEXT NOT NULL, address TEXT DEFAULT '', contact TEXT DEFAULT '', notes TEXT DEFAULT '');

CREATE TABLE IF NOT EXISTS quotes (
  number TEXT PRIMARY KEY, customer_id INTEGER REFERENCES customers(id), customer TEXT,
  operator TEXT, created TEXT, month TEXT, state TEXT, sales_status TEXT,
  currency TEXT, total REAL, material_cost REAL, processing_cost REAL, cost REAL,
  steel_t REAL, pieces INTEGER, so_number TEXT, folder TEXT, updated TEXT);

CREATE TABLE IF NOT EXISTS bill_lines (
  quote TEXT NOT NULL, n INTEGER NOT NULL, drawing TEXT, assembly TEXT, line TEXT, mark TEXT,
  description TEXT, profile TEXT, family TEXT, grade TEXT, qty REAL, length_mm REAL,
  width_mm REAL, thickness_mm REAL, kg_per_m REAL, kg_each REAL, kg_total REAL,
  holes TEXT, end1_deg REAL, end2_deg REAL, end1_offset_mm REAL, end2_offset_mm REAL,
  depth_mm REAL, data TEXT, PRIMARY KEY (quote, n));

CREATE TABLE IF NOT EXISTS priced_lines (
  quote TEXT NOT NULL, n INTEGER NOT NULL, drawing TEXT, assembly TEXT, line TEXT, mark TEXT,
  item TEXT, measure TEXT, unit TEXT, quantity REAL, rate REAL, cost REAL, rule TEXT,
  status TEXT, note TEXT, PRIMARY KEY (quote, n));

CREATE TABLE IF NOT EXISTS batches (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'Open',
  created TEXT NOT NULL, notes TEXT DEFAULT '');

CREATE TABLE IF NOT EXISTS sales_orders (
  son TEXT PRIMARY KEY, quote TEXT NOT NULL UNIQUE, customer_id INTEGER, customer TEXT,
  created TEXT NOT NULL, month TEXT, status TEXT NOT NULL DEFAULT 'Open',
  batch_id INTEGER REFERENCES batches(id), total REAL, currency TEXT, notes TEXT DEFAULT '');

CREATE TABLE IF NOT EXISTS catalogue (
  id INTEGER PRIMARY KEY, designation TEXT NOT NULL, family TEXT DEFAULT '',
  grade TEXT NOT NULL DEFAULT '', basis TEXT NOT NULL DEFAULT 'tonne',
  price REAL, kg_per_m REAL, currency TEXT DEFAULT '', notes TEXT DEFAULT '',
  updated TEXT NOT NULL, section TEXT NOT NULL DEFAULT '', grade_id TEXT NOT NULL DEFAULT '',
  UNIQUE (designation, grade));

CREATE TABLE IF NOT EXISTS stock_lengths (
  id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES catalogue(id) ON DELETE CASCADE,
  length_mm REAL NOT NULL, premium REAL NOT NULL DEFAULT 0, available INTEGER NOT NULL DEFAULT 1,
  UNIQUE (item_id, length_mm));
"""

DEFAULT_SETTINGS = {
    "sales_statuses": ["Open", "Awaiting approval", "Won", "Closed"],
    "order_statuses": ["Open", "In production", "Complete", "Closed"],
    "live_order_statuses": ["Open", "In production"],
    "units": {"system": "ISO", "denominator": 16},
    "nesting": {"kerf_mm": 3.0, "trim_mm": 10.0, "min_offcut_mm": 500.0},
    # The bevel nest engine's settings, over its own defaults (machine, mill
    # supply, remnants, rules). Stock lengths, premiums and price come from
    # the catalogue instead of these.
    "nest_engine": {},
    "bill_columns": ["drawing", "mark", "line", "description", "profile", "grade", "qty_total",
                     "length_mm", "kg_each", "kg_total", "holes_by_diameter",
                     "copes_notches_total", "weld_size", "weld_mm", "release", "note"],
    "material_items": ["steel", "bought_in"],
    # Material at quote stage: "flat" (net weight at the catalogue rate) or
    # "nested" (the bars the quote's own nest buys); new quotes start on this.
    # Remnant off-cuts a nest leaves are charged at this share of their value.
    "material_pricing": {"mode": "flat", "remnant_charge_percent": 100.0},
    # Everyone must sign in with an authenticator code as well as a password.
    "require_2fa": False,
    # The user's region: whose section and grade names the catalogue shows. "" until chosen.
    "region": "",
    # What master catalogue and grade files were loaded, and when.
    "master": {},
}


class DB:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self.migrated = False
        with self.tx() as c:
            c.executescript(SCHEMA)
            cols = {r["name"] for r in c.execute("PRAGMA table_info(bill_lines)")}
            if "nest" not in cols:
                # What the nesting engine needs of each part (section sizes,
                # the signed lean of each end). Added later: lines already in
                # the file are filled in again from their quotes' folders.
                c.execute("ALTER TABLE bill_lines ADD COLUMN nest TEXT")
                self.migrated = True
            cols = {r["name"] for r in c.execute("PRAGMA table_info(catalogue)")}
            if "section" not in cols:
                # The master catalogue section and global grade a line is tied to.
                c.execute("ALTER TABLE catalogue ADD COLUMN section TEXT NOT NULL DEFAULT ''")
                c.execute("ALTER TABLE catalogue ADD COLUMN grade_id TEXT NOT NULL DEFAULT ''")

    @contextmanager
    def tx(self):
        with self._lock:
            con = sqlite3.connect(self.path, timeout=10)
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA foreign_keys = ON")
            try:
                yield con
                con.commit()
            except Exception:
                con.rollback()
                raise
            finally:
                con.close()

    def rows(self, sql: str, args=()) -> list[dict]:
        with self.tx() as c:
            return [dict(r) for r in c.execute(sql, args)]

    def one(self, sql: str, args=()) -> dict | None:
        r = self.rows(sql, args)
        return r[0] if r else None

    # -- settings ---------------------------------------------------------------

    def settings(self) -> dict:
        got = {r["key"]: json.loads(r["value"]) for r in self.rows("SELECT * FROM settings")}
        return {k: got.get(k, v) for k, v in DEFAULT_SETTINGS.items()}

    def set_setting(self, key: str, value) -> None:
        if key not in DEFAULT_SETTINGS:
            raise KeyError(key)
        with self.tx() as c:
            c.execute("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE "
                      "SET value = excluded.value", (key, json.dumps(value)))

    # -- quotes -----------------------------------------------------------------

    def sync_quote(self, q: dict, folder: Path, material_items=None) -> None:
        """Keep the quote's row, bill lines and priced lines in step with its folder."""
        res = q.get("result") or {}
        items = res.get("items") or []
        mat = set(material_items or self.settings()["material_items"])
        cost = sum(float(i.get("cost") or 0) for i in items)
        material = sum(float(i.get("cost") or 0) for i in items if i.get("item") in mat)
        created = q.get("created") or ""
        cust = self.one("SELECT id FROM customers WHERE name = ?", (q.get("customer") or "",))
        so = self.one("SELECT son FROM sales_orders WHERE quote = ?", (q["number"],))
        with self.tx() as c:
            c.execute("""INSERT INTO quotes(number, customer_id, customer, operator, created, month,
                state, sales_status, currency, total, material_cost, processing_cost, cost,
                steel_t, pieces, so_number, folder, updated)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,datetime('now'))
                ON CONFLICT(number) DO UPDATE SET customer_id=excluded.customer_id,
                customer=excluded.customer, operator=excluded.operator, state=excluded.state,
                sales_status=excluded.sales_status, currency=excluded.currency,
                total=excluded.total, material_cost=excluded.material_cost,
                processing_cost=excluded.processing_cost, cost=excluded.cost,
                steel_t=excluded.steel_t, pieces=excluded.pieces, so_number=excluded.so_number,
                folder=excluded.folder, updated=excluded.updated""",
                      (q["number"], cust["id"] if cust else None, q.get("customer"),
                       q.get("operator"), created, created[:7], q.get("status"),
                       q.get("sales_status") or "Open", res.get("currency"), res.get("total"),
                       round(material, 2), round(cost - material, 2), round(cost, 2),
                       res.get("steel_t"), res.get("pieces"), so["son"] if so else None,
                       str(folder)))
        if res:
            self._sync_lines(q["number"], Path(folder))

    def _sync_lines(self, number: str, folder: Path) -> None:
        out = folder / "out"
        bill, priced = out / "bill_of_work.csv", out / "job_Priced.csv"
        ends = _end_cuts(out)
        with self.tx() as c:
            c.execute("DELETE FROM bill_lines WHERE quote = ?", (number,))
            c.execute("DELETE FROM priced_lines WHERE quote = ?", (number,))
            for n, r in enumerate(_csv(bill)):
                e = ends.get((r.get("mark"), r.get("profile"))) or {}
                c.execute("""INSERT INTO bill_lines VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                          (number, n, r.get("drawing"), r.get("assembly"), r.get("line"),
                           r.get("mark"), r.get("description"), r.get("profile"),
                           r.get("family"), r.get("grade"), _f(r.get("qty_total")),
                           _f(r.get("length_mm")), _f(r.get("width_mm")),
                           _f(r.get("thickness_mm")), _f(r.get("kg_per_m")),
                           _f(r.get("kg_each")), _f(r.get("kg_total")),
                           r.get("holes_by_diameter"), e.get("START"), e.get("FINISH"),
                           e.get("START_off"), e.get("FINISH_off"), e.get("depth"),
                           json.dumps(r), json.dumps(e.get("nest") or {})))
            for n, r in enumerate(_csv(priced)):
                c.execute("INSERT INTO priced_lines VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          (number, n, r.get("drawing"), r.get("assembly"), r.get("line"),
                           r.get("mark"), r.get("item"), r.get("measure"), r.get("unit"),
                           _f(r.get("quantity")), _f(r.get("rate")), _f(r.get("cost")),
                           r.get("rule"), r.get("status"), r.get("note")))


def _f(v):
    try:
        return float(v) if v not in (None, "") else None
    except ValueError:
        return None


def _csv(p: Path) -> list[dict]:
    if not p.is_file():
        return []
    with p.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh, delimiter=";"))


def _end_cuts(out: Path) -> dict:
    """(mark, profile) -> each end's angle and offset, and what nesting needs:
    the section's sizes and the signed lean of each end - positive when the
    top of the cut is further along the member than the bottom (the bevel nest
    engine's convention), in the web plane (tiltS/tiltE) or across the flange
    (flS/flE)."""
    import math
    got: dict = {}
    for f in out.rglob("*_Fabrication_Features.json"):
        try:
            doc = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for a in doc.get("assemblies") or []:
            for p in a.get("parts") or []:
                prof = p.get("profile") or {}
                depth = prof.get("depth_mm")
                nest = {"h": depth, "b": prof.get("width_mm"), "tw": prof.get("web_thickness_mm"),
                        "tf": prof.get("flange_thickness_mm"), "code": prof.get("dstv_code"),
                        "tiltS": 0.0, "tiltE": 0.0, "flS": 0.0, "flE": 0.0}
                e = {"depth": depth, "nest": nest}
                for cut in (p.get("features") or {}).get("end_cuts") or []:
                    ang = float(cut.get("angle_deg") or 0)
                    end = cut.get("end")
                    e[end] = ang
                    if depth:
                        e[end + "_off"] = round(depth * math.tan(math.radians(ang)), 2)
                    n = list(cut.get("normal") or [0, 0, 0]) + [0, 0, 0]
                    nx, ny, nz = float(n[0]), float(n[1]), float(n[2])
                    if abs(nx) < 1e-9 or ang < 0.01:
                        continue
                    if abs(ny) >= abs(nz):
                        nest["tiltS" if end == "START" else "tiltE"] = round(math.degrees(math.atan(-ny / nx)), 3)
                    else:
                        nest["flS" if end == "START" else "flE"] = round(math.degrees(math.atan(-nz / nx)), 3)
                nest["flangeAngle"] = max(abs(nest["flS"]), abs(nest["flE"]))
                got[(p.get("part_mark"), prof.get("designation"))] = e
    return got
