"""Activity rates: machine and manual cost models."""

import pytest
import yaml

from src import pricing

RES = {"labour": {"operator": {"rate_per_hour": 30}},
       "machines": {"drill_line": {"overhead_per_year": 54000, "direct_cost_per_year": 18000,
                                   "hours_per_year": 1800, "utilisation_percent": 80}},
       "overheads": {"shop": {"overhead_per_year": 90000, "direct_cost_per_year": 0, "hours_per_year": 3600}}}
ROW = {"line": "PART", "drawing": "D1", "mark": "B1", "qty_total": "2", "holes_by_diameter": "22x3",
       "material_t_mm": "10", "release": "APPROVED_FOR_NC", "paint_m2_total": "4"}


def rates(tmp_path, item):
    p = tmp_path / "r.yaml"
    p.write_text(yaml.safe_dump({"currency": "GBP", "resources": RES, "items": {"x": item}}))
    return pricing.load(p)


def cost(tmp_path, item, row=ROW):
    got = pricing.price([row], rates(tmp_path, item))
    assert got, "nothing priced"
    return got[0]


def test_hourly_costs():
    assert pricing.hourly(RES, "machines", "drill_line") == pytest.approx(72000 / 1440)   # 50/h
    assert pricing.hourly(RES, "overheads", "shop") == 25
    assert pricing.hourly(RES, "labour", "operator") == 30


@pytest.mark.parametrize("costing, rate, per_unit", [
    ({"kind": "machine", "model": "flat"}, 1.0, 1.0),
    ({"kind": "machine", "model": "rate_plus_labour", "minutes": 2, "labour": "operator", "operators": 1}, 1.0, 1.0 + 1.0),
    ({"kind": "machine", "model": "machine_hour", "minutes": 1.2, "machine": "drill_line", "labour": "operator"}, None, 1.0 + 0.6),
    ({"kind": "machine", "model": "machine_hour", "minutes": 1.2, "machine": "drill_line"}, 0.25, 0.25 + 1.0),
    ({"kind": "manual", "model": "flat"}, 2.0, 2.0),
    ({"kind": "manual", "model": "rate_plus_overhead", "minutes": 6, "overhead": "shop"}, 2.0, 2.0 + 2.5),
])
def test_each_model_builds_its_unit_cost(tmp_path, costing, rate, per_unit):
    item = {"measure": "holes", "costing": costing}
    if rate is not None:
        item["rate"] = rate
    line = cost(tmp_path, item)
    assert line["status"] == "PRICED"
    assert float(line["rate"]) == pytest.approx(per_unit)
    assert float(line["cost"]) == pytest.approx(per_unit * 6)          # 3 holes x 2 off


def test_minutes_by_formula(tmp_path):
    line = cost(tmp_path, {"measure": "holes", "rate": 0, "costing": {
        "kind": "machine", "model": "rate_plus_labour", "minutes": "0.5 + 0.1 * material_t_mm", "labour": "operator"}})
    assert float(line["rate"]) == pytest.approx(1.5 / 60 * 30)


def test_bad_costing_is_refused(tmp_path):
    with pytest.raises(ValueError, match="needs minutes"):
        rates(tmp_path, {"measure": "holes", "rate": 1, "costing": {"kind": "manual", "model": "rate_plus_overhead",
                                                                      "overhead": "shop"}})
    with pytest.raises(ValueError, match="not one of"):
        rates(tmp_path, {"measure": "holes", "rate": 1, "costing": {"kind": "manual", "model": "machine_hour"}})
    with pytest.raises(ValueError, match="resources.machines"):
        rates(tmp_path, {"measure": "holes", "costing": {"kind": "machine", "model": "machine_hour", "minutes": 1,
                                                          "machine": "laser"}})
    with pytest.raises(ValueError, match="exactly one"):
        rates(tmp_path, {"measure": "holes", "costing": {"kind": "machine", "model": "flat"}})
