"""Material stock when Quoting runs inside Steel Yield: the main Inventory, not a stock list of its own.

The suite starts Quoting with ``--inventory <procure.sqlite>`` when both Inventory and Nesting are licensed. Then:

    stock      is the suite's shared list ``inventory_stock`` (one row for several like pieces).
    reserving  puts {"SO00001": 2} in the row's ``reserved``; nothing else about the row changes.
    receiving  a line to buy books the bars into Inventory, reserved to their order, with their heat number.
    nesting    orders and batches are left in ``nest_orders`` for the Nesting page, which nests them, and marks them cut.
               Cutting is done there (steelyield/nest_stock.py), once, for every way of making a cut list.

Both apps change these lists inside one database lock, so two people can never be given the same bar.
A piece here is "STK-0001/2": the row, and which of the row's like pieces.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import date
from pathlib import Path

from .master import loose
from .stock import Stock, StockError, _f, _now

ORDERS = "nest_orders"


class Book:
    """The shared lists, as read or while they are locked for a change."""

    def __init__(self, con):
        self.con = con
        self.stock = [r for r in self._get("inventory_stock") or [] if isinstance(r, dict)]
        nest = self._get(ORDERS) or {}
        self.nest = {"lists": nest.get("lists") or [], "cut": nest.get("cut") or {}, "done": nest.get("done") or {}}

    def _get(self, ns):
        try:
            r = self.con.execute("SELECT payload_json FROM sy_kv_store WHERE namespace = ?", (ns,)).fetchone()
        except sqlite3.OperationalError as e:
            if "no such table" in str(e):
                return None
            raise
        return json.loads(r[0]) if r else None

    def _put(self, ns, data):
        self.con.execute("""INSERT INTO sy_kv_store(namespace, payload_json, updated_at, updated_by) VALUES(?,?,?,'Quoting')
            ON CONFLICT(namespace) DO UPDATE SET payload_json=excluded.payload_json, updated_at=excluded.updated_at,
            updated_by=excluded.updated_by""", (ns, json.dumps(data, separators=(",", ":")), int(time.time())))


def reserved(row: dict) -> dict:
    """{order: pieces}, never adding up to more than the row holds."""
    left, out = int(_f(row.get("qty")) or 0), {}
    for son, n in (row.get("reserved") or {}).items():
        n = min(int(n), left)
        if n > 0:
            out[son] = n
            left -= n
    return out


def _usable(row: dict) -> bool:
    return row.get("classification") == "USABLE" and (_f(row.get("qty")) or 0) >= 1 and not _f(row.get("width_mm")) \
        and bool(_f(row.get("length_mm")))


def _note(row: dict, action: str, note: str) -> None:
    row["history"] = [*(row.get("history") or []), {"action": action, "ts": date.today().isoformat(), "note": note}]


class InventoryStock(Stock):
    joined = True

    def __init__(self, db, catalogue, path):
        super().__init__(db, catalogue)
        self.path = Path(path)
        self._here = threading.local()

    # -- the shared lists -----------------------------------------------------------

    def _connect(self):
        if not self.path.exists():
            raise StockError("The main Inventory could not be found, so nothing was changed. Restart Steel Yield.")
        return sqlite3.connect(self.path, timeout=10, isolation_level=None)

    def _book(self) -> Book:
        now = getattr(self._here, "book", None)
        if now:
            return now
        con = self._connect()
        try:
            return Book(con)
        finally:
            con.close()

    @contextmanager
    def _change(self):
        """Read, change and save as one step; an error leaves everything as it was."""
        con = self._connect()
        try:
            con.execute("BEGIN IMMEDIATE")
            con.execute("CREATE TABLE IF NOT EXISTS sy_kv_store (namespace TEXT PRIMARY KEY, payload_json TEXT NOT NULL, "
                        "updated_at INTEGER NOT NULL, updated_by TEXT DEFAULT 'system')")
            book = self._here.book = Book(con)
            was = json.dumps(book.stock), json.dumps(book.nest)
            yield book
            if json.dumps(book.stock) != was[0]:
                book._put("inventory_stock", book.stock)
            if json.dumps(book.nest) != was[1]:
                book._put(ORDERS, book.nest)
            con.execute("COMMIT")
        except BaseException:
            if con.in_transaction:
                con.execute("ROLLBACK")
            raise
        finally:
            self._here.book = None
            con.close()

    def _canon(self, designation, grade):
        """As the catalogue names the section, but always the steel's own grade: a price for "any grade" must not make
        an S275 bar do for an S355 part, or book a bar in without its grade."""
        return super()._canon(designation, grade)[0], self.catalogue.canon(designation, grade)["grade"]

    # -- names: "UB305*165*40" here is shape UB, size 305x165x40 there --------------------

    def _key(self, designation, grade) -> tuple[str, str]:
        des, gr = self._canon(designation or "", grade or "")
        return loose(des), gr.upper()

    def _row_key(self, row, seen: dict) -> tuple[str, str]:
        k = (row.get("shape") or "", row.get("size") or "", row.get("grade") or "")
        if k not in seen:
            size = re.sub(r"(?<=\d)\s*[xX×_]\s*(?=\d)", "*", str(k[1]))
            seen[k] = self._key(f"{k[0]}{size}", "" if k[2] == "—" else k[2])
        return seen[k]

    def _there(self, designation, grade, rows, seen, son=None) -> tuple[str, str, str]:
        """How Inventory writes this section: as it already does where it holds some, else split at the first figure."""
        key = self._key(designation, grade)
        alike = [r for r in rows if not _f(r.get("width_mm")) and self._row_key(r, seen)[0] == key[0]]
        same = [r for r in alike if self._row_key(r, seen) == key]
        same.sort(key=lambda r: (son not in (r.get("reserved") or {}), not _usable(r)))
        if same:
            return same[0]["shape"], same[0]["size"], same[0]["grade"]
        if alike:                                        # held in another grade only: its section name, this grade
            return alike[0]["shape"], alike[0]["size"], (grade or "").strip()
        m = re.match(r"([A-Za-z]+)\s*(.*)$", str(designation or "").strip())
        shape, size = (m.group(1).upper(), m.group(2)) if m else ("", str(designation or ""))
        return shape, re.sub(r"(?<=\d)\s*[*xX×]\s*(?=\d)", "x", size), (grade or "").strip()

    def unknown(self) -> list[str]:
        """Sections in Inventory that neither the master nor the catalogue knows. They are listed, never guessed at."""
        out = set()
        for r in self._book().stock:
            if _usable(r):
                name = f"{r.get('shape') or ''}{re.sub(r'[xX×]', '*', str(r.get('size') or ''))}"
                if not self.catalogue.canon(name, r.get("grade"))["section"] and not self.catalogue.find(name, r.get("grade") or ""):
                    out.add(f"{r.get('shape')} {r.get('size')} {r.get('grade') or ''}".strip())
        return sorted(out)

    # -- what is held --------------------------------------------------------------

    def _sid(self, sid):
        return str(sid)

    def stock_for(self, parts, sons):
        out = super().stock_for(parts, sons)
        for key in [k for k in out if out[k] is None]:   # not in the catalogue, so nothing to buy, but Inventory may hold some
            held = self.held(*key.split("|", 1), sons)
            if held:
                out[key] = {"lengths": [], "base_per_t": None, "held": held}
        return out

    def held(self, designation, grade, sons=None):
        key, seen, mine, out = self._key(designation, grade), {}, set(sons or []), []
        for r in self._book().stock:
            if not _usable(r) or self._row_key(r, seen) != key:
                continue
            res = reserved(r)
            own = [s for s, n in res.items() if s in mine for _ in range(n)]
            free = int(_f(r["qty"])) - sum(res.values())
            for i, son in enumerate(own + [None] * free):
                out.append({"id": f"{r['id']}/{i + 1}", "L": _f(r["length_mm"]), "status": "reserved" if son else "free",
                            "kind": "remnant" if r.get("stock_attr") == "OFFCUT" else "bar", "son": son})
        return sorted(out, key=lambda h: (h["kind"] != "remnant", h["L"]))

    def items(self, q="", kind="", status="", son=""):
        """The pieces reserved to an order. The whole list is the Inventory page's."""
        out = []
        for r in self._book().stock:
            n = reserved(r).get(son, 0) if son else 0
            out += [{"id": f"{r['id']}/{i + 1}", "designation": f"{r.get('shape')} {r.get('size')}", "grade": r.get("grade") or "",
                     "length_mm": _f(r.get("length_mm")), "kind": "remnant" if r.get("stock_attr") == "OFFCUT" else "bar",
                     "status": "reserved", "son": son, "location": r.get("location") or ""} for i in range(n)]
        return out

    def _elsewhere(self, *a, **k):
        raise StockError("Stock is kept in Inventory. Change it there.")

    book_in = update = remove = _elsewhere

    def _cut_there(self, *a, **k):
        raise StockError("Batches are nested and marked cut on the Nesting page.")

    save_batch_nest = cut = _cut_there

    # -- sales orders ----------------------------------------------------------------

    @staticmethod
    def _let_go(book, son, note=""):
        for r in book.stock:
            if son in (r.get("reserved") or {}):
                left = {k: v for k, v in r["reserved"].items() if k != son}
                if left:
                    r["reserved"] = left
                else:
                    del r["reserved"]
                if note:
                    _note(r, "Reservation released", note)

    @staticmethod
    def _pieces_cut(book, son):
        return sum(n for ref, n in book.nest["cut"].items() if ref.startswith(son + "|"))

    def reserve(self, son, nest, parts):
        with self._change() as book:
            if son in book.nest["done"]:
                raise StockError(f"{son} is already cut.")
            if self._pieces_cut(book, son):              # the nest here is of the whole order, so it would reserve too much
                raise StockError(f"{son} is partly cut. Nest what is left on the Nesting page.")
            before = {id(r): (r.get("reserved") or {}).get(son, 0) for r in book.stock}
            out = super().reserve(son, nest, parts)
            for r in book.stock:
                n = (r.get("reserved") or {}).get(son, 0)
                if n != before[id(r)]:
                    _note(r, "Reserved" if n else "Reservation released", f"{n} for {son} (was {before[id(r)]})" if n else son)
        return out

    def _free_all(self, c, son, now):
        self._let_go(self._here.book, son)

    def _take(self, c, son, sid, now):
        row = next(r for r in self._here.book.stock if r["id"] == str(sid).rsplit("/", 1)[0])
        res = row.setdefault("reserved", {})
        res[son] = res.get(son, 0) + 1

    def release(self, son):
        with self._change() as book:
            self._let_go(book, son, son)
            out = super().release(son)
        return out

    @staticmethod
    def _unlist(book, sons):
        """Take these orders out of the lists waiting for Nesting; the other orders of a batch stay."""
        for n in book.nest["lists"]:
            n["orders"] = [s for s in n["orders"] if s not in sons]
            n["cuts"] = [c for c in n["cuts"] if c["so"] not in sons]
        book.nest["lists"] = [n for n in book.nest["lists"] if n["cuts"]]

    def withdraw(self, son):
        with self._change() as book:
            self._unlist(book, {son})

    def material(self, son):
        book = self._book()
        out = super().material(son)
        out["cut_at"] = book.nest["done"].get(son)
        want = sum(1 for g in (out["nest"] or {}).get("groups") or [] for b in g["bars"] if b["stock_id"])
        out["pieces_cut"] = self._pieces_cut(book, son)
        out["short"] = 0 if out["cut_at"] or out["pieces_cut"] else max(0, want - len(out["pieces"]))
        out["unknown"] = self.unknown()
        return out

    def summary(self):
        out, book = super().summary(), self._book()
        blank = {"reserved": 0, "to_buy": 0, "ordered": 0}
        for r in book.stock:
            for son, n in reserved(r).items():
                out.setdefault(son, dict(blank))["reserved"] += n
        for n in book.nest["lists"]:
            for son in n["orders"]:
                out.setdefault(son, dict(blank))["nesting"] = True
        for son, at in book.nest["done"].items():
            out.setdefault(son, dict(blank)).update(cut_at=at, to_buy=0)
        return out

    def batches(self, rows):
        done = self._book().nest["done"]
        for b in rows:
            if b["orders"] and all(s in done for s in b["orders"]):
                b["cut_at"], b["status"] = max(done[s] for s in b["orders"]), "Cut"
        return rows

    # -- what to buy -----------------------------------------------------------------------

    def buy(self, status=""):
        done = self._book().nest["done"]                  # an order that is cut needs nothing more ordered
        return [b for b in super().buy(status) if not (b["status"] == "To order" and b["son"] in done)]

    def set_buy(self, bid, status, ref="", location="", heat=""):
        if status != "Received":
            return super().set_buy(bid, status, ref)
        with self._change() as book:
            b = super().set_buy(bid, status, ref)
            shape, size, grade = self._there(b["designation"], b["grade"], book.stock, {}, b["son"])
            no = max([int(m.group(1)) for r in book.stock if (m := re.search(r"(\d+)$", str(r.get("id"))))], default=0) + 1
            o = self.db.one("SELECT status FROM sales_orders WHERE son = ?", (b["son"],)) if b["son"] else None
            live = o and o["status"] in self.db.settings()["live_order_statuses"] and b["son"] not in book.nest["done"]
            heat, today = (heat or "").strip() or "—", date.today().isoformat()
            row = {"id": f"STK-{no:04d}", "uid": uuid.uuid4().hex, "stock_attr": "PRIME", "classification": "USABLE",
                   "serial_no": "-".join(x for x in ("SN", re.sub(r"[^A-Za-z0-9]", "", heat).upper(), str(no)) if x),
                   "shape": shape, "size": size, "grade": grade or "—", "qty": int(b["qty"]), "length_mm": b["length_mm"],
                   "width_mm": 0, "surface_finish": "As-Rolled (Black)", "condition": "Straight / Good", "heat_no": heat, "ceq": "—",
                   "supplier": "—", "po_ref": b["ref"] or "—", "rec_ref": f"REC-{no:04d}", "mill": "—", "origin": "—",
                   "mtr_ref": "—" if heat == "—" else f"EN 10204 3.1 #{heat}", "received_date": today,
                   "location": (location or "").strip() or "—",
                   "history": [{"action": "Received from Quoting", "ts": today, "note": " · ".join(
                       x for x in (b["ref"], f"for {b['son']}" if b["son"] else "", f"Heat {heat}") if x)}]}
            if live:
                row["reserved"] = {b["son"]: row["qty"]}
            book.stock.insert(0, row)
        return b

    # -- over to Nesting ---------------------------------------------------------------------

    def send(self, got: dict, batch: dict | None = None) -> dict:
        """Leave these orders' parts for the Nesting page, in its own cut-list form."""
        with self._change() as book:
            seen, names, refs, cuts = {}, {}, set(), []
            orders = [s for s in got["orders"] if s not in book.nest["done"]]
            if not orders:
                raise StockError(f"{', '.join(got['orders'])} is already cut.")
            for p in got["parts"]:
                if p["order"] not in orders:
                    continue
                k = (p["name"], p["grade"], p["order"])
                if k not in names:
                    names[k] = self._there(*k[:2], book.stock, seen, p["order"])
                shape, size, grade = names[k]
                ref, i = p["key"], 2
                while ref in refs:
                    ref, i = f"{p['key']}#{i}", i + 1
                refs.add(ref)
                bevel = abs(p["tiltS"]) > 0.05 or abs(p["tiltE"]) > 0.05
                cuts.append({"project": f"{p['order']} {got['customers'].get(p['order']) or ''}".strip(), "mark": p["mark"],
                             "item_type": "PART", "parent_assembly": p.get("assembly") or "", "shape": shape, "size": size,
                             "grade": grade, "qty": p["qty"], "len": p["length"], "net_mm": p["length"], "kgm": p["kgm"] or None,
                             "holes": p.get("holes") or 0, "cut_type": "BEVEL" if bevel else "BUTT", "prep": "BEVEL" if bevel else "BUTT",
                             "startDeg": p["tiltS"], "endDeg": p["tiltE"], "batch": (batch or {}).get("name") or "B01",
                             "lot": p["order"], "so": p["order"], "ref": ref})
            if not cuts:
                raise StockError("There is nothing to nest on bars in those orders.")
            # Sent before, alone or in another batch: this one takes its place. What is already cut stays counted.
            self._unlist(book, set(orders))
            new = {"id": uuid.uuid4().hex, "name": (batch or {}).get("name") or ", ".join(orders), "orders": orders,
                   "sent_at": _now(), "cuts": cuts}
            book.nest["lists"].insert(0, new)
        return {"id": new["id"], "name": new["name"], "orders": orders, "pieces": sum(c["qty"] for c in cuts)}
