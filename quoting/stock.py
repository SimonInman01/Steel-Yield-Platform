"""Material stock: bars and remnants held, what sales orders reserve, and what to buy.

Each physical piece is one row: a catalogue section and grade, its length,
whether it is a bar (booked in from a delivery) or a remnant (an off-cut kept
from a production cut), where it is racked, and its value per tonne. A piece
is free, reserved to a sales order, used, or scrapped.

Nesting runs in the page, on the bevel nest engine: an order or a batch is
nested on the free pieces first (remnants, then bars held), then on the
catalogue's stock lengths, and those are what to buy. The page sends back
which pieces went on which bar; everything is checked here before stock moves.

    reserve      an order's nest: its pieces reserved to it, and a buy line
                 for each bar not held. Reserving again releases first.
    release      the order's reserved pieces back to free, its unordered buy
                 lines dropped.
    cut          a production batch's nest is cut: the pieces it used are
                 used, its orders' other reserved pieces go back to free, and
                 each off-cut long enough to keep goes into stock as a remnant.
"""

from __future__ import annotations

import json
from datetime import datetime

from .db import DB

SCHEMA = """
CREATE TABLE IF NOT EXISTS stock_items (
  id INTEGER PRIMARY KEY, designation TEXT NOT NULL, grade TEXT NOT NULL DEFAULT '',
  length_mm REAL NOT NULL, kind TEXT NOT NULL DEFAULT 'bar', status TEXT NOT NULL DEFAULT 'free',
  son TEXT, location TEXT NOT NULL DEFAULT '', source TEXT NOT NULL DEFAULT '',
  cost_per_t REAL, received TEXT NOT NULL, updated TEXT NOT NULL, notes TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS stock_items_sec ON stock_items(designation, grade, status);
CREATE INDEX IF NOT EXISTS stock_items_son ON stock_items(son);
CREATE TABLE IF NOT EXISTS buy_lines (
  id INTEGER PRIMARY KEY, son TEXT, designation TEXT NOT NULL, grade TEXT NOT NULL DEFAULT '',
  length_mm REAL NOT NULL, qty INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'To order',
  ref TEXT NOT NULL DEFAULT '', created TEXT NOT NULL, updated TEXT NOT NULL);
"""

KINDS = ("bar", "remnant")
STATUSES = ("free", "reserved", "used", "scrapped")
BUY_STATUSES = ("To order", "Ordered", "Received")


class StockError(ValueError):
    pass


def _now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _f(v):
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


class Stock:
    joined = False                      # True when the stock is the suite's main Inventory (inventory.py)

    def __init__(self, db: DB, catalogue):
        self.db, self.catalogue = db, catalogue
        with db.tx() as c:
            c.executescript(SCHEMA)
            for table, col in (("sales_orders", "nest"), ("sales_orders", "reserved_at"),
                               ("batches", "nest"), ("batches", "cut_at")):
                cols = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
                if col not in cols:
                    c.execute(f"ALTER TABLE {table} ADD COLUMN {col} TEXT")

    # -- what is held ---------------------------------------------------------------

    def _canon(self, designation: str, grade: str) -> tuple[str, str]:
        """The catalogue line's own name where it holds the section, else the master's."""
        hit = self.catalogue.find(designation, grade)
        if hit:
            return hit["designation"], hit["grade"] or ""
        c = self.catalogue.canon(designation, grade)
        return c["designation"], c["grade"]

    def items(self, q: str = "", kind: str = "", status: str = "", son: str = "") -> list[dict]:
        sql, args = "SELECT * FROM stock_items WHERE 1=1", []
        if q:
            sql += " AND (designation LIKE ? OR grade LIKE ? OR location LIKE ? OR source LIKE ?)"
            args += [f"%{q}%"] * 4
        if kind:
            sql += " AND kind = ?"
            args.append(kind)
        if status:
            sql += " AND status = ?"
            args.append(status)
        if son:
            sql += " AND son = ?"
            args.append(son)
        rows = self.db.rows(sql + " ORDER BY designation, grade, kind DESC, length_mm, id", args)
        kgm = {}
        for r in rows:
            k = (r["designation"], r["grade"])
            if k not in kgm:
                hit = self.catalogue.find(*k)
                kgm[k] = hit.get("kg_per_m") if hit else None
            r["kg_per_m"] = kgm[k]
            r["kg"] = round(kgm[k] * r["length_mm"] / 1000, 2) if kgm[k] else None
        return rows

    def book_in(self, f: dict) -> list[dict]:
        """A delivery of bars (or remnants found on the rack): one row per piece."""
        if not (f.get("designation") or "").strip():
            raise StockError("Choose the section.")
        L, qty = _f(f.get("length_mm")), _f(f.get("qty") or 1)
        if not L or L <= 0:
            raise StockError("Enter the length.")
        if not qty or qty < 1 or qty > 500 or qty != int(qty):
            raise StockError("Enter a quantity from 1 to 500.")
        kind = f.get("kind") or "bar"
        if kind not in KINDS:
            raise StockError("A piece is a bar or a remnant.")
        des, grade = self._canon(f["designation"], f.get("grade") or "")
        cost = _f(f.get("cost_per_t"))
        if cost is None:
            hit = self.catalogue.find(des, grade)
            if hit and hit["price"] is not None:
                kgm = hit.get("kg_per_m")
                cost = hit["price"] if hit["basis"] == "tonne" else (hit["price"] / kgm * 1000 if kgm else None)
        son = f.get("son") or None
        now = _now()
        ids = []
        with self.db.tx() as c:
            for _ in range(int(qty)):
                ids.append(c.execute(
                    """INSERT INTO stock_items(designation, grade, length_mm, kind, status, son, location,
                       source, cost_per_t, received, updated) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                    (des, grade, L, kind, "reserved" if son else "free", son,
                     (f.get("location") or "").strip(), (f.get("source") or "").strip(), cost, now, now)).lastrowid)
        return [self.db.one("SELECT * FROM stock_items WHERE id = ?", (i,)) for i in ids]

    def update(self, sid: int, f: dict) -> dict:
        it = self.db.one("SELECT * FROM stock_items WHERE id = ?", (sid,))
        if not it:
            raise StockError("No such piece.")
        sets, args = [], []
        for k in ("location", "notes"):
            if k in f:
                sets.append(f"{k} = ?")
                args.append(str(f[k] or "").strip())
        if "status" in f:
            st = f["status"]
            if st not in ("free", "scrapped"):
                raise StockError("A piece can be scrapped, or put back as free.")
            if it["status"] == "used":
                raise StockError("That piece has been cut.")
            sets += ["status = ?", "son = NULL"]
            args.append(st)
        if not sets:
            return it
        with self.db.tx() as c:
            c.execute(f"UPDATE stock_items SET {', '.join(sets)}, updated = ? WHERE id = ?", (*args, _now(), sid))
        return self.db.one("SELECT * FROM stock_items WHERE id = ?", (sid,))

    def remove(self, sid: int) -> None:
        it = self.db.one("SELECT * FROM stock_items WHERE id = ?", (sid,))
        if not it:
            raise StockError("No such piece.")
        if it["status"] != "free":
            raise StockError("Only a free piece can be removed; release or scrap it instead.")
        with self.db.tx() as c:
            c.execute("DELETE FROM stock_items WHERE id = ?", (sid,))

    def held(self, designation: str, grade: str, sons: list[str] | None = None) -> list[dict]:
        """Pieces a nest may use: free ones, and those already reserved to these orders."""
        des, gr = self._canon(designation, grade)
        sons = sons or []
        sql = ("SELECT id, length_mm AS L, kind, status, son FROM stock_items WHERE designation = ? AND grade = ? "
               "AND (status = 'free'" + (f" OR (status = 'reserved' AND son IN ({','.join('?' * len(sons))}))" if sons else "")
               + ") ORDER BY kind DESC, length_mm, id")
        return self.db.rows(sql, (des, gr, *sons))

    # -- nesting against stock ---------------------------------------------------------

    def stock_for(self, parts: list[dict], sons: list[str]) -> dict:
        """The catalogue's lengths and price for each section and grade, with the pieces held."""
        from .nesting import stock_for
        out = stock_for(parts, self.catalogue)
        for key in out:
            name, grade = key.split("|", 1)
            if out[key] is None:
                continue
            out[key]["held"] = self.held(name, grade, sons)
        return out

    def _sid(self, sid):
        return int(sid)

    def _check(self, nest: dict, parts: list[dict], sons: list[str]) -> list[dict]:
        if not isinstance(nest, dict):
            raise StockError("The nest is not understood; nest again.")
        known = {p["key"]: p for p in parts}
        seen: set[int] = set()
        groups = []
        for g in nest.get("groups") or []:
            held = {h["id"]: h for h in self.held(g.get("profile") or "", g.get("grade") or "", sons)}
            des, gr = self._canon(g.get("profile") or "", g.get("grade") or "")
            bars = []
            for b in g.get("bars") or []:
                L = _f(b.get("L"))
                keys = [str(k) for k in b.get("pieces") or []]
                sid = b.get("stock_id")
                if not L or L <= 0 or any(k not in known for k in keys):
                    raise StockError("The nest does not match the order's parts; nest again.")
                if sid is not None:
                    sid = self._sid(sid)
                    h = held.get(sid)
                    if not h or sid in seen:
                        raise StockError(f"Stock piece #{sid} is no longer free; nest again.")
                    if abs(h["L"] - L) > 0.5:
                        raise StockError(f"Stock piece #{sid} is not {L:g} long; nest again.")
                    seen.add(sid)
                used = sum(known[k]["length"] for k in keys)
                rem = max(0.0, _f(b.get("remnant_mm")) or 0.0)
                if used > L + 1 or rem > L - used + 1:
                    raise StockError("A bar in the nest is shorter than what is cut from it; nest again.")
                view = [{"t": it.get("t"), "s": _f(it.get("s")) or 0, "e": _f(it.get("e")) or 0,
                         "k": it.get("k") if it.get("k") in known else None, "flip": bool(it.get("flip")),
                         "shared": bool(it.get("shared")), "lead": _f(it.get("lead")) or 0,
                         "trail": _f(it.get("trail")) or 0, "why": str(it.get("why") or "")[:80]}
                        for it in (b.get("view") or [])[:2000] if isinstance(it, dict)
                        and it.get("t") in ("part", "gap", "clear", "final")]
                bars.append({"L": L, "stock_id": sid, "kind": (held[sid]["kind"] if sid else "buy"),
                             "pieces": keys, "remnant_mm": round(rem, 1),
                             "scrap_mm": round(max(0.0, L - used - rem), 1), "view": view})
            if bars:
                groups.append({"profile": g.get("profile") or "", "grade": g.get("grade") or "",
                               "designation": des, "catalogue_grade": gr,
                               "remnant_min": _f(g.get("remnant_min")), "bars": bars})
        return groups

    # -- sales orders ------------------------------------------------------------------------

    def _free_all(self, c, son, now):
        c.execute("UPDATE stock_items SET status='free', son=NULL, updated=? WHERE son=? AND status='reserved'", (now, son))

    def _take(self, c, son, sid, now):
        c.execute("UPDATE stock_items SET status='reserved', son=?, updated=? WHERE id=?", (son, now, sid))

    def reserve(self, son: str, nest: dict, parts: list[dict]) -> dict:
        o = self.db.one("SELECT * FROM sales_orders WHERE son = ?", (son,))
        if not o:
            raise StockError(f"No order {son}.")
        groups = self._check(nest, parts, [son])
        now = _now()
        with self.db.tx() as c:
            self._free_all(c, son, now)
            c.execute("DELETE FROM buy_lines WHERE son = ? AND status = 'To order'", (son,))
            need: dict[tuple, int] = {}
            for g in groups:
                for b in g["bars"]:
                    if b["stock_id"]:
                        self._take(c, son, b["stock_id"], now)
                    else:
                        k = (g["designation"], g["catalogue_grade"], b["L"])
                        need[k] = need.get(k, 0) + 1
            # Bars already ordered for this order count against what it needs.
            for r in c.execute("SELECT designation, grade, length_mm, qty FROM buy_lines "
                               "WHERE son = ? AND status = 'Ordered'", (son,)).fetchall():
                k = (r[0], r[1], r[2])
                if k in need:
                    need[k] = max(0, need[k] - r[3])
            for (des, gr, L), n in need.items():
                if n:
                    c.execute("""INSERT INTO buy_lines(son, designation, grade, length_mm, qty, created, updated)
                                 VALUES(?,?,?,?,?,?,?)""", (son, des, gr, L, n, now, now))
            c.execute("UPDATE sales_orders SET nest = ?, reserved_at = ? WHERE son = ?",
                      (json.dumps({"groups": groups, "made_at": now, "notes": [str(x)[:200] for x in
                                   (nest.get("notes") or [])][:50]}), now, son))
        return self.material(son)

    def release(self, son: str) -> dict:
        now = _now()
        with self.db.tx() as c:
            self._free_all(c, son, now)
            c.execute("DELETE FROM buy_lines WHERE son = ? AND status = 'To order'", (son,))
            c.execute("UPDATE sales_orders SET nest = NULL, reserved_at = NULL WHERE son = ?", (son,))
        return self.material(son)

    def material(self, son: str) -> dict:
        o = self.db.one("SELECT son, nest, reserved_at FROM sales_orders WHERE son = ?", (son,))
        if not o:
            raise StockError(f"No order {son}.")
        return {"son": son, "reserved_at": o["reserved_at"],
                "nest": json.loads(o["nest"]) if o["nest"] else None,
                "pieces": self.items(son=son, status="reserved"),
                "buy": self.db.rows("SELECT * FROM buy_lines WHERE son = ? ORDER BY id", (son,))}

    def summary(self) -> dict:
        """For each order: pieces reserved and bars still to buy."""
        out: dict[str, dict] = {}
        for r in self.db.rows("SELECT son, count(*) AS n FROM stock_items WHERE status='reserved' GROUP BY son"):
            out.setdefault(r["son"], {"reserved": 0, "to_buy": 0, "ordered": 0})["reserved"] = r["n"]
        for r in self.db.rows("SELECT son, status, sum(qty) AS n FROM buy_lines WHERE status != 'Received' "
                              "GROUP BY son, status"):
            e = out.setdefault(r["son"], {"reserved": 0, "to_buy": 0, "ordered": 0})
            e["to_buy" if r["status"] == "To order" else "ordered"] += r["n"]
        for r in self.db.rows("SELECT son, reserved_at FROM sales_orders WHERE reserved_at IS NOT NULL"):
            out.setdefault(r["son"], {"reserved": 0, "to_buy": 0, "ordered": 0})["reserved_at"] = r["reserved_at"]
        return out

    # -- what to buy ----------------------------------------------------------------------------

    def buy(self, status: str = "") -> list[dict]:
        sql, args = "SELECT * FROM buy_lines", []
        if status:
            sql += " WHERE status = ?"
            args.append(status)
        return self.db.rows(sql + " ORDER BY status = 'Received', designation, grade, length_mm, id", args)

    def batches(self, rows: list[dict]) -> list[dict]:
        return rows

    def withdraw(self, son: str) -> None:
        """A closed order leaves the suite's Nesting page; here there is nothing to do."""

    def set_buy(self, bid: int, status: str, ref: str = "", location: str = "", heat: str = "") -> dict:
        b = self.db.one("SELECT * FROM buy_lines WHERE id = ?", (bid,))
        if not b:
            raise StockError("No such line to buy.")
        if status not in BUY_STATUSES:
            raise StockError("A line to buy is To order, Ordered or Received.")
        if b["status"] == "Received":
            raise StockError("Those bars are already received into stock.")
        with self.db.tx() as c:
            c.execute("UPDATE buy_lines SET status = ?, ref = ?, updated = ? WHERE id = ?",
                      (status, (ref or b["ref"] or "").strip(), _now(), bid))
        if status == "Received" and not self.joined:
            self.book_in({"designation": b["designation"], "grade": b["grade"], "length_mm": b["length_mm"],
                          "qty": b["qty"], "son": b["son"], "location": location,
                          "source": f"delivery {ref or b['ref'] or ''} for {b['son'] or 'stock'}".replace("  ", " ")})
        return self.db.one("SELECT * FROM buy_lines WHERE id = ?", (bid,))

    # -- production -----------------------------------------------------------------------------

    def batch_material(self, bid: int) -> dict:
        b = self.db.one("SELECT id, name, status, nest, cut_at FROM batches WHERE id = ?", (bid,))
        if not b:
            raise StockError("No such batch.")
        return {**b, "nest": json.loads(b["nest"]) if b["nest"] else None}

    def save_batch_nest(self, bid: int, nest: dict, parts: list[dict], sons: list[str]) -> dict:
        b = self.batch_material(bid)
        if b["cut_at"]:
            raise StockError("This batch is cut.")
        groups = self._check(nest, parts, sons)
        now = _now()
        with self.db.tx() as c:
            c.execute("UPDATE batches SET nest = ? WHERE id = ?",
                      (json.dumps({"groups": groups, "made_at": now, "orders": sons,
                                   "notes": [str(x)[:200] for x in (nest.get("notes") or [])][:50]}), bid))
        return self.batch_material(bid)

    def cut(self, bid: int, sons: list[str]) -> dict:
        """The batch's saved nest is cut: stock moves as it says."""
        b = self.batch_material(bid)
        if b["cut_at"]:
            raise StockError("This batch is already cut.")
        nest = b["nest"]
        if not nest:
            raise StockError("Nest the batch first.")
        now = _now()
        added = 0
        with self.db.tx() as c:
            used = [bar["stock_id"] for g in nest["groups"] for bar in g["bars"] if bar["stock_id"]]
            for sid in used:
                st = c.execute("SELECT status, son FROM stock_items WHERE id = ?", (sid,)).fetchone()
                if not st or st[0] not in ("free", "reserved") or (st[0] == "reserved" and st[1] not in sons):
                    raise StockError(f"Stock piece #{sid} has been taken since the batch was nested; nest it again.")
            for sid in used:
                c.execute("UPDATE stock_items SET status='used', updated=?, notes=? WHERE id=?",
                          (now, f"cut in {b['name']}", sid))
            if sons:
                c.execute(f"UPDATE stock_items SET status='free', son=NULL, updated=? WHERE status='reserved' "
                          f"AND son IN ({','.join('?' * len(sons))})", (now, *sons))
            for g in nest["groups"]:
                cost = None
                hit = self.catalogue.find(g["designation"], g["catalogue_grade"])
                if hit and hit["price"] is not None:
                    kgm = hit.get("kg_per_m")
                    cost = hit["price"] if hit["basis"] == "tonne" else (hit["price"] / kgm * 1000 if kgm else None)
                for i, bar in enumerate(g["bars"]):
                    if bar["remnant_mm"] > 0:
                        src = f"remnant of {b['name']}, {g['designation']} bar {i + 1}" + (
                            f" (from stock #{bar['stock_id']})" if bar["stock_id"] else "")
                        c.execute("""INSERT INTO stock_items(designation, grade, length_mm, kind, status, source,
                                     cost_per_t, received, updated) VALUES(?,?,?,?,?,?,?,?,?)""",
                                  (g["designation"], g["catalogue_grade"], bar["remnant_mm"], "remnant", "free",
                                   src, cost, now, now))
                        added += 1
            if sons:
                # Bars bought for these orders were cut with them: their lines are done, not booked into stock.
                c.execute(f"UPDATE buy_lines SET status='Received', ref=trim(ref || ' (cut in ' || ? || ')'), updated=? "
                          f"WHERE status != 'Received' AND son IN ({','.join('?' * len(sons))})",
                          (b["name"], now, *sons))
            c.execute("UPDATE batches SET status = 'Cut', cut_at = ? WHERE id = ?", (now, bid))
        return {**self.batch_material(bid), "used": len(used), "remnants_added": added}
