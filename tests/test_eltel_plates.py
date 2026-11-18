"""Plate details on a lattice-tower part sheet.

A plate detail states everything in one place: the closed outline is the
finished shape including any corner chamfer, and the circles inside it are the
holes. Both are exact vector geometry, so a plate needs no dimension chain at
all - which matters, because the chains on this sheet are shared between parts
and several do not close.

The figures below are the fabricator's own, given for plate 1551: three holes,
two at 26 and one at 22, at 40/140, 77/81 and 163/30 measured from the long side
and from the base. They are ground truth, not something the reader produced, and
the point of the test is that the reader reproduces them.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pymupdf = pytest.importorskip("pymupdf")

from src.eltel_sheet import PLATE_SCALE_MM_PER_PT, plate_details  # noqa: E402

def _eltel():
    """The reference sheet, found by drawing number.

    Located by glob rather than by name: the filename carries Polish diacritics
    and a literal for it did not match what is on disk, which skipped the whole
    module in silence - and a test that skips looks exactly like one that passes.
    """
    import glob
    # The repository's own copy first. The sheet used to be read out of
    # Downloads, and once it was vendored into drawings/ the whole module went
    # quietly back to skipping - which, as above, looks exactly like passing.
    roots = [Path(__file__).resolve().parent.parent / "drawings",
             Path.home() / "Downloads"]
    for root in roots:
        hits = sorted(glob.glob(str(root / "*00007662*.pdf")))
        if hits:
            return Path(hits[0])
    return None


ELTEL = _eltel()

pytestmark = pytest.mark.skipif(ELTEL is None,
                                reason="ELTEL reference PDF not available")


@pytest.fixture(scope="module")
def plate_1551():
    from src.pdf_vector import extract

    page = pymupdf.open(ELTEL)[0]
    for d in plate_details(page, extract(page).circles):
        if abs(d["width_mm"] - 209) < 3 and abs(d["height_mm"] - 180) < 3:
            return d
    pytest.fail("the 1551 plate outline was not found")


def test_the_outline_is_the_size_its_designation_states():
    """BL20*180-209 - thickness, width, length. Verified four times over against
    the printed chains when the notation was confirmed."""
    from src.pdf_vector import extract

    page = pymupdf.open(ELTEL)[0]
    sizes = [(d["width_mm"], d["height_mm"])
             for d in plate_details(page, extract(page).circles)]
    assert any(abs(w - 209) < 3 and abs(h - 180) < 3 for w, h in sizes)


def test_the_plate_carries_three_holes(plate_1551):
    assert len(plate_1551["holes"]) == 3


def test_two_holes_at_twenty_six_and_one_at_twenty_two(plate_1551):
    got = sorted(h["diameter_mm"] for h in plate_1551["holes"])
    assert got == [22, 26, 26]


def test_the_holes_sit_where_the_fabricator_says_they_do(plate_1551):
    """Across from the long side, up from the base - the way the sheet
    dimensions them."""
    got = sorted((h["x_mm"], h["y_mm"], h["diameter_mm"])
                 for h in plate_1551["holes"])
    want = [(40.0, 140.0, 26), (77.0, 81.0, 26), (163.0, 30.0, 22)]
    assert len(got) == len(want)
    for (gx, gy, gd), (wx, wy, wd) in zip(got, want):
        assert gx == pytest.approx(wx, abs=1.0)
        assert gy == pytest.approx(wy, abs=1.0)
        assert gd == wd


def test_the_corner_chamfer_is_in_the_outline(plate_1551):
    """The plate is a rectangle with one corner cut away. Taking the bounding
    box for the shape would overstate the material and, on a plate this size,
    the nett weight with it."""
    corners = plate_1551["corners"]
    assert len(corners) >= 5                      # more than a rectangle
    xs = [c[0] for c in corners]
    ys = [c[1] for c in corners]
    # the cut runs from about (86, 180) to (209, 20) in plate coordinates
    assert any(abs(x - 86) < 4 for x in xs)
    assert any(abs(y - 20) < 4 for y in ys)


def test_the_detail_scale_is_the_one_the_title_block_states():
    """Podzialka 1:15 / 1:5 - the strips at 1:15 and the details at 1:5."""
    assert PLATE_SCALE_MM_PER_PT == pytest.approx(5.0 / 2.835)


# -- an angle, checked against the fabricator's own count -----------------
#
# Poz 557, L90*7..7909, 4 off. The fabricator gave the hole schedule: eleven
# holes, five at 22, two at 13 and four at 18. Ground truth, not something the
# reader produced.

import collections  # noqa: E402


@pytest.fixture(scope="module")
def poz_557():
    from src.eltel_sheet import build

    assembly, _report = build(pymupdf.open(ELTEL)[0], "SC34-PNL-VI")
    return next(p for p in assembly.parts if p.part_mark == "L90*7..7909")


def test_the_angle_carries_eleven_holes(poz_557):
    assert len(poz_557.features.holes) == 11


def test_the_hole_sizes_are_the_ones_the_fabricator_lists(poz_557):
    got = collections.Counter(int(h.diameter_mm) for h in poz_557.features.holes)
    assert dict(sorted(got.items())) == {13: 2, 18: 4, 22: 5}


def test_no_hole_sits_hard_against_either_end(poz_557):
    """The first station came out at 0 while the leading chain segment went
    unread and was counted as zero, which shifted the whole part 35 mm. A hole
    with no edge distance is not a hole, it is a station that has drifted."""
    length = poz_557.manufacturing_length_mm
    for h in poz_557.features.holes:
        assert h.x_mm > 5.0
        assert h.x_mm < length - 5.0


def test_the_end_holes_are_symmetric_about_the_part(poz_557):
    """35 from one end and 35 from the other - which is what says the implied
    values for the unread segments were right."""
    xs = sorted(h.x_mm for h in poz_557.features.holes)
    length = poz_557.manufacturing_length_mm
    assert xs[0] == pytest.approx(length - xs[-1], abs=1.0)


def test_every_hole_is_gauged_across_the_leg(poz_557):
    """Holes in one leg only, confirmed by the fabricator, so the gauge sits
    inside the 90 mm leg and never on its edge."""
    for h in poz_557.features.holes:
        assert h.y_mm is not None
        assert 5.0 < h.y_mm < 85.0


# -- a plain elevation is complete, not unread ----------------------------
#
# Stated by the fabricator: an elevation does not need a chain if there is no
# detail to dimension. Treating a missing chain as a failure reported parts that
# are drawn plain because they are plain, and buried the ones that really had
# lost something.

def _assembly():
    from src.eltel_sheet import build
    return build(pymupdf.open(ELTEL)[0], "SC34-PNL-VI")


def test_a_part_drawn_plain_is_not_reported_as_unread():
    assembly, _report = _assembly()
    for part in assembly.parts:
        drawn = [m for m in part.validation_messages
                 if m.startswith("HOLES_DRAWN_BUT_NOT_PLACED")]
        if part.features.holes:
            assert not drawn, f"{part.part_mark} has holes and is also reported unread"


def test_only_ink_that_is_there_and_unplaced_counts_as_a_gap():
    """The message names a count of circles, so it can be checked rather than
    believed."""
    assembly, _report = _assembly()
    for part in assembly.parts:
        for m in part.validation_messages:
            if m.startswith("HOLES_DRAWN_BUT_NOT_PLACED"):
                assert not part.features.holes
                assert any(ch.isdigit() for ch in m)


def test_a_plate_falls_back_to_its_own_drilling_chain():
    """576 and 577 have no outline the reader matched, and their drilling
    chains are on the sheet regardless - 45|57|57|110|58|57|45 over six holes
    for 576. Excluding chains from plates outright left them blank."""
    assembly, _report = _assembly()
    for mark in ("576", "577"):
        part = next((p for p in assembly.parts if p.part_mark == mark), None)
        if part is None:
            continue
        assert part.features.holes, f"{mark} should carry holes"
        assert all(h.x_mm is not None and h.y_mm is not None
                   for h in part.features.holes)


def test_every_placed_hole_has_both_coordinates_and_a_diameter():
    """A hole missing any of the three cannot be cut, and one that cannot be
    cut should not be recorded as placed."""
    assembly, _report = _assembly()
    for part in assembly.parts:
        for h in part.features.holes:
            assert h.x_mm is not None
            assert h.y_mm is not None
            assert h.diameter_mm and h.diameter_mm > 0


# -- the designation line, chosen by density ------------------------------
#
# A plate's designation sits on the line under its mark. Taking the *first*
# line found, a stray dimension a little above it sets the datum and the band
# then cuts the designation in half. On 00007663 a "40" at y=1370 pushed the
# B of BL6*62-130 out of reach, and the plate was read as L6*62..130 - an angle
# with a 6 mm leg 62 mm thick, which is not a thing.
#
# The line with the most characters on it is the designation. The band also has
# to allow for oblique text: these characters do not share a baseline, and the
# B sits 4.4 pt below the figures it comes in front of.

def test_a_stray_dimension_above_the_designation_does_not_capture_it():
    from src.eltel_sheet import part_labels

    class _G:
        def __init__(self, x0, y0, w=6.0, h=5.0):
            self.x0, self.y0 = x0, y0
            self.x1, self.y1 = x0 + w, y0 + h

    strings = [
        ([_G(100.0, 100.0)], "4"),
        ([_G(126.0, 106.0)], "x"),          # the quantity marker
        ([_G(147.0, 100.0)], "P"),
        ([_G(158.0, 106.0)], "0"),
        ([_G(168.0, 106.0)], "z"),
        ([_G(214.0, 100.0)], "1609"),
        ([_G(60.0, 124.0)], "40"),          # the stray, above the designation
        ([_G(108.0, 132.0)], "L6"),
        ([_G(132.0, 132.0)], "62"),
        ([_G(158.0, 132.0)], "130"),
        ([_G(100.0, 136.4)], "B"),          # 4.4 pt below its own figures
    ]
    found = part_labels(strings)
    assert [r["designation"] for r in found] == ["BL6*62-130"]
    assert found[0]["kind"] == "PLATE"
    assert found[0]["poz"] == "1609"


def test_the_designation_still_reads_without_a_stray_above_it():
    from src.eltel_sheet import part_labels

    class _G:
        def __init__(self, x0, y0, w=6.0, h=5.0):
            self.x0, self.y0 = x0, y0
            self.x1, self.y1 = x0 + w, y0 + h

    strings = [
        ([_G(100.0, 100.0)], "2"),
        ([_G(126.0, 106.0)], "x"),
        ([_G(147.0, 100.0)], "P"),
        ([_G(158.0, 106.0)], "0"),
        ([_G(168.0, 106.0)], "z"),
        ([_G(214.0, 100.0)], "1556"),
        ([_G(108.0, 132.0)], "L8"),
        ([_G(132.0, 132.0)], "100"),
        ([_G(158.0, 132.0)], "429"),
        ([_G(100.0, 136.4)], "B"),
    ]
    assert [r["designation"] for r in part_labels(strings)] == ["BL8*100-429"]
