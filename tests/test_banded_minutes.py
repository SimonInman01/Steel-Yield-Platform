"""Times that depend on the part: minutes looked up like a rate, upper-inclusive
bands, nested tables, and the minutes and hours every quote now carries."""

import pytest
import yaml

from src import pricing

RES = {"machines": {"drill_line": {"overhead_per_year": 120000, "hours_per_year": 2400}},
       "overheads": {"shop": {"overhead_per_year": 120000, "hours_per_year": 2400}}}   # 50/h each

DRILL = {"measure": "holes", "rate": 0, "costing": {
    "kind": "machine", "model": "machine_hour", "machine": "drill_line",
    "minutes": {"by": ["diameter_mm", "material_t_mm"],
                "upto": [[14, [[10, 1.0], [20, 2.0], [None, 3.0]]],
                         [22, [[10, 4.0], [20, 5.0], [None, 6.0]]],
                         [None, [[10, 7.0], [20, 8.0], [None, 9.0]]]]}}}


def load(tmp_path, items, res=RES):
    p = tmp_path / "r.yaml"
    p.write_text(yaml.safe_dump({"currency": "GBP", "resources": res, "items": items}))
    return pricing.load(p)


def row(**kw):
    base = {"line": "PART", "drawing": "D1", "mark": "B1", "qty_total": "1",
            "release": "APPROVED_FOR_NC"}
    base.update({k: str(v) for k, v in kw.items()})
    return base


@pytest.mark.parametrize("dia, t, mins", [
    (14, 10, 1.0),        # both limits are IN their band
    (14, 10.2, 2.0),      # a UB flange just over 10 mm is in the next
    (18, 10, 4.0), (22, 25, 6.0), (26, 8, 7.0), (40, 30, 9.0),
])
def test_drilling_time_by_diameter_then_thickness(tmp_path, dia, t, mins):
    r = load(tmp_path, {"drilling": DRILL})
    line = pricing.price([row(holes_by_diameter=f"{dia}x2", material_t_mm=t)], r)[0]
    assert line["status"] == "PRICED"
    assert float(line["minutes"]) == pytest.approx(2 * mins)
    assert float(line["cost"]) == pytest.approx(2 * mins / 60 * 50, abs=0.005)
    assert line["resource"] == "drill_line"
    assert "diameter_mm" in line["rule"] and "material_t_mm" in line["rule"]


def test_a_missing_field_leaves_the_line_unpriced_never_free(tmp_path):
    r = load(tmp_path, {"drilling": DRILL})
    line = pricing.price([row(holes_by_diameter="22x4")], r)[0]
    assert line["status"] == "UNPRICED"
    assert "material_t_mm" in line["rule"] and line["minutes"] == ""


def test_a_value_may_be_a_rule_of_its_own(tmp_path):
    handling = {"measure": "pieces", "rate": 0, "costing": {
        "kind": "manual", "model": "rate_plus_overhead", "overhead": "shop",
        "minutes": {"by": "dstv_code", "rates": {
            "B": 1.0,
            "*": {"by": "kg_each", "upto": [[50, 5.0], [250, 10.0], [None, 25.0]]}}}}}
    r = load(tmp_path, {"handling": handling})
    got = pricing.price([row(dstv_code="B", kg_each=80, qty_total=3),
                         row(dstv_code="I", kg_each=250, qty_total=2),
                         row(dstv_code="I", kg_each=251, qty_total=1)], r)
    assert [float(g["minutes"]) for g in got] == [3.0, 20.0, 25.0]
    assert got[2]["rule"].count("kg_each >250") == 1


def test_bands_still_read_lower_in_upper_out(tmp_path):
    r = load(tmp_path, {"paint": {"measure": "paint_m2", "rate": 0, "costing": {
        "kind": "manual", "model": "rate_plus_overhead", "overhead": "shop",
        "minutes": {"by": "thickness_mm", "bands": {"0-10": 1, "10+": 2}}}}})
    a, b = pricing.price([row(paint_m2_total=1, thickness_mm=9.9),
                          row(paint_m2_total=1, thickness_mm=10)], r)
    assert (float(a["minutes"]), float(b["minutes"])) == (1.0, 2.0)


def test_summary_adds_up_hours_per_item_and_in_total(tmp_path):
    r = load(tmp_path, {"drilling": DRILL, "paint": {"measure": "paint_m2", "rate": 9.5}})
    priced = pricing.price([row(holes_by_diameter="18x30", material_t_mm=8, paint_m2_total=4)], r)
    summ = {s["item"]: s for s in pricing.summary(priced, r)}
    assert summ["drilling"]["hours"] == 2.0 and summ["drilling"]["resource"] == "drill_line"
    assert summ["paint"]["hours"] == ""                       # a flat rate carries no time
    assert summ["TOTAL"]["hours"] == 2.0
    assert pricing.hours_by_resource(priced) == {"drill_line": 2.0}


@pytest.mark.parametrize("minutes, why", [
    ({"by": "kg_each", "upto": [[250, 10], [50, 5]]}, "rising"),
    ({"by": "kg_each", "upto": [[None, 10], [50, 5]]}, "last"),
    ({"upto": [[50, 5]]}, "needs 'by'"),
    ({"by": "kg_each", "upto": [[50, [[1, 2]]]]}, "second field"),
    ({"by": "kg_each", "rate": 1, "upto": [[50, 5]]}, "exactly one"),
    ({"by": "kg_each", "upto": [[50, "x"]]}, "not a number"),
])
def test_a_bad_time_table_is_refused_on_load(tmp_path, minutes, why):
    with pytest.raises(ValueError, match=why):
        load(tmp_path, {"x": {"measure": "pieces", "rate": 0, "costing": {
            "kind": "manual", "model": "rate_plus_overhead", "overhead": "shop",
            "minutes": minutes}}})


def test_priced_csv_and_summary_carry_the_time(tmp_path):
    r = load(tmp_path, {"drilling": DRILL})
    p1, p2, total = pricing.write([row(holes_by_diameter="18x6", material_t_mm=8)], r,
                                  tmp_path, "job")
    head1 = p1.read_text(encoding="utf-8-sig").splitlines()[0].split(";")
    head2 = p2.read_text(encoding="utf-8-sig").splitlines()[0].split(";")
    assert "minutes" in head1 and "resource" in head1 and "hours" in head2
    assert total["hours"] == pytest.approx(0.4)
