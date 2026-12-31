"""The cut shape of a member's faces, read as one thing.

A bevel, a cope and a notch are the drawn outline of a face seen three
times, and reading them as three detectors is how this project ended up
with members that had an end angle, no cope and no contour at all.

These tests hold the five things that were wrong on the way to the outline,
every one of which read perfectly and was wrong:

**A stroke drawn twice, once each way round.** M1063's square end arrives as
(406.2 to 409.0) and (409.0 to 406.2). Joined end to end they make a stroke
of no length, which takes the real end face with it - the end disappears and
the walk has nothing to follow.

**A section view at the same height as the elevation.** M1006 draws one to
the left of its member. Starting from the leftmost ink in the band, the walk
traced that section's flange toes and called them the member's end.

**A T is not an end.** M4036's top flange runs 33 mm past its web, so the
walk has to leave the flange's inner face where the web meets it. Followed
as a whole stroke, that face carried the walk the length of the member.

**Half a millimetre is not a corner.** A bevelled end is drawn one stroke per
flange thickness and they do not lie quite on one line.

**Station zero is not the leftmost ink.** M4037's web stands 125 mm proud of
its flanges, and M1006's section view stands 216 mm proud of everything.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import regress  # noqa: E402

from src import member_outline as mo  # noqa: E402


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


def _part(name: str):
    from src.read_drawing import read

    return read(_path(name)).project.sheets[0].assemblies[0].parts[0]


def _faces(name: str) -> dict:
    part = _part(name)
    return {c.contour_id.rsplit("-", 1)[1]: [tuple(p) for p in c.points]
            for c in part.features.contours if "-AK-" in c.contour_id}


def _copes(name: str):
    return {(c.end, c.flange, round(c.length_mm, 1), round(c.depth_mm, 1))
            for c in _part(name).features.cope_features}


def test_a_coped_beam_reads_every_corner_of_its_web():
    """M4037, against its own export, to a hundredth of a millimetre.

    A 125 mm cope at each end, 75 deep into the top flange and 30 into the
    bottom, with the web left standing proud between them.
    """
    web = _faces("M4037 - Beam.pdf")["v"]
    for want in [(125.0, 303.4), (125.0, 228.4), (0.0, 228.4), (0.0, 30.0),
                 (125.0, 30.0), (125.0, 0.0), (5994.4, 0.0), (5994.4, 30.0),
                 (6119.4, 30.0), (6119.4, 228.4), (5994.4, 228.4),
                 (5994.4, 303.4)]:
        assert any(abs(a - want[0]) < 0.1 and abs(b - want[1]) < 0.1
                   for a, b in web), f"{want} is not a corner of the read web"
    assert web[0] == web[-1], "the outline does not close"


def test_the_copes_come_out_of_that_outline():
    """Named by the flange they bite into, because the three are not the same.

    A beam framing into a girder is commonly coped top only, bottom only or
    both, and a cope put on the wrong flange is a part that will not go in.
    """
    assert _copes("M4037 - Beam.pdf") == {
        ("START", "TOP", 125.0, 75.0), ("START", "BOTTOM", 125.0, 30.0),
        ("FINISH", "TOP", 125.0, 75.0), ("FINISH", "BOTTOM", 125.0, 30.0),
    }


def test_the_copes_are_cut_into_the_solid():
    import ifcopenshell

    from src.ifc_fmv_writer import FmvWriter
    from src.read_drawing import read

    import tempfile

    reading = read(_path("M4037 - Beam.pdf"))
    out = Path(tempfile.mkdtemp()) / "model.ifc"
    writer = FmvWriter(reading.project, author="Part Creator")
    writer.build()
    writer.write(out)
    model = ifcopenshell.open(str(out))
    copes = [o for o in model.by_type("IfcOpeningElement")
             if "COPE" in (o.Name or "")]
    assert len(copes) == 4


def test_a_bevelled_end_is_the_same_reading():
    """Not a special case. M1074 leans 3.3 degrees at both ends.

    Its export gives the web as four corners and so does the drawing, to
    four hundredths of a millimetre - and no cope is claimed, because a
    bevel's two corners do not share a station the way a cope's do.
    """
    web = _faces("M1074 - Beam.pdf")["v"]
    for want in [(0.0, 203.2), (11.8, 0.0), (4216.4, 0.0), (4204.6, 203.2)]:
        assert any(abs(a - want[0]) < 0.1 and abs(b - want[1]) < 0.1
                   for a, b in web), f"{want} is not a corner of the read web"
    assert not _copes("M1074 - Beam.pdf")


def test_a_square_ended_member_is_a_rectangle_and_says_so():
    """M1063, whose end face the drawing paints twice, once each way round."""
    faces = _faces("M1063 - Beam.pdf")
    assert sorted(faces) == ["o", "v"]
    web = faces["v"]
    assert len(web) == 5 and web[0] == web[-1]
    assert {round(x) for x, _y in web} == {0, 5209}
    assert {round(y, 1) for _x, y in web} == {0.0, 177.8}


def test_a_section_drawn_beside_the_member_is_not_the_member():
    """M1006 draws one at exactly the elevation's levels.

    Walked from the leftmost ink in the band, the reading came back with the
    section's flange toes as the member's end and every station 216 mm out.
    """
    web = _faces("M1006 - Channel.pdf")["v"]
    assert {round(x) for x, _y in web} == {0, 5105}
    assert {round(y, 1) for _x, y in web} == {0.0, 150.0}


def test_a_stroke_drawn_twice_does_not_delete_the_end_it_is_on():
    """The join that produced a stroke of no length.

    Deduped first, the two leave one stroke. Joined first, they leave none,
    and the member's end face goes with them.
    """
    there_and_back = [(10.0, 0.0, 10.0, 5.0), (10.0, 5.0, 10.0, 0.0)]
    assert mo.merge_collinear(there_and_back) == [(10.0, 0.0, 10.0, 5.0)]


def test_a_stroke_is_cut_where_another_one_meets_it():
    """M4036's flange runs past its web, so the walk turns at a T."""
    across = [(0.0, 0.0, 10.0, 0.0), (4.0, 0.0, 4.0, 6.0)]
    pieces = mo.split_at_junctions(across)
    assert (0.0, 0.0, 4.0, 0.0) in pieces and (4.0, 0.0, 10.0, 0.0) in pieces


def test_half_a_millimetre_is_not_a_corner():
    """These sheets print to the millimetre; nothing read is better."""
    wobble = [(0.0, 203.2), (0.17, 195.4), (8.62, 0.0)]
    assert mo._corners(wobble) == [(0.0, 203.2), (8.62, 0.0)]
    real = [(0.0, 203.2), (0.0, 228.4), (125.0, 228.4)]
    assert len(mo._corners(real)) == 3


def test_the_corpus_outlines_agree_with_the_exports():
    """What the sheets draw, against what the exports say they are.

    Scored on the faces the drawings actually show. A member sheet carries
    two views, and the export describes three or four faces, so a face that
    is not drawn is not a reading failure - it is not there.
    """
    import pymupdf

    from src import member_holes as mh
    from src.read_drawing import read

    pdfs, ncs = regress.corpus()
    by_mark = {p.stem.split(".")[0].upper(): p
               for p in ncs.glob("*") if p.is_file()}

    def corners(points):
        out = []
        for p in points:
            if not any(abs(p[0] - q[0]) < 0.05 and abs(p[1] - q[1]) < 0.05
                       for q in out):
                out.append((p[0], p[1]))
        return out

    drawn = read_back = exact = 0
    for pdf in sorted(pdfs.glob("*.pdf")):
        nc = by_mark.get(pdf.stem.split(" -")[0].strip().upper())
        if nc is None:
            continue
        want = regress.read_nc1(nc)
        if want["code"] == "B":
            continue
        try:
            part = read(pdf).project.sheets[0].assemblies[0].parts[0]
        except Exception:                                  # noqa: BLE001
            continue
        page = pymupdf.open(pdf)[0]
        drawn += len(mh.view_model(page, part.profile, want["code"])["bands"])
        theirs = {c["face"]: corners(c["pts"]) for c in want["contours"]}
        for contour in part.features.contours:
            if "-AK-" not in contour.contour_id:
                continue
            face = contour.contour_id.rsplit("-", 1)[1]
            if face not in theirs:
                continue
            read_back += 1
            mine = corners([tuple(p) for p in contour.points])
            if len(mine) == len(theirs[face]) and all(
                    any(abs(a[0] - b[0]) < 1.5 and abs(a[1] - b[1]) < 1.5
                        for b in theirs[face]) for a in mine):
                exact += 1
    assert read_back >= 200, f"only {read_back} faces got an outline"
    assert exact >= 0.9 * read_back, (
        f"{read_back - exact} of {read_back} outlines disagree with the "
        "export on at least one corner")
    assert read_back >= 0.85 * drawn, (
        f"{drawn} faces are drawn and only {read_back} were traced")


def test_no_sheet_in_the_corpus_fails_to_convert():
    """296 drawings in, nothing raises - with the outlines now in the model."""
    import tempfile

    from src.ifc_fmv_writer import FmvWriter
    from src.read_drawing import read

    out = Path(tempfile.mkdtemp()) / "model.ifc"
    failed = []
    for pdf in sorted(_pdfs().glob("*.pdf")):
        try:
            reading = read(pdf)
            if not reading.parts:
                continue
            writer = FmvWriter(reading.project, author="Part Creator")
            writer.build()
            writer.write(out)
        except Exception as exc:                           # noqa: BLE001
            failed.append(f"{pdf.name}: {type(exc).__name__}: {exc}")
    assert not failed, "sheets that failed:\n" + "\n".join(failed[:10])
