"""Stock: bars and remnants held, reserving on sales orders, buying, and cutting a batch."""

import json

import pytest

from quoting.catalogue import Catalogue
from quoting.db import DB
from quoting.sales import Sales
from quoting.stock import Stock, StockError


@pytest.fixture
def env(tmp_path):
    db = DB(tmp_path / "steel_yield.db")
    cat = Catalogue(db)
    cat.save({"designation": "IPE200", "grade": "S275", "price": 1000, "kg_per_m": 22.4,
              "lengths": [{"length_mm": 6000}, {"length_mm": 12000}]})
    sales = Sales(db)
    stock = Stock(db, cat)
    with db.tx() as c:
        for n in ("Q1", "Q2"):
            c.execute("INSERT INTO quotes(number, customer, total, currency) VALUES(?, 'C', 100, 'GBP')", (n,))
    return db, sales, stock


PARTS = [{"key": "SO00001|D|A|a", "length": 2500.0}, {"key": "SO00001|D|A|b", "length": 4000.0}]


def bar(L, pieces, rem, sid=None):
    return {"L": L, "stock_id": sid, "pieces": pieces, "remnant_mm": rem,
            "view": [{"t": "part", "s": 10, "e": 2510, "k": pieces[0]}]}


def test_book_in_one_row_a_piece_valued_from_the_catalogue(env):
    _, _, st = env
    got = st.book_in({"designation": "ipe 200", "grade": "s275", "length_mm": 6000, "qty": 3, "location": "R1"})
    assert len(got) == 3 and {g["status"] for g in got} == {"free"}
    assert got[0]["designation"] == "IPE200" and got[0]["cost_per_t"] == 1000
    assert st.items(status="free")[0]["kg"] == pytest.approx(134.4)
    with pytest.raises(StockError):
        st.book_in({"designation": "IPE200", "grade": "S275", "length_mm": 0})


def test_reserve_takes_free_pieces_and_lists_what_to_buy(env):
    _, sales, st = env
    o = sales.raise_order("Q1")
    rem = st.book_in({"designation": "IPE200", "grade": "S275", "length_mm": 3000, "kind": "remnant"})[0]
    nest = {"groups": [{"profile": "IPE200", "grade": "S275", "bars": [
        bar(3000, ["SO00001|D|A|a"], 0, rem["id"]), bar(6000, ["SO00001|D|A|b"], 1980)]}]}
    m = st.reserve(o["son"], nest, PARTS)
    assert [p["id"] for p in m["pieces"]] == [rem["id"]]
    assert [(b["length_mm"], b["qty"], b["status"]) for b in m["buy"]] == [(6000, 1, "To order")]
    assert m["nest"]["groups"][0]["bars"][0]["kind"] == "remnant"
    # A second order cannot take the same piece.
    o2 = sales.raise_order("Q2")
    with pytest.raises(StockError, match="no longer free"):
        st.reserve(o2["son"], {"groups": [{"profile": "IPE200", "grade": "S275",
                                           "bars": [bar(3000, ["SO00001|D|A|a"], 0, rem["id"])]}]}, PARTS)
    # Ordered bars count against what reserving again needs; released pieces come back.
    st.set_buy(m["buy"][0]["id"], "Ordered", "PO7")
    m = st.reserve(o["son"], nest, PARTS)
    assert [b["status"] for b in m["buy"]] == ["Ordered"]
    m = st.release(o["son"])
    assert not m["pieces"] and m["nest"] is None
    assert st.items(status="free")[0]["id"] == rem["id"]


def test_received_bars_are_reserved_to_their_order(env):
    _, sales, st = env
    o = sales.raise_order("Q1")
    m = st.reserve(o["son"], {"groups": [{"profile": "IPE200", "grade": "S275",
                                          "bars": [bar(6000, ["SO00001|D|A|a"], 3480)]}]}, PARTS)
    st.set_buy(m["buy"][0]["id"], "Received", "DN1", "R2")
    got = st.items(son=o["son"])
    assert len(got) == 1 and got[0]["status"] == "reserved" and got[0]["location"] == "R2"


def test_a_nest_that_does_not_fit_is_refused(env):
    _, sales, st = env
    o = sales.raise_order("Q1")
    with pytest.raises(StockError, match="shorter"):
        st.reserve(o["son"], {"groups": [{"profile": "IPE200", "grade": "S275",
                                          "bars": [bar(3000, ["SO00001|D|A|b"], 0)]}]}, PARTS)
    with pytest.raises(StockError, match="does not match"):
        st.reserve(o["son"], {"groups": [{"profile": "IPE200", "grade": "S275",
                                          "bars": [bar(6000, ["nope"], 0)]}]}, PARTS)


def test_cutting_a_batch_uses_its_pieces_and_books_remnants_in(env):
    db, sales, st = env
    o = sales.raise_order("Q1")
    a = st.book_in({"designation": "IPE200", "grade": "S275", "length_mm": 6000})[0]
    b = st.book_in({"designation": "IPE200", "grade": "S275", "length_mm": 6000})[0]
    st.reserve(o["son"], {"groups": [{"profile": "IPE200", "grade": "S275", "bars": [
        bar(6000, ["SO00001|D|A|a"], 3480, a["id"]), bar(6000, ["SO00001|D|A|b"], 1980, b["id"])]}]}, PARTS)
    batch = sales.make_batch("Monday", [o["son"]])
    # Together the two pieces fit one bar: b is not needed and goes back to free.
    st.save_batch_nest(batch["id"], {"groups": [{"profile": "IPE200", "grade": "S275", "bars": [
        bar(6000, ["SO00001|D|A|a"], 3480, a["id"])]}]}, PARTS, [o["son"]])
    with db.tx() as c:
        c.execute("INSERT INTO buy_lines(son, designation, grade, length_mm, qty, created, updated) "
                  "VALUES(?, 'IPE200', 'S275', 6000, 1, 'x', 'x')", (o["son"],))
    done = st.cut(batch["id"], [o["son"]])
    assert [b["status"] for b in st.buy()] == ["Received"] and "Monday" in st.buy()[0]["ref"]
    assert done["used"] == 1 and done["remnants_added"] == 1 and done["cut_at"]
    by = {i["id"]: i for i in st.items()}
    assert by[a["id"]]["status"] == "used" and by[b["id"]]["status"] == "free"
    rem = [i for i in by.values() if i["kind"] == "remnant"]
    assert rem[0]["length_mm"] == 3480 and rem[0]["status"] == "free" and "Monday" in rem[0]["source"]
    with pytest.raises(StockError, match="already cut"):
        st.cut(batch["id"], [o["son"]])
    assert json.loads(db.one("SELECT nest FROM batches WHERE id = ?", (batch["id"],))["nest"])["groups"]
