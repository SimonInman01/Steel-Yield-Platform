"""The database behind Steel Yield: catalogue, import review, sales orders, nesting."""

import pytest

from quoting.catalogue import Catalogue, CatalogueError
from quoting.db import DB
from quoting.sales import Sales, SalesError


@pytest.fixture
def db(tmp_path):
    return DB(tmp_path / "steel_yield.db")


def test_catalogue_prices_per_tonne_and_per_metre_with_length_premium(db):
    c = Catalogue(db)
    c.save({"designation": "ub310*40", "grade": "300plus", "price": 1500, "kg_per_m": 40.4,
            "lengths": [{"length_mm": 9000}, {"length_mm": 15000, "premium": 60}]})
    row = {"profile": "UB310*40", "grade": "300PLUS", "qty_total": "2", "length_mm": "12000", "kg_total": "969.6"}
    got = c.price_steel(row)
    assert got["unit"] == "t" and got["rate"] == 1560 and got["cost"] == pytest.approx(0.9696 * 1560, abs=0.01)
    assert "stock 15000" in got["rule"]
    c.bulk([c.items()[0]["id"]], "set_basis", "metre")
    c.bulk([c.items()[0]["id"]], "set_price", 50)
    assert c.price_steel(row)["cost"] == pytest.approx(24 * 110)
    long = c.price_steel({**row, "length_mm": "16000"})
    assert long["long"]


def test_bulk_changes_and_bad_values(db):
    c = Catalogue(db)
    ids = [c.save({"designation": d, "grade": "S355", "price": 1000})["id"] for d in ("IPE200", "HEA100")]
    c.bulk(ids, "adjust_percent", 10)
    assert {i["price"] for i in c.items()} == {1100}
    c.bulk(ids, "add_length", 12000, premium=5)
    c.bulk(ids[:1], "unavailable", 12000)
    assert [L["available"] for i in c.items() for L in i["lengths"]] in ([0, 1], [1, 0])
    with pytest.raises(CatalogueError):
        c.bulk(ids, "set_price", "lots")
    with pytest.raises(CatalogueError):
        c.save({"designation": "IPE200", "grade": "S355"})


def test_import_shows_new_changed_and_missing_before_saving(db):
    c = Catalogue(db)
    c.save({"designation": "UB310*40", "grade": "300PLUS", "price": 1500, "lengths": [{"length_mm": 12000}]})
    c.save({"designation": "PFC250*90", "grade": "300PLUS", "price": 1400, "lengths": [{"length_mm": 12000}]})
    c.save({"designation": "UC200*46", "grade": "300PLUS", "price": 1450})
    csv = ("designation;grade;basis;price;kg_per_m;lengths\n"
           "UB310*40;300PLUS;tonne;1550;;12000 15000+60\n"
           "PFC250*90;300PLUS;tonne;1400;;12000\n"
           "EA100*8;300PLUS;metre;20;;6000\n"
           "bad;;;x;;\n")
    p = c.import_preview(csv)
    assert p["count"] == {"add": 1, "change": 1, "same": 1, "remove": 1}
    assert len(p["errors"]) == 1
    assert len(c.items()) == 3                                     # nothing saved yet
    ch = next(r for r in p["rows"] if r["action"] == "change")
    assert ch["changes"] == ["price", "lengths"]
    # Take the new line only, keep the old price, keep what is not in the file.
    r = c.import_apply(csv, [x["key"] for x in p["rows"] if x["action"] == "add"], [])
    assert (r["added"], r["changed"], r["removed"]) == (1, 0, 0)
    assert c.find("UB310*40", "300PLUS")["price"] == 1500
    r = c.import_apply(csv, [ch["key"]], [x["id"] for x in p["rows"] if x["action"] == "remove"])
    assert (r["changed"], r["removed"]) == (1, 1)
    assert c.import_preview(csv)["count"] == {"add": 0, "change": 0, "same": 3, "remove": 0}


def test_won_quote_raises_an_order_and_only_live_orders_batch(db):
    s = Sales(db)
    cust = s.save_customer({"name": "Eltham Steel", "locations": [{"label": "Yard", "address": "1 Road"}]})
    assert cust["locations"][0]["label"] == "Yard"
    with pytest.raises(SalesError):
        s.save_customer({"name": "eltham steel"})
    db.sync_quote({"number": "Q00001", "customer": "Eltham Steel", "created": "2026-12-01T10:00:00",
                   "status": "READY", "sales_status": "Won", "result": {}}, db.path.parent)
    so = s.raise_order("Q00001")
    assert so["son"] == "SO00001" and s.raise_order("Q00001")["son"] == "SO00001"
    assert s.orders(month="2026-12", customer=str(cust["id"]))[0]["son"] == "SO00001"
    s.set_order("SO00001", "Complete")
    with pytest.raises(SalesError):
        s.make_batch("B1", ["SO00001"])
    with pytest.raises(SalesError):
        s.live_lines(["SO00001"])


def _line(mark, profile="UB310*32", length=486, qty=1, tilt=(-4.99, -4.99), family="UB", code="I"):
    import json
    return {"line": "PART", "mark": mark, "profile": profile, "family": family, "grade": "300PLUS",
            "qty": qty, "length_mm": length, "kg_per_m": 32.0, "order": "SO00001", "quote": "Q1",
            "data": json.dumps({"dstv_code": code}),
            "nest": json.dumps({"h": 298, "b": 149, "tw": 5.5, "tf": 8, "code": code,
                                "tiltS": tilt[0], "tiltE": tilt[1], "flS": 0, "flE": 0, "flangeAngle": 0})}


def test_parts_go_to_the_engine_in_its_own_form():
    from quoting.nesting import nc_parts
    parts, skipped = nc_parts([_line("M/179"), _line("P1", "PLT10*200", family="PLT", code="B"),
                               {"line": "WELD", "mark": ""}])
    assert [p["mark"] for p in parts] == ["M/179"] and skipped[0]["mark"] == "P1"
    p = parts[0]
    assert (p["code"], p["h"], p["b"], p["tiltS"], p["tiltE"], p["lot"]) == ("I", 298, 149, -4.99, -4.99, "SO00001")


def test_parallel_skewed_ends_lie_with_their_lean_from_the_drawing(tmp_path):
    """M/179's two ends lean the same way: one signed tilt for both."""
    import json

    from quoting.db import _end_cuts
    doc = {"assemblies": [{"parts": [{"part_mark": "M/179", "profile": {"designation": "UB310*32", "depth_mm": 298,
            "width_mm": 149, "dstv_code": "I"}, "features": {"end_cuts": [
            {"end": "START", "normal": [-0.996195, -0.087157, 0], "angle_deg": 4.99},
            {"end": "FINISH", "normal": [0.996195, 0.087151, 0], "angle_deg": 4.99}]}}]}]}
    (tmp_path / "x_Fabrication_Features.json").write_text(json.dumps(doc))
    n = _end_cuts(tmp_path)[("M/179", "UB310*32")]["nest"]
    assert n["tiltS"] == n["tiltE"] and round(abs(n["tiltS"]), 1) == 5.0


def test_the_engine_shares_one_cut_between_parallel_ends(tmp_path):
    """Runs the bevel nest engine itself (node) on two M/179s."""
    import json
    import shutil
    import subprocess
    from pathlib import Path

    from quoting.nesting import nc_parts
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    engine = Path(__file__).resolve().parent.parent / "quoting" / "static" / "nest_engine.js"
    parts, _ = nc_parts([_line("M/179", qty=2)])
    script = tmp_path / "run.js"
    script.write_text(engine.read_text() + """
const cfg = DEFAULTS(); cfg.pair_mitres = true; cfg.machine.pair_tol = 0.25;
cfg.supply.stock = {open: [6000]}; cfg.price.base_gbp_t = 1500;
const prep = prepare(PARTS, {lookup: () => null, byDims: () => null, regionAlias: () => ''}, cfg, {});
const r = nestOne(prep.groups[0], cfg);
console.log(JSON.stringify({ex: prep.exceptions.length, bars: r.scen.std.sum.bars, shared: r.scen.std.sum.mitre_shared}));
""".replace("PARTS", json.dumps(parts)))
    out = json.loads(subprocess.run([node, str(script)], capture_output=True, text=True, check=True).stdout)
    assert out == {"ex": 0, "bars": 1, "shared": 1}


def test_angled_cuts_keep_the_safe_clamp_roller_clearance(tmp_path):
    """Old saved roller heights (150/400 at clamp axis 200) are impossible: the engine must use the larger clearance."""
    import json
    import shutil
    import subprocess
    from pathlib import Path

    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    engine = Path(__file__).resolve().parent.parent / "quoting" / "static" / "nest_engine.js"
    script = tmp_path / "clamp.js"
    script.write_text(engine.read_text() + """
const m = DEFAULTS().machine, old = Object.assign({}, m, {roller_y: [150, 400]});
console.log(JSON.stringify([m, old].map(x => [30, 45].map(a => Math.round(xLimit(a, 300, x))))));
""")
    out = json.loads(subprocess.run([node, str(script)], capture_output=True, text=True, check=True).stdout)
    assert out == [[157, 191], [157, 191]]
