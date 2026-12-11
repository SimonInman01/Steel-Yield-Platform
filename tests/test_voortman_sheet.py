"""Voortman weldment sheets (Inventor, metric). Set VOORTMAN_DIR to the folder
holding 012-6345.pdf and the others; skipped otherwise."""

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
D = Path(os.environ.get("VOORTMAN_DIR", "/nonexistent"))
pytestmark = pytest.mark.skipif(not (D / "012-6345.pdf").exists(), reason="set VOORTMAN_DIR")


def run(name):
    from src import voortman_sheet as v
    sh = v.read(D / name)
    return sh, v.solve(sh)


def test_bill_read_upward_from_its_header():
    sh, _ = run("012-6345.pdf")
    assert [(p["no"], p["qty"], p["material"]) for p in sh["parts"]] == [
        (1, 3, "012-6346"), (2, 4, "012-6347"), (3, 2, "012-6348")]
    assert sh["parts"][2]["description"] == "HEM-profile 160 L=2960"
    f = sh["title"]["fields"]
    assert f["description"] == "Weldment HD X-rail 3m" and f["scale"] == "1:10"
    assert f["document_id"] == "10146200" and f["version"] == "00"


def test_bill_rows_past_interleaved_notes_and_starred_numbers():
    sh, _ = run("012-6741.pdf")
    assert len(sh["parts"]) == 12 and sh["parts"][0]["kind"] == "NUT"
    sh, _ = run("012-5965.pdf")
    assert [p["no"] for p in sh["parts"]] == [1, 2, 3]


def test_x_rail_placed_and_proved():
    _, r = run("012-6345.pdf")
    assert len(r["placed"]) == 9 and not r["refused"]
    tubes = sorted(round(p["x"][0]) for p in r["placed"] if p["no"] == 1)
    assert tubes == [440, 1440, 2440]
    assert all(p["proved_by"] for p in r["placed"] if p["no"] == 1)
    assert all(c["ok"] for c in r["checks"]) and len(r["checks"]) == 6
    # the tubes rest on the rails' bottom flange
    assert 23.0 in [round(x) for x in r["section"]["levels_mm"]] or 23.3 in r["section"]["levels_mm"]


def test_broken_plan_view():
    _, r = run("012-6355.pdf")
    assert len(r["placed"]) == 10
    assert sorted(round(p["x"][0]) for p in r["placed"] if p["no"] == 1) == [440, 1440, 2440, 3440]
    assert any(c["found"] == "overall length" and c["printed"] == 4010 for c in r["checks"])


def test_weldment_no_view_accounts_for_is_a_parts_list():
    _, r = run("012-6315.pdf")
    assert not r["placed"] and any(x.startswith("ASSEMBLY_GEOMETRY_NOT_READ") for x in r["refused"])


@pytest.mark.parametrize("name", ["012-6325.pdf", "012-6316.pdf"])
def test_plate_weldment_built_in_steps(name):
    """Three step sheets: the base plate traced, its parts found on both faces,
    and the back's pads proved by the printed ordinates."""
    sh, r = run(name)
    assert not r["refused"]
    assert r["scale"]["ratio"] == "1:5"                  # the title block says 1:10
    assert len(r["placed"]) == sum(p["qty"] for p in sh["parts"]) == 19
    sides = {pl["no"]: pl["role"] for pl in r["placed"]}
    assert "front" in sides[2] and "back" in sides[10] and "back" in sides[13]
    assert r["checks"] and all(c["ok"] for c in r["checks"])
    pads = [pl for pl in r["placed"] if pl["no"] in (10, 11, 12)]
    assert all(pl["proved_by"] for pl in pads)
    base = r["contours"][1]
    assert len(base["outer"]) > 8 and len(base["inner"]) >= 3      # stepped, with windows
    assert len(r["holes"]) == 32


def test_x_rail_ifc(tmp_path):
    import ifcopenshell
    import ifcopenshell.geom
    import build_us_beams
    build_us_beams.convert([D / "012-6345.pdf"], tmp_path)
    m = ifcopenshell.open(str(next(tmp_path.glob("*/*.ifc"))))
    st = ifcopenshell.geom.settings()
    st.set("use-world-coords", True)
    ext = []
    for e in m.by_type("IfcBeam") + m.by_type("IfcMember") + m.by_type("IfcPlate"):
        v = ifcopenshell.geom.create_shape(st, e).geometry.verts
        ext.append([(min(v[i::3]) * 1000, max(v[i::3]) * 1000) for i in range(3)])
    assert len(ext) == 9
    xs = [x for e in ext for x in e[0]]
    ys = [y for e in ext for y in e[1]]
    assert max(xs) - min(xs) == pytest.approx(3010, abs=1)
    assert max(ys) - min(ys) == pytest.approx(1086, abs=1)


def test_three_view_weldment_placed_from_plan_front_and_end_view():
    """012-6730: two angles and eight small parts, each a box two or three
    views agree on; the angles' upright legs from the plan's inner bands."""
    sh, r = run("012-6730.pdf")
    assert not r["refused"]
    assert len(r["placed"]) == sum(p["qty"] for p in sh["parts"]) == 10
    by = {}
    for pl in r["placed"]:
        by.setdefault(pl["no"], []).append(pl)
    assert sorted(tuple(round(v) for v in pl["y"]) for no in (1, 2) for pl in by[no]) == [(0, 65), (149, 214)]
    assert [tuple(round(v) for v in pl["y"]) for pl in by[8]] == [(18, 48)]          # hidden under the angle
    assert [tuple(round(v) for v in pl["x"]) for pl in by[7]] == [(1060, 1160)]      # half behind part 6
    assert sum(1 for c in r["checks"] if c["ok"]) >= 25
    assert not any(c["ok"] is False for c in r["checks"])


def test_mirrored_angle_is_swept_the_other_way(tmp_path):
    import ifcopenshell
    import ifcopenshell.geom
    import build_us_beams
    build_us_beams.convert([D / "012-6730.pdf"], tmp_path)
    m = ifcopenshell.open(str(next(tmp_path.glob("*/*.ifc"))))
    st = ifcopenshell.geom.settings()
    st.set("use-world-coords", True)
    for e in m.by_type("IfcMember"):
        import numpy as np
        v = np.array(ifcopenshell.geom.create_shape(st, e).geometry.verts).reshape(-1, 3) * 1000
        top = v[v[:, 2] > v[:, 2].max() - 1]
        # the upright leg stands on the inner side of each angle
        assert round(top[:, 1].min()) in (58, 149) and round(top[:, 1].max()) in (65, 156)


@pytest.mark.parametrize("name", ["012-6873.pdf", "012-6741.pdf"])
def test_profiled_plate_frame_read_by_its_edge_on_plates(name):
    """A frame of profiled 10 mm plates drawn at 1:2 under a 2:1 title block:
    every plate placed from its edge-on bands (or a tab through the plate it
    hangs from), and its profile traced from the view that sees it square on."""
    sh, r = run(name)
    assert not r["refused"]
    assert r["scale"]["ratio"] == "1:2"
    assert len(r["placed"]) == sum(p["qty"] for p in sh["parts"] if p["kind"] != "NUT") == 12
    box = {pl["no"]: pl for pl in r["placed"]}
    side_a, side_b = box[11], box[12]
    assert [round(v) for v in side_a["y"]] == [130, 140] and [round(v) for v in side_b["y"]] == [220, 230]
    assert len(r["contours"]) >= 8
    # the T-shaped side plate is traced, not drawn as its bill rectangle
    assert len(r["contours"][12]["outer"]) > 8


def test_hidden_end_plates_hang_from_their_tabs():
    _, r = run("012-6873.pdf")
    box = {pl["no"]: pl for pl in r["placed"]}
    assert [round(v) for v in box[5]["x"]] == [650, 660] and [round(v) for v in box[5]["z"]] == [216, 408]
    assert [round(v) for v in box[6]["x"]] == [380, 390] and round(box[6]["z"][1]) == 408
    assert [round(v, 1) for v in box[10]["z"]][0] == 295.5            # tab in plate 11's slot


def test_open_box_of_folded_walls():
    """012-6566: base on four angle feet, two plates folded into U's for the
    walls, corner posts, a cross support and four lifting-eye doublers."""
    sh, r = run("012-6566.pdf")
    assert not r["refused"]
    assert r["scale"]["ratio"] == "1:20"                 # the title block says 1:10
    assert len(r["placed"]) == sum(p["qty"] for p in sh["parts"]) - 1 == 18     # the second base-size plate: no place
    assert r["folded"][1]["shape"] == "U"
    by = {}
    for pl in r["placed"]:
        by.setdefault(pl["no"], []).append(pl)
    walls = by[1]
    assert sorted(round(w["y"][0]) for w in walls) == [0, 500] and all(round(w["z"][1]) == 585 for w in walls)
    assert all(round(f["z"][0]) == 0 and round(f["z"][1]) == 120 for f in by[5])          # feet
    base = by[2][0]
    assert len(by[2]) == 1
    # set 3 mm up into the walls for the weld
    assert abs(base["z"][0] - (walls[0]["z"][0] + 3.0)) < 0.2 and [round(v) for v in base["x"]] == [12, 1488]
    assert len(by[7]) == 2 and len(by[6]) == 1                                        # cross support
    assert all(round(d["z"][1]) == 585 for d in by[4])                                  # doublers at the top
    assert any("inferred" in n for n in r["notes"])
