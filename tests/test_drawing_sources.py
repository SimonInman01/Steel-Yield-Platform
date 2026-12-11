"""Drawings come from several issuers: each sheet is matched to its source and
handed to that source's reader, and a reader that declines passes it on.

The per-source sheets are optional (VOORTMAN_DIR, AU_PDF, ACY9_DIR); the
recognition rules themselves are tested on pages made here.
"""
import os
import sys
from pathlib import Path

import pymupdf
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

from src import drawing_types  # noqa: E402


def _page(tmp_path, *lines):
    doc = pymupdf.open()
    pg = doc.new_page(width=1191, height=842)
    for i, t in enumerate(lines):
        pg.insert_text((50, 60 + 20 * i), t, fontsize=10)
    f = tmp_path / "sheet.pdf"
    doc.save(f)
    return f


def test_every_source_profile_names_a_reader():
    types = drawing_types.load()
    assert {"us_tekla_shop", "eltham_au", "voortman_weldment"} <= {t.name for t in types}
    assert all(t.reader for t in types)


@pytest.mark.parametrize("lines, want", [
    (("BILL OF MATERIAL", "Tekla Structures", "13/16Ø U.N.O"), "us_tekla_shop"),
    (("MATERIAL LIST FOR WORKSHOP", "DRAWING No."), "eltham_au"),
    (("www.voortman.net", "Material description", "Document Id:"), "voortman_weldment"),
])
def test_a_sheet_is_matched_to_its_source_by_what_it_prints(tmp_path, lines, want):
    r = drawing_types.identify_page(pymupdf.open(_page(tmp_path, *lines))[0])
    assert r["matched"] == want and r["because"]


def test_a_phrase_the_profile_must_see_is_decisive(tmp_path):
    # Voortman's name without its bill heading is not a Voortman weldment sheet
    r = drawing_types.identify_page(pymupdf.open(_page(tmp_path, "www.voortman.net"))[0])
    assert r["matched"] != "voortman_weldment"


def test_a_sheet_no_reader_takes_is_refused_with_every_readers_reason(tmp_path):
    import build_us_beams as b
    f = _page(tmp_path, "A sketch with nothing on it")
    with pytest.raises(b.NotThisKindOfSheet) as e:
        b.identify(f)
    msg = str(e.value)
    assert "none of the known drawing sources" in msg
    assert "us_tekla:" in msg and "voortman:" in msg


def test_a_declining_reader_passes_the_sheet_on(tmp_path, monkeypatch):
    import build_us_beams as b
    f = _page(tmp_path, "BILL OF MATERIAL", "Tekla Structures")

    def no(page):
        raise b.NotThisKindOfSheet("not mine")
    monkeypatch.setitem(b.READERS, "us_tekla", no)
    monkeypatch.setitem(b.READERS, "eltham_au", lambda page: "AU_MEMBER")
    kind, dt = b.identify(f)
    assert kind == "AU_MEMBER" and dt["matched"] == "us_tekla_shop"
    assert dt["read_by"] == "eltham_au" and dt["refused_by"] == ["us_tekla: not mine"]


VT = Path(os.environ.get("VOORTMAN_DIR", "/nonexistent"))


@pytest.mark.skipif(not (VT / "012-6315.pdf").exists(), reason="set VOORTMAN_DIR")
def test_an_unplaced_weldment_still_imports_every_piece_at_its_size(tmp_path):
    import ifcopenshell
    import build_us_beams as b
    from src import voortman_sheet as v
    b.convert([VT / "012-6315.pdf"], tmp_path)
    m = ifcopenshell.open(next((tmp_path / "012-6315").glob("*.ifc")))
    solids = [e for e in m.by_type("IfcProduct") if e.Representation and e.Tag]
    assert len(solids) == sum(p["qty"] for p in v.read(VT / "012-6315.pdf")["parts"])   # every piece
    assert all("LAID OUT" in e.Description for e in solids)   # and none claims a place
    # every part still gets a full NC1, none of it released, each saying why
    ncs = list((tmp_path / "nc1").rglob("*.nc1"))
    assert ncs
    for f in ncs:
        head = f.read_text().split("\nST\n")[0]
        assert "NOT APPROVED FOR NC" in head and "where the part goes on the assembly was not read" in head


@pytest.mark.skipif(not (VT / "012-6315.pdf").exists(), reason="set VOORTMAN_DIR")
def test_angles_folded_plates_and_nuts_all_get_a_section():
    from src import voortman_sheet as v
    for name in ("012-6315.pdf", "012-6566.pdf", "012-6741.pdf", "012-5965.pdf"):
        project, _, _ = v.bundle(VT / name)
        for p in project.sheets[0].assemblies[0].parts:
            assert p.profile and p.profile.designation, (name, p.part_mark)


@pytest.mark.skipif(not (VT / "012-5965.pdf").exists(), reason="set VOORTMAN_DIR")
def test_an_angle_drawn_at_45_degrees_in_its_end_section_is_placed():
    from src import voortman_sheet as v
    sh = v.read(VT / "012-5965.pdf")
    r = v.solve(sh)
    assert not r["refused"]
    by = {}
    for pl in r["placed"]:
        by.setdefault(pl["no"], []).append(pl)
    assert [pl["x"] for pl in by[3]] == [(0.0, 3000.0)]
    assert sorted(round(pl["x"][0]) for pl in by[1]) == [150, 1450, 2750]       # closing plates
    assert [tuple(round(x) for x in pl["x"]) for pl in by[2]] == [(2860, 3150)] * 2   # straps
    assert all(pl["proved_by"] for pls in by.values() for pl in pls)
    # the section's printed 141, 130, 50 and 5 all agree with what was drawn
    assert {c["printed"] for c in r["checks"] if c["ok"]} >= {141.0, 130.0, 50.0, 5.0}


@pytest.mark.skipif(not (VT / "012-5965.pdf").exists(), reason="set VOORTMAN_DIR")
def test_the_fallback_mesher_draws_every_piece_including_the_angle(tmp_path):
    """On a PC without the IFC geometry engine the viewer meshes the IFC itself;
    an angle it could not draw was dropped, leaving 5965's plates floating."""
    import ifcopenshell
    import build_us_beams as b
    import ifc_mesh
    b.convert([VT / "012-5965.pdf"], tmp_path)
    m = ifcopenshell.open(next((tmp_path / "012-5965").glob("*.ifc")))
    drawn = [e for e in m.by_type("IfcProduct") if e.Representation and e.Tag]
    assert len(drawn) == 6
    for e in drawn:
        v, f = ifc_mesh.mesh(e)
        assert v and f, e.Name


def test_recording_is_by_agreement_and_flags_a_disagreement(tmp_path):
    work = drawing_types.working_directory(tmp_path / "profiles")
    shipped = (ROOT / "rules" / "drawing_types" / "voortman_weldment.yaml").read_text()
    first = drawing_types.observe("voortman_weldment", {"_sheet": "a.pdf", "steel_pen_pt": 0.96}, work,
                                  tally={"layout": "plan view"})
    again = drawing_types.observe("voortman_weldment", {"_sheet": "b.pdf", "steel_pen_pt": 0.96}, work,
                                  tally={"layout": "build steps"})
    other = drawing_types.observe("voortman_weldment", {"_sheet": "c.pdf", "steel_pen_pt": 0.72}, work,
                                  tally={"layout": "build steps"})
    assert first["changed"] == ["steel_pen_pt taken as 0.96"] and not again["flags"]
    assert other["flags"] == ["steel_pen_pt read as 0.72 against a stored 0.96"]
    t = {x.name: x for x in drawing_types.load(work)}["voortman_weldment"]
    row = t.learned["parameters"]["steel_pen_pt"]
    assert row["value"] == 0.96 and row["agreed"] == 2                 # never overwritten
    assert row["disagreed"] == [{"value": 0.72, "on": "c.pdf"}]
    assert t.learned["seen"]["layout"] == {"plan view": 1, "build steps": 2}   # counted, not flagged
    # converting the same sheet again flags it again but counts it once
    redo = drawing_types.observe("voortman_weldment", {"_sheet": "c.pdf", "steel_pen_pt": 0.72}, work,
                                 tally={"layout": "build steps"})
    assert redo["flags"] and not redo["stored"]
    t = {x.name: x for x in drawing_types.load(work)}["voortman_weldment"]
    assert t.learned["parameters"]["steel_pen_pt"]["agreed"] == 2 and t.learned["seen"]["layout"]["build steps"] == 2
    # the shipped profile is untouched: a workspace learns in its own copy
    assert (ROOT / "rules" / "drawing_types" / "voortman_weldment.yaml").read_text() == shipped


@pytest.mark.skipif(not (VT / "012-6730.pdf").exists(), reason="set VOORTMAN_DIR")
def test_converter_records_only_when_asked(tmp_path):
    import build_us_beams as b
    shipped = {f.name: f.read_text() for f in (ROOT / "rules" / "drawing_types").glob("*.yaml")}
    d = b.convert([VT / "012-6730.pdf"], tmp_path / "out")
    assert "learned" not in d[0]["drawing_type"]
    d = b.convert([VT / "012-6730.pdf", VT / "012-6345.pdf"], tmp_path / "out2", learn=tmp_path / "profiles")
    learned = {x["pdf"].name: x["drawing_type"]["learned"] for x in d}
    assert learned["012-6730.pdf"]["stored"]
    assert any("steel_pen_pt read as" in f for f in learned["012-6345.pdf"]["flags"] + learned["012-6730.pdf"]["flags"])
    assert {f.name: f.read_text() for f in (ROOT / "rules" / "drawing_types").glob("*.yaml")} == shipped
