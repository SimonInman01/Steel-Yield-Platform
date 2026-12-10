"""Pricing a bill of work from a rates table: flat, looked up, banded, formula."""

from __future__ import annotations

from pathlib import Path

import pytest

from src import pricing

ROOT = Path(__file__).resolve().parent.parent


def _row(**kw):
    base = {"drawing": "D1", "assembly": "A1", "line": "PART", "mark": "P1",
            "release": "BLOCKED_RFI", "qty_total": "2"}
    base.update({k: str(v) for k, v in kw.items()})
    return base


def _rates(items, currency="GBP"):
    return {"currency": currency, "items": items}


def test_flat_rate():
    priced = pricing.price([_row(paint_m2_total=10)], _rates({"paint": {"measure": "paint_m2", "rate": 9.5}}))
    assert priced[0]["cost"] == 95.0 and priced[0]["rule"] == "flat"
    assert priced[0]["status"] == "PRICED_PART_NOT_RELEASED"


def test_lookup_takes_the_most_specific_key():
    r = _rates({"steel": {"measure": "steel_t", "by": ["grade", "family"],
                          "rates": {"S355*/*": 1450, "S355J2/HEA": 1500, "*/*": 1400}}})
    a = pricing.price([_row(grade="S355J2", family="HEA", kg_total=1000)], r)[0]
    b = pricing.price([_row(grade="S355J2", family="IPE", kg_total=1000)], r)[0]
    c = pricing.price([_row(grade="S275", family="IPE", kg_total=500)], r)[0]
    assert (a["cost"], b["cost"], c["cost"]) == (1500, 1450, 700)
    assert a["rule"] == "grade/family S355J2/HEA"


def test_bands_on_a_parent_parameter():
    r = _rates({"cut": {"measure": "plate_cut_m", "by": "thickness_mm",
                        "bands": {"0-12": 4, "12-25": 7, "25+": 12}}})
    got = [pricing.price([_row(thickness_mm=t, plate_cut_perimeter_mm_total=2000)], r)[0]["cost"]
           for t in (10, 12, 40)]
    assert got == [8, 14, 24]


def test_formula_per_hole_diameter():
    r = _rates({"drill": {"measure": "holes", "formula": "0.5 + 0.01 * material_t_mm * diameter_mm"}})
    lines = pricing.price([_row(material_t_mm=10, holes_by_diameter="22x2|18x1")], r)
    by_d = {ln["note"]: ln for ln in lines}
    assert by_d["d22"]["quantity"] == 4 and by_d["d22"]["cost"] == pytest.approx(4 * 2.7)
    assert by_d["d18"]["quantity"] == 2 and by_d["d18"]["cost"] == pytest.approx(2 * 2.3)


def test_minimum_charge():
    r = _rates({"b": {"measure": "bought_in_each", "rate": 0.6, "min": 2}})
    line = pricing.price([{"line": "BOUGHT_IN", "qty_total": "1"}], r)[0]
    assert line["cost"] == 2 and "minimum" in line["rule"]


def test_what_cannot_be_priced_says_so_and_the_total_says_incomplete():
    r = _rates({"steel": {"measure": "steel_t", "by": "grade", "rates": {"S355*": 1450}},
                "drill": {"measure": "holes", "formula": "material_t_mm"}})
    rows = [_row(grade="S275", kg_total=100),           # no rate for the grade
            _row(grade="S355", kg_total=""),            # no weight
            _row(grade="S355", kg_total=100, holes_by_diameter="22x1"),  # formula input missing
            {"line": "HOLES_SEEN", "holes_total": "7"}]  # not assigned to parts
    priced = pricing.price(rows, r)
    unpriced = [p for p in priced if p["status"] == "UNPRICED"]
    assert [p["rule"].split(" ")[0] for p in unpriced] == ["no", "no", "formula", "holes"]
    total = pricing.summary(priced, r)[-1]
    assert total["unpriced_lines"] == 4 and total["note"].startswith("incomplete")
    assert total["cost"] == 145.0                     # the one line that could be priced


def test_formulas_cannot_run_code():
    with pytest.raises(ValueError):
        pricing._check_formula("__import__('os').system('x')", "bad")


def test_the_example_rates_load_and_price_a_bill(tmp_path):
    rates = pricing.load(ROOT / "rates" / "example_rates.yaml")
    rows = [_row(grade="S355J2", family="HEA", kg_total=800, paint_m2_total=12,
                 end_cuts_total=4, kg_per_m=60, material_t_mm=8, holes_by_diameter="22x3"),
            {"line": "WELD", "weld_size": "a4", "weld_mm": "1500", "weld_joints_unmeasured": "2"}]
    p1, p2, total = pricing.write(rows, rates, tmp_path, "job")
    assert p1.is_file() and p2.is_file()
    assert total["unpriced_lines"] == 0 and total["cost"] > 0


def test_a_bad_rates_file_is_refused(tmp_path):
    f = tmp_path / "r.yaml"
    f.write_text("items:\n  x: {measure: steel_t, rate: 1, bands: {'0-1': 1}, by: grade}\n")
    with pytest.raises(ValueError, match="exactly one"):
        pricing.load(f)
    f.write_text("items:\n  x: {measure: tonnes, rate: 1}\n")
    with pytest.raises(ValueError, match="unknown measure"):
        pricing.load(f)
