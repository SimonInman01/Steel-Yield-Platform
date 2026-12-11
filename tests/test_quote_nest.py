"""Material at quote stage: pricing from the quote's own nest."""

import pytest

from quoting import quote_nest as qn


class Cat:
    """A catalogue holding UB203*133*25 in S355 at 1000 per tonne, 6 m and 12 m, 12 m +50/t."""
    def find(self, designation, grade):
        if designation != "UB203*133*25":
            return None
        return {"designation": "UB203*133*25", "grade": "S355", "basis": "tonne", "price": 1000.0,
                "kg_per_m": 25.0, "lengths": [{"length_mm": 6000, "premium": 0.0, "available": True},
                                              {"length_mm": 12000, "premium": 50.0, "available": True}]}


ROWS = [{"line": "PART", "drawing": "D1", "assembly": "B1", "mark": "a", "profile": "UB203*133*25",
         "grade": "S355", "length_mm": "2500", "qty_total": "2", "kg_per_m": "25"},
        {"line": "PART", "drawing": "D1", "assembly": "B1", "mark": "b", "profile": "UB203*133*25",
         "grade": "S355", "length_mm": "4000", "qty_total": "1", "kg_per_m": "25"}]
PARTS = [{"key": "D1|B1|a", "length": 2500.0}, {"key": "D1|B1|b", "length": 4000.0}]


def steel(mark, t):
    return {"drawing": "D1", "assembly": "B1", "line": "PART", "mark": mark, "item": "steel",
            "quantity": t, "cost": 0, "status": "PRICED"}


def nest(fp):
    # Bar 1 (6 m): a, a; 1000 left, a remnant. Bar 2 (12 m): b; 8000 left, a remnant.
    return {"fingerprint": fp, "groups": [{"profile": "UB203*133*25", "grade": "S355", "bars": [
        {"L": 6000, "pieces": ["D1|B1|a", "D1|B1|a"], "remnant_mm": 990},
        {"L": 12000, "pieces": ["D1|B1|b"], "remnant_mm": 7990}]}]}


def test_fingerprint_follows_the_bill():
    fp = qn.fingerprint(ROWS)
    assert fp == qn.fingerprint(list(reversed(ROWS)))
    changed = [dict(ROWS[0], qty_total="3"), ROWS[1]]
    assert qn.fingerprint(changed) != fp


def test_check_refuses_a_stale_or_foreign_nest():
    fp = qn.fingerprint(ROWS)
    with pytest.raises(ValueError, match="changed"):
        qn.check(nest("old"), PARTS, fp)
    bad = nest(fp)
    bad["groups"][0]["bars"][0]["pieces"].append("D9|X|z")
    with pytest.raises(ValueError, match="does not match"):
        qn.check(bad, PARTS, fp)
    over = nest(fp)
    over["groups"][0]["bars"][0]["pieces"] += ["D1|B1|a"]          # 7500 on a 6000 bar
    with pytest.raises(ValueError, match="shorter"):
        qn.check(over, PARTS, fp)
    kept = qn.check(nest(fp), PARTS, fp)
    assert kept["groups"][0]["bars"][0]["scrap_mm"] == 10.0


def test_bars_bought_split_into_parts_and_remnants():
    fp = qn.fingerprint(ROWS)
    kept = qn.check(nest(fp), PARTS, fp)
    priced = [steel("a", 0.125), steel("b", 0.1)]
    rem, notes = qn.price_nest(priced, ROWS, Cat(), kept, 100)
    assert not notes
    # Bars: 6 m at 1000/t = 150; 12 m at 1050/t = 315. Remnants: 0.99 m at 1000 + 7.99 m at 1050.
    bars = 150 + 315
    rem_cost = 0.99 * 0.025 * 1000 + 7.99 * 0.025 * 1050
    assert rem[0]["cost"] == pytest.approx(rem_cost, abs=0.01)
    assert rem[0]["item"] == "remnant" and rem[0]["line"] == "REMNANT"
    parts_cost = sum(p["cost"] for p in priced)
    assert parts_cost + rem[0]["cost"] == pytest.approx(bars, abs=0.02)
    # Shared by net weight: a is 5 m of the 9 m nested.
    assert priced[0]["cost"] == pytest.approx((bars - rem_cost) * 5 / 9, abs=0.01)
    assert "2 bar(s)" in priced[0]["rule"]


def test_remnants_charged_at_the_share_set():
    fp = qn.fingerprint(ROWS)
    kept = qn.check(nest(fp), PARTS, fp)
    rem, _ = qn.price_nest([steel("a", 0.125), steel("b", 0.1)], ROWS, Cat(), kept, 0)
    assert rem[0]["cost"] == 0
    line = qn.summary_line(rem)
    assert line["item"] == "remnant" and line["quantity"] == pytest.approx(8.98 * 0.025, abs=0.001)


def test_features_in_brief():
    pf = {"ends": {"text": "bevel 5°", "both": True},
          "hole_groups": [{"kind": "HOLE", "dia": 22, "count": 4}, {"kind": "SLOT", "dia": 18, "count": 2}],
          "copes": [{}], "notches": [], "corner_cuts": [], "bends": [], "contours": []}
    assert qn.brief(pf) == ["bevel 5° (both ends)", "4 holes Ø22", "2 slots", "1 cope"]
