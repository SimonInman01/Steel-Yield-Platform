"""Holes on a member sheet, which nothing read until now.

Every hole in this corpus but a handful is on a rolled member, and the
member path carried none of them: the flat reader refuses a beam, correctly,
and nothing else looked. M1063 came out of the application with its section,
its grade, its length, its end cuts - and no holes - which is where this
started.

Four things had to be got right, and each of them was got wrong first:

**A station is not measured.** Every member elevation here is shortened, so
the page distance along it is short by however much was taken out and no
scale repairs that. The sheet prints the stations as ordinates and those are
the only honest source.

**The figure is not written on its tick.** It is set a fixed distance to the
left of it. Handing each figure its nearest tick instead got M4024 wrong in
a way that read perfectly - its figure 39 stands two points right of the
tick for 0 - and threw away the row carrying every station on the sheet.

**The cross-position is counted from a different edge on a plan than on an
elevation.** M1063's two flange holes sit 25 and 76.6 mm across a 101 mm
flange: measuring from the wrong edge gives both values on the wrong holes,
with nothing out of range to notice.

**"Unless noted otherwise" is part of the note.** Fourteen sheets carry a
hole the general note does not cover, and taking the note for all of them
puts a 22 where an 18 belongs.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import regress  # noqa: E402

from src import member_holes as mh  # noqa: E402


def _pdfs() -> Path:
    found = regress.corpus()
    if found is None:
        pytest.skip("the drawing/NC1 test corpus is not on this machine")
    return found[0]


def _path(name: str) -> Path:
    path = _pdfs() / name
    if not path.is_file():
        pytest.skip(f"{name} is not in this copy of the corpus")
    return path


def _page(name: str):
    import pymupdf

    return pymupdf.open(_path(name))[0]


def _part(name: str):
    from src.read_drawing import read

    return read(_path(name)).project.sheets[0].assemblies[0].parts[0]


def _holes(name: str):
    part = _part(name)
    return {(h.face, round(h.x_mm), round(h.y_mm, 1), h.diameter_mm)
            for h in part.features.holes}


def test_the_sheet_that_came_out_with_no_holes_at_all():
    """M1063: two holes in the top flange, and its export says the same."""
    assert _holes("M1063 - Beam.pdf") == {
        ("o", 2562, 76.6, 22.0),
        ("o", 2647, 25.0, 22.0),
    }


def test_the_holes_are_cut_into_the_solid():
    """Reading them is half. They have to reach the file as voids."""
    import ifcopenshell

    from src.ifc_fmv_writer import FmvWriter
    from src.read_drawing import read

    reading = read(_path("M1063 - Beam.pdf"))
    out = Path(tempfile.mkdtemp()) / "model.ifc"
    writer = FmvWriter(reading.project, author="Part Creator")
    writer.build()
    writer.write(out)
    model = ifcopenshell.open(str(out))
    assert len(model.by_type("IfcOpeningElement")) == 2


def test_a_station_is_taken_from_the_print_not_the_page():
    """M1063 is 5,208 mm drawn across 832 points - 2,349 at its own scale.

    The view has that much taken out of its middle, so the page position of
    a hole along it means nothing. Both of its stations come out on the
    printed figures to the millimetre; measured, neither would be close.
    """
    page = _page("M1063 - Beam.pdf")
    rows = mh.edge_rows(page)
    group = mh.families(rows)[0]
    scale, _kinds = mh.scale_candidates(group, _part("M1063 - Beam.pdf").profile,
                                        None)[0]
    drawn = (group[0][2] - group[0][1]) / scale
    assert drawn < 0.5 * 5208.8, "this sheet is supposed to be a shortened one"
    assert {x for _f, x, _y, _d in _holes("M1063 - Beam.pdf")} == {2562, 2647}


def test_the_figure_is_paired_with_its_own_tick():
    """M4024, where nearest-tick lost every station on the sheet.

    Its ordinate figures are 0, 39, 663 and 2426. The figure 39 is set two
    points to the right of the tick belonging to 0 and eleven to the left of
    its own, so nearest hands it the wrong one.
    """
    found = dict(mh.stations(_page("M4024 - Column shaft.pdf")))
    assert {0.0, 39.0, 663.0, 2426.0} <= set(found.values())
    # And the row reads along the member: the further right the tick, the
    # larger the station on it.
    along = [found[x] for x in sorted(found)]
    assert along == sorted(along)
    # 39 and 663 are the web holes; 51 is the pair in the bottom flange,
    # drawn as centre crosses because that face is away from the viewer.
    # This read {39, 663} for as long as the reader could only see a filled
    # disc, and the sheet was drawing the other two the whole time.
    assert {x for _f, x, _y, _d in _holes("M4024 - Column shaft.pdf")} == {
        39, 51, 663}


def test_a_plan_is_counted_from_the_other_edge():
    """The swap that reads perfectly and is wrong.

    M1063's flange holes are 25 and 76.6 mm across a 101.2 mm flange.
    Counting from the elevation's edge instead gives 76.6 and 25.0 - both
    real values, each on the other hole.
    """
    band = {"face": "o", "top": 100.0, "bottom": 200.0}
    assert mh.across_mm(band, 125.0, 1.0) == pytest.approx(25.0)
    band["face"] = "v"
    assert mh.across_mm(band, 125.0, 1.0) == pytest.approx(75.0)


def test_a_hollow_sections_plan_is_not_read_as_an_elevation():
    """M4021: ten holes, all in its upper view, all in the top face.

    Every face of a square hollow section is the same size and shows the
    same lines, so nothing in the section says which view is which. Read as
    an elevation the whole set comes out mirrored - 160.5 for 39.5 - which
    is a column bolted on the wrong side, and nothing about it looks wrong.
    """
    holes = _holes("M4021 - Column shaft.pdf")
    assert {f for f, _x, _y, _d in holes} == {"o"}
    assert (("o", 4920, 160.5, 18.0) in holes
            and ("o", 4990, 160.5, 18.0) in holes)
    assert not any(round(y, 1) == 39.5 for _f, _x, y, _d in holes)


def test_a_hole_the_general_note_does_not_cover():
    """M4021 prints "ALL HOLES: 22.0 Dia. UNO" and carries two eighteens.

    The mark is what catches it: it plots at the hole's size or a little
    over, never under, and across this corpus a 22 plots 22.00 to 25.11 and
    an 18 plots 18.00 to 18.80. The bands do not come close to meeting.
    """
    sizes = {(x, d) for _f, x, _y, d in _holes("M4021 - Column shaft.pdf")}
    assert (4920, 18.0) in sizes and (4990, 18.0) in sizes
    assert (4238, 22.0) in sizes
    part = _part("M4021 - Column shaft.pdf")
    assert any(m.startswith("HOLE_NOT_THE_NOTED_SIZE")
               for m in part.validation_messages)


def test_the_note_still_beats_a_mark_drawn_over_size():
    """A 22 plotting 23.06 is a 22 drawn large, not a 24."""
    assert mh.diameter_of(8.17, 0.354331, 22.0)[0] == 22.0
    assert mh.diameter_of(6.66, 0.354331, 22.0)[0] == 18.0


def test_two_views_of_a_member_are_never_drawn_edge_to_edge():
    """The fact that settles M4036's scale, which its section cannot.

    It carries a pair of edges reading 0.653 pt/mm as convincingly as the
    right pair reads 0.354. The wrong one splits one elevation into an
    elevation and a plan meeting along the line between them, and views are
    drawn apart.
    """
    assert mh._touching([{"top": 100.0, "bottom": 200.0},
                         {"top": 200.0, "bottom": 300.0}])
    assert not mh._touching([{"top": 100.0, "bottom": 200.0},
                             {"top": 280.0, "bottom": 380.0}])
    # At the wrong scale its elevation was read as a plan, and its four web
    # holes landed 90 mm off across a section they do not fit in. At the
    # right one the sheet comes out whole: all six holes its export carries.
    assert _holes("M4036 - Beam.pdf") == {
        ("o", 1197, 32.5, 22.0), ("o", 1197, 132.5, 22.0),
        ("v", 2136, 96.7, 22.0), ("v", 2136, 166.7, 22.0),
        ("v", 2226, 96.7, 22.0), ("v", 2226, 166.7, 22.0),
    }


def test_a_mark_with_no_printed_station_is_refused_and_counted():
    """Not placed, not guessed, and not silently dropped.

    The view is shortened, so a mark the sheet does not dimension has no
    station that can be recovered at any scale. What the reading owes in
    that case is to say so.
    """
    from src.fabrication_schema import ProfileDef

    page = _page("M1063 - Beam.pdf")
    # A section nothing on the sheet stands at: no view is identified, so no
    # mark has a face or a position across it.
    nowhere = ProfileDef(designation="X", depth_mm=11.0, width_mm=7.0,
                         resolved=True)
    found, notes = mh.read(page, nowhere, "I", 5208.8, 22.0)
    assert not found
    assert any(n.startswith("HOLES_NOT_PLACED") for n in notes)
    assert "2 hole marks are drawn" in notes[0]


def test_the_whole_corpus_is_read_without_inventing_holes():
    """What the sheets draw, against what the exports say.

    Precision is the number that matters here. A hole this reader claims is
    a hole that will be drilled, and the measure of the reading is not how
    many it finds but how few it makes up.
    """
    import collections

    import pymupdf

    from src.read_drawing import read

    pdfs, ncs = regress.corpus()
    by_mark = {p.stem.split(".")[0].upper(): p
               for p in ncs.glob("*") if p.is_file()}
    drawn = claimed = matched = 0
    tally = collections.Counter()
    for pdf in sorted(pdfs.glob("*.pdf")):
        nc = by_mark.get(pdf.stem.split(" -")[0].strip().upper())
        if nc is None:
            continue
        want = regress.read_nc1(nc)
        if want["code"] == "B":
            continue
        drawn += len(mh.marks(pymupdf.open(pdf)[0]))
        try:
            part = read(pdf).project.sheets[0].assemblies[0].parts[0]
        except Exception:                                  # noqa: BLE001
            continue
        left = list(want["holes"])
        for hole in part.features.holes:
            claimed += 1
            for i, n in enumerate(left):
                if (n["face"] == hole.face
                        and abs(n["x"] - hole.x_mm) <= 2.0
                        and abs(n["y"] - hole.y_mm) <= 2.0
                        and abs(n["d"] - (hole.diameter_mm or 0)) < 0.6):
                    left.pop(i)
                    matched += 1
                    tally[hole.face] += 1
                    break
    assert claimed >= 400, f"only {claimed} member holes read"
    assert matched >= 0.97 * claimed, (
        f"{claimed - matched} of {claimed} claimed holes match no exported "
        "hole on the same face, at the same place, of the same size")
    assert matched >= 0.95 * drawn, (
        f"{drawn} marks are drawn on these sheets and only {matched} of them "
        "reached the model correctly")
    assert set(tally) >= {"v", "o"}
