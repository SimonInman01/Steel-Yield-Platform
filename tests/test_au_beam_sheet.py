"""Eltham Steel (Australian, metric) beam sheets: the DROUIN set.

The set is one 49-page PDF. Set AU_PDF to its path to run these; they skip
otherwise, as the drawings are the client's and are not kept in the repo.
"""

import json
import math
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools"), str(ROOT / "app")]

AU_PDF = os.environ.get("AU_PDF")
pytestmark = pytest.mark.skipif(not AU_PDF or not Path(AU_PDF).exists(),
                                reason="set AU_PDF to the DROUIN drawing set")


@pytest.fixture(scope="module")
def pages(tmp_path_factory):
    import build_us_beams
    return build_us_beams.split_pages(Path(AU_PDF), tmp_path_factory.mktemp("pages"))


def page(pages, number: str):
    return next(p for p in pages if p.stem.endswith(" " + number.replace("/", "-")))


@pytest.fixture(scope="module")
def read(pages):
    from src import au_beam_sheet
    cache = {}

    def go(number):
        if number not in cache:
            sh = au_beam_sheet.read(page(pages, number))
            cache[number] = (sh, au_beam_sheet.solve(sh))
        return cache[number]
    return go


def test_one_drawing_per_page_named_by_its_number(pages):
    assert len(pages) == 49
    assert pages[0].stem.endswith("p01 1B1-1")
    assert pages[45].stem.endswith("p46 RB23-1")


def test_title_block_and_material_list(read):
    sh, _ = read("DH2/1")
    f = sh["title"]["fields"]
    assert f["drawing_number"] == "DH2/1"
    assert f["contract"] == "11546" and f["project_name"] == "DROUIN SC"
    assert f["issue_date"] == "18/06/2026" and f["revision"] is None
    assert sh["row"]["SECTION"] == "UB310*40" and sh["profile_name"] == "310UB40.4"
    assert sh["row"]["LENGTH"] == "7560" and sh["row"]["GRADE"] == "300PLUS"


def test_every_hole_on_a_dimensioned_beam_is_proved(read):
    _, r = read("DH2/1")
    assert r["scale"]["ratio"] == "1:10"
    assert len(r["holes"]) == 42 and all(h["validated"] for h in r["holes"])
    web = sorted(h["x"] for h in r["holes"] if h["face"] == "v")
    assert web == [35, 35, 35, 7525, 7525, 7525]
    flange = [h for h in r["holes"] if h["face"] == "u"]
    assert len(flange) == 36 and {h["diameter"] for h in flange} == {10.0}
    # the flange view is below the front: bottom flange, gauge from its -Y edge
    assert sorted({h["y_dstv"] for h in flange}) == [50.0, 115.0]
    assert all(c["ok"] for c in r["checks"])


def test_a_channel_reads_at_its_own_scale(read):
    sh, r = read("1B1/1")
    assert sh["profile"]["family"] == "PFC" and r["scale"]["ratio"] == "1:5"
    assert sorted((h["x"], h["from_edge"]) for h in r["holes"]) == [
        (35, 65), (35, 185), (5524, 65), (5524, 185)]


def test_a_raked_end_from_its_printed_offset(read):
    _, r = read("RB11/7")
    for c in r["end_cuts"]:
        (p,) = c["planes"]
        assert p["a_by"] == "printed offset 14 over 155"
        assert p["a"] == pytest.approx(14 / 155)


def test_end_holes_with_no_printed_station_are_held(read):
    _, r = read("RB2/1")
    assert len(r["holes"]) == 6
    assert not any(h["validated"] for h in r["holes"])
    # each sits 35 mm off the cut at its own height, as drawn - reported, not taken
    assert all(abs(h["drawn_from_cut_end"] - 35) < 0.4 for h in r["holes"])


def test_a_v_end_is_two_planes_at_the_printed_slope(read):
    _, r = read("RB23/1")
    for c in r["end_cuts"]:
        assert len(c["planes"]) == 2
        assert {p["half"] for p in c["planes"]} == {"near", "far"}
        bs = sorted(p["b"] for p in c["planes"])
        assert bs[0] < 0 < bs[1]
        assert all(abs(abs(b) - 1.0) < 0.01 for b in bs)          # 1000/998, 1000/996
        assert all(p["b_by"].startswith("printed 1000/99") for p in c["planes"])


def test_flange_holes_take_the_front_views_printed_stations(read):
    _, r = read("RB23/1")
    flange = [h for h in r["holes"] if h["face"] != "v"]
    assert len(flange) == 8 and all(h["hidden"] for h in flange)
    assert sorted({h["x"] for h in flange}) == [181, 271, 1867, 1927]
    assert all(abs(h["x"] - h["drawn_x"]) < 1.5 for h in flange)


def test_uncalled_holes_are_a_conflict(read):
    _, r = read("RB23/1")
    assert any(x.startswith("HOLE_COUNT") for x in r["refused"])


def test_skewed_in_plan_member(read):
    _, r = read("RB9/1")
    kinds = [v["kind"] for v in r["views"]]
    assert kinds == ["FRONT", "FLANGE"]
    assert all(abs(abs(p["b"]) - 1.0) < 0.01 for c in r["end_cuts"] for p in c["planes"])


def test_whole_set_converts(tmp_path, pages):
    import build_us_beams
    done = build_us_beams.convert([Path(AU_PDF)], tmp_path)
    assert len(done) == 49
    assert json.loads((tmp_path / "failed.json").read_text()) == []
    unified = next(tmp_path.glob("*p46 RB23-1/*_Unified_Intermediate.json"))
    u = json.loads(unified.read_text())
    assert u["header"]["drawing_no"] == "RB23/1" and u["main_member"]["profile"] == "310UB40.4"
    cuts = [f for f in u["features"] if f["kind"] == "SKEW_CUT"]
    assert len(cuts) == 4 and all(abs(f["geometry"]["plan_skew_deg"] - 45) < 0.2 for f in cuts)
    nc = (tmp_path / "nc1" / "RB23-1" / "RB23-1.nc1").read_text().splitlines()
    ak = nc.index("AK")
    web = [list(map(float, l.split()[-3:])) for l in nc[ak + 1:ak + 6]]
    assert web[0][:2] == pytest.approx([0, 0], abs=0.01)
    assert web[1][1] == 0 and web[2][:2] == pytest.approx([10841, 304], abs=0.01)
    # the release is blocked: no revision and no issue status on these sheets
    assert "NOT APPROVED FOR NC" in "\n".join(nc[:3])


def test_ifc_end_cuts_trim_the_member(tmp_path, pages):
    import ifcopenshell
    import ifcopenshell.geom
    import build_us_beams
    build_us_beams.convert([page(pages, "RB23/1")], tmp_path)
    ifc = next(tmp_path.glob("*/*.ifc"))
    m = ifcopenshell.open(str(ifc))
    st = ifcopenshell.geom.settings()
    st.set("use-world-coords", True)
    beam = m.by_type("IfcBeam")[0]
    v = ifcopenshell.geom.create_shape(st, beam).geometry.verts
    xs = [v[i] * 1000 for i in range(0, len(v), 3)]
    ys = [v[i + 1] * 1000 for i in range(0, len(v), 3)]
    assert min(xs) == pytest.approx(0, abs=0.5) and max(xs) == pytest.approx(10841, abs=0.5)
    # a V end: at the flange tips the steel stops about bf/2 short of the tip
    tips = [x for x, y in zip(xs, ys) if abs(abs(y) - 82.5) < 0.5]
    assert min(tips) > 70


def test_app_splits_a_set_and_removes_several(tmp_path):
    import server
    ws = server.Workspace(tmp_path)
    names = ws.add_drawings("DROUIN set.pdf", Path(AU_PDF).read_bytes())
    assert len(names) == 49 and not (ws.inbox / "DROUIN set.pdf").exists()
    for n in names[:3]:
        ws.remove(n)
    assert len(list(ws.inbox.glob("*.pdf"))) == 46


def test_a_clipped_corner_is_a_second_plane(read, tmp_path, pages):
    _, r = read("RB2/2")
    fin = next(c for c in r["end_cuts"] if c["end"] == "FINISH")
    assert [p["half"] for p in fin["planes"]] == [None, "clip"]
    import build_us_beams
    build_us_beams.convert([page(pages, "RB2/2")], tmp_path)
    nc = (tmp_path / "nc1" / "RB2-2" / "RB2-2.nc1").read_text().splitlines()
    i = [n for n, l in enumerate(nc) if l == "AK"][1]
    top = [tuple(map(float, l.split()[-3:-1])) for l in nc[i + 1:i + 7]]
    # the far corner is cut back 45 degrees, about 50 mm each way; the rest is square
    (x1, y1), (x2, y2) = top[1], top[2]
    assert y1 == 0 and x2 == pytest.approx(7534) and abs((x2 - x1) - (y2 - y1)) < 0.5
    assert 45 < y2 < 55 and top[3] == pytest.approx((7534, 149))


def test_a_flange_notch_is_reported_not_cut(read):
    _, r = read("RB18/2")
    assert any(x.startswith("FLANGE_NOTCH") for x in r["refused"])
