"""Inside the Steel Yield suite: stock is the main Inventory, and orders are left for its Nesting page."""

import json
import sqlite3
import threading

import pytest

from quoting.catalogue import Catalogue
from quoting.db import DB
from quoting.inventory import InventoryStock
from quoting.sales import Sales
from quoting.stock import StockError


def row(id_, L, qty=1, size="305x165x40", **k):
    return {"id": id_, "uid": "u-" + id_, "serial_no": "SN-" + id_, "stock_attr": "PRIME", "classification": "USABLE", "shape": "UB",
            "size": size, "grade": "S355", "qty": qty, "length_mm": L, "width_mm": 0, "heat_no": "H1", "location": "R1", "history": [], **k}


class Env:
    def __init__(self, tmp, rows):
        self.path = tmp / "procure.sqlite"
        with sqlite3.connect(self.path) as c:
            c.execute("CREATE TABLE sy_kv_store (namespace TEXT PRIMARY KEY, payload_json TEXT NOT NULL, updated_at INTEGER NOT NULL, updated_by TEXT)")
        self.put("inventory_stock", rows)
        self.db = DB(tmp / "steel_yield.db")
        cat = Catalogue(self.db)
        cat.save({"designation": "UB305*165*40", "grade": "S355", "price": 1000, "kg_per_m": 40.3, "lengths": [{"length_mm": 12000}]})
        self.sales, self.st = Sales(self.db), InventoryStock(self.db, cat, self.path)
        with self.db.tx() as c:
            for n in ("Q1", "Q2"):
                c.execute("INSERT INTO quotes(number, customer, total, currency) VALUES(?, 'C', 100, 'GBP')", (n,))

    def put(self, ns, data):
        with sqlite3.connect(self.path) as c:
            c.execute("REPLACE INTO sy_kv_store VALUES(?,?,0,'t')", (ns, json.dumps(data)))

    def get(self, ns):
        with sqlite3.connect(self.path) as c:
            r = c.execute("SELECT payload_json FROM sy_kv_store WHERE namespace=?", (ns,)).fetchone()
        return json.loads(r[0]) if r else None


def nest(son, *bars):
    return {"groups": [{"profile": "UB305*165*40", "grade": "S355", "bars": [
        {"L": L, "stock_id": sid, "pieces": [f"{son}|D|A|a"], "remnant_mm": 0, "view": [{"t": "part", "s": 10, "e": 2510, "k": f"{son}|D|A|a"}]}
        for L, sid in bars]}]}


def parts(son):
    return [{"key": f"{son}|D|A|a", "length": 2500.0}]


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path, [row("STK-0001", 6000, 3), row("OFF-0002", 3000, stock_attr="OFFCUT"), row("STK-0003", 6000, classification="UNUSABLE"),
                          row("STK-0004", 6000, size="9x9x9 ODD")])


def test_held_reads_inventory_offcuts_first(env):
    got = env.st.held("UB305*165*40", "S355")
    assert [(h["id"], h["L"], h["status"]) for h in got] == [("OFF-0002/1", 3000, "free"), ("STK-0001/1", 6000, "free"),
                                                            ("STK-0001/2", 6000, "free"), ("STK-0001/3", 6000, "free")]
    assert env.st.unknown() == ["UB 9x9x9 ODD S355"]


def test_reserving_marks_the_row_and_no_other_order_gets_it(env):
    a, b = env.sales.raise_order("Q1")["son"], env.sales.raise_order("Q2")["son"]
    m = env.st.reserve(a, nest(a, (6000, "STK-0001/1"), (6000, "STK-0001/2"), (12000, None)), parts(a))
    assert len(m["pieces"]) == 2 and m["short"] == 0 and [(x["length_mm"], x["qty"]) for x in m["buy"]] == [(12000, 1)]
    r = env.get("inventory_stock")[0]
    assert r["reserved"] == {a: 2} and r["qty"] == 3 and r["history"][-1]["action"] == "Reserved"
    assert len(env.st.held("UB305*165*40", "S355")) == 4 - 2
    assert [h["status"] for h in env.st.held("UB305*165*40", "S355", [a])].count("reserved") == 2
    with pytest.raises(StockError, match="no longer free"):
        env.st.reserve(b, nest(b, (6000, "STK-0001/1"), (6000, "STK-0001/2")), parts(b))
    assert env.get("inventory_stock")[0]["reserved"] == {a: 2}            # the refusal changed nothing
    env.st.reserve(a, nest(a, (6000, "STK-0001/1")), parts(a))            # again: what it held is let go first
    assert env.get("inventory_stock")[0]["reserved"] == {a: 1}
    assert env.st.summary()[a]["reserved"] == 1
    env.st.release(a)
    assert "reserved" not in env.get("inventory_stock")[0]


def test_two_people_reserving_at_once_never_share_a_bar(tmp_path):
    env = Env(tmp_path, [row("STK-0001", 6000)])
    sons, out = [env.sales.raise_order(q)["son"] for q in ("Q1", "Q2")], []

    def go(s):
        try:
            env.st.reserve(s, nest(s, (6000, "STK-0001/1")), parts(s))
            out.append("ok")
        except StockError:
            out.append("refused")
    ts = [threading.Thread(target=go, args=(s,)) for s in sons]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(out) == ["ok", "refused"] and sum(env.get("inventory_stock")[0]["reserved"].values()) == 1


def test_received_bars_go_into_inventory_reserved_with_their_heat(env):
    a = env.sales.raise_order("Q1")["son"]
    m = env.st.reserve(a, nest(a, (12000, None)), parts(a))
    env.st.set_buy(m["buy"][0]["id"], "Received", "PO7", "R9", "HT 55")
    r = env.get("inventory_stock")[0]
    assert (r["shape"], r["size"], r["grade"], r["length_mm"], r["qty"], r["heat_no"], r["location"], r["po_ref"]) == \
        ("UB", "305x165x40", "S355", 12000, 1, "HT 55", "R9", "PO7")
    assert r["reserved"] == {a: 1} and r["uid"] and len({x["id"] for x in env.get("inventory_stock")}) == 5
    assert not env.st.items(son="SO99999") and len(env.st.items(son=a)) == 1


def got(*sons, qty=2):
    return {"orders": list(sons), "customers": {s: "Cust" for s in sons}, "parts": [
        {"key": f"{s}|D|A|a", "mark": "a", "name": "UB305*165*40", "code": "I", "qty": qty, "length": 2500.0, "grade": "S355", "kgm": 40.3,
         "tiltS": 0, "tiltE": 5.0, "order": s, "holes": 4} for s in sons]}


def test_orders_wait_for_nesting_in_its_own_form(env):
    a, b = env.sales.raise_order("Q1")["son"], env.sales.raise_order("Q2")["son"]
    assert env.st.send(got(a))["pieces"] == 2
    c = env.get("nest_orders")["lists"][0]["cuts"][0]
    assert (c["shape"], c["size"], c["grade"], c["qty"], c["len"], c["so"], c["cut_type"], c["endDeg"], c["holes"]) == \
        ("UB", "305x165x40", "S355", 2, 2500.0, a, "BEVEL", 5.0, 4)
    env.st.send(got(a, b), {"name": "Monday"})                            # the batch takes the order's own list's place
    lists = env.get("nest_orders")["lists"]
    assert [(n["name"], n["orders"]) for n in lists] == [("Monday", [a, b])]
    env.st.release(a)                                                     # letting material go is not taking it off the saw's list
    assert env.get("nest_orders")["lists"][0]["orders"] == [a, b]
    env.st.withdraw(a)
    n = env.get("nest_orders")["lists"][0]
    assert n["orders"] == [b] and {x["so"] for x in n["cuts"]} == {b}


def test_a_cut_order_is_shown_cut_and_asks_for_nothing_more(env):
    a = env.sales.raise_order("Q1")["son"]
    env.st.reserve(a, nest(a, (12000, None)), parts(a))
    env.put("nest_orders", {"lists": [], "cut": {}, "done": {a: "2026-01-02T00:00:00"}})
    assert env.st.buy() == [] and env.st.summary()[a]["cut_at"] and env.st.batches([{"orders": [a], "status": "Made"}])[0]["status"] == "Cut"
    for call in (lambda: env.st.reserve(a, nest(a, (12000, None)), parts(a)), lambda: env.st.send(got(a))):
        with pytest.raises(StockError, match="already cut"):
            call()


def test_its_own_stock_and_batch_cut_are_closed(env):
    for call in (lambda: env.st.book_in({}), lambda: env.st.update(1, {}), lambda: env.st.remove(1), lambda: env.st.cut(1, [])):
        with pytest.raises(StockError):
            call()


def test_no_inventory_file_changes_nothing(env):
    a = env.sales.raise_order("Q1")["son"]
    env.path.unlink()
    with pytest.raises(StockError, match="could not be found"):
        env.st.reserve(a, nest(a, (12000, None)), parts(a))
    assert not env.path.exists()


def test_a_price_for_any_grade_never_mixes_grades(tmp_path):
    env = Env(tmp_path, [row("STK-0001", 6000, grade="S275"), row("STK-0002", 6000)])
    env.st.catalogue.save({"designation": "UB203*133*25", "grade": "", "price": 900, "kg_per_m": 25.1, "lengths": [{"length_mm": 12000}]})
    env.put("inventory_stock", [row("STK-0001", 6000, size="203x133x25", grade="S275"), row("STK-0002", 6000, size="203x133x25")])
    assert [h["id"] for h in env.st.held("UB203*133*25", "S355")] == ["STK-0002/1"]
    a = env.sales.raise_order("Q1")["son"]
    n = nest(a, (12000, None))
    n["groups"][0].update(profile="UB203*133*25", grade="S420")
    b = env.st.reserve(a, n, parts(a))["buy"][0]
    env.st.set_buy(b["id"], "Received")
    assert (env.get("inventory_stock")[0]["size"], env.get("inventory_stock")[0]["grade"]) == ("203x133x25", "S420")


def test_a_section_with_no_price_still_uses_what_is_held(tmp_path):
    env = Env(tmp_path, [row("STK-0001", 6000, size="203x133x25")])
    st = env.st.stock_for([{"key": "k", "name": "UB203*133*25", "grade": "S355"}], [])
    assert [h["id"] for h in st["UB203*133*25|S355"]["held"]] == ["STK-0001/1"]


def test_a_partly_cut_order_is_not_reserved_afresh(env):
    a = env.sales.raise_order("Q1")["son"]
    env.st.reserve(a, nest(a, (6000, "STK-0001/1")), parts(a))
    rows = env.get("inventory_stock")
    rows[0].pop("reserved")                                               # taken by the cut
    env.put("inventory_stock", rows)
    assert env.st.material(a)["short"] == 1
    env.put("nest_orders", {"lists": [], "cut": {f"{a}|D|A|a": 1}, "done": {}})
    assert (env.st.material(a)["short"], env.st.material(a)["pieces_cut"]) == (0, 1)
    with pytest.raises(StockError, match="partly cut"):
        env.st.reserve(a, nest(a, (6000, "STK-0001/1")), parts(a))
