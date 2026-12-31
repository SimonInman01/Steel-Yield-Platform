"""Voortman 012- weldment sheets: parts list, title block, welds, holes, scale.

The unit tests draw their own small pages and run anywhere. The sheet-backed
test pins the reading of all twelve sheets in the PDF Mech set - every count,
weight and scale basis together, so a change that fixes one sheet and moves
another shows up as the odd one out. It looks for the PDFs in ``$MECH_DIR``
(default ``drawings/Mech`` beside the package) and skips without them.
"""

from __future__ import annotations

import math
import os
from pathlib import Path

import pytest

pymupdf = pytest.importorskip("pymupdf")

from src.mech_sheet import (_grade, build, describe, find_rings,  # noqa: E402
                            measured_scale, read_parts_list, read_title_block,
                            read_welds, settle_scale)

MECH = Path(os.environ.get("MECH_DIR", Path(__file__).resolve().parent.parent
                           / "drawings" / "Mech"))
PT_PER_MM = 72.0 / 25.4


# -- descriptions -------------------------------------------------------------

@pytest.mark.parametrize("text, kind, designation, dims", [
    ("Cutting plate  168x227x15", "PLATE", None, (227, 168, 15)),
    ("Cutting plate  773x455,5x10", "PLATE", None, (773, 455.5, 10)),
    ("Flat bar 100x12 L=140", "FLAT", None, (140, 100, 12)),
    ("Square bar 30x30 L=30", "SQUARE_BAR", None, (30, 30, 30)),
    ("HEM-profile 160 L=2960", "SECTION", "HEM160", (2960, None, None)),
    ("Square tube 80x80x8 L=906", "SECTION", "SHS80X80X8", (906, None, None)),
    ("Rectangular tube 180x100x4 L=640", "SECTION", "RHS180X100X4", (640, None, None)),
    ("Angle profile 100x65x7 L=1230", "SECTION", "L100*65*7", (1230, None, None)),
    ("Profile L 150 x 150 x 12 L=360", "SECTION", "L150*150*12", (360, None, None)),
])
def test_descriptions(text, kind, designation, dims):
    st = describe(text)
    assert st.kind == kind and st.designation == designation
    assert (st.length_mm, st.width_mm, st.thickness_mm) == dims


def test_folded_plate_keeps_its_legs_and_says_the_width_is_approximate():
    st = describe("Folded plate  150x1100x100x8")
    assert (st.kind, st.length_mm, st.legs_mm, st.thickness_mm) == (
        "FOLDED_PLATE", 1100, [150, 100], 8)
    assert "bend allowance" in st.note


def test_bought_in_items_are_not_steel():
    assert describe("Connection nut M6x18 ZPL").kind == "HARDWARE"


@pytest.mark.parametrize("raw, grade", [
    ("1.0038 , S235JR", "S235JR"), ("S235JRG2", "S235JR"),
    ("S235JRG2C", "S235JRC"), ("S355J2", "S355J2"), (None, None)])
def test_grades(raw, grade):
    assert _grade(raw)[0] == grade


# -- scale ----------------------------------------------------------------------

def test_a_quorum_of_dimensions_overrules_the_printed_scale():
    # 012-6741: printed 2:1, fourteen dimensions measure 1:2.
    used, how = settle_scale(2 * PT_PER_MM, (PT_PER_MM / 2, 14))
    assert used == pytest.approx(PT_PER_MM / 2)
    assert how["basis"] == "MEASURED" and how["contradicted"]


def test_too_few_dimensions_leave_the_printed_scale_marked_uncorroborated():
    used, how = settle_scale(PT_PER_MM / 10, (PT_PER_MM / 5, 2))
    assert used == pytest.approx(PT_PER_MM / 10)
    assert how["basis"] == "PRINTED_UNCORROBORATED" and how["disputed"]


def test_agreement_is_recorded_as_such():
    _used, how = settle_scale(PT_PER_MM / 2, (PT_PER_MM / 2 * 1.004, 8))
    assert how["basis"] == "PRINTED_AND_MEASURED_AGREE"


# -- a page drawn the way the CAD draws it --------------------------------------

def _page():
    doc = pymupdf.open()
    page = doc.new_page(width=1191, height=842)

    def text(x, y, s, size=8.0):
        page.insert_text((x, y), s, fontsize=size)

    # Parts list, growing up from its heading.
    for y, row in ((600, ("2", "3", "012-0002", "00", "Cutting plate  100x50x10", "1.0038 , S235JR")),
                   (615, ("1", "1", "012-0001", "00", "HEM-profile 160 L=2960", "S235JRG2"))):
        for x, s in zip((706, 719, 735, 787, 810, 1022), row):
            text(x, y, s)
    text(990, 586, "K")                                   # stray revision letter, far right
    for x, s in ((700, "No"), (715, "Qty"), (738, "Material"), (778, "Version"),
                 (810, "Material"), (841, "description"), (1022, "Raw"), (1041, "material")):
        text(x, 630, s)
    # Title block: one value below its label, one beside it; barcode copy to the right.
    text(876, 715, "Material:")
    text(880, 730, "012-0000", 12)
    text(969, 729, "012-0000", 10)
    text(876, 790, "Weight:")
    text(933, 790, "36,2 kg")
    text(1046, 790, "Scale:")
    text(1107, 790, "1:2")
    # Weld callouts: intermittent, plain, and full-joint at eight places.
    text(100, 100, "a6")
    text(128, 100, "2x40(60)")
    text(100, 140, "a4")
    text(128, 140, "10")
    text(100, 180, "a6")
    text(200, 180, "(8x)")
    # A dimension: 84 mm at 1:2 is 119.06 pt, drawn as a thin upright line
    # with the figure turned beside it.
    x, y0 = 400, 300
    page.draw_line((x, y0), (x, y0 + 84 * PT_PER_MM / 2), width=0.36)
    page.insert_text((x - 2, y0 + 84 * PT_PER_MM / 4 + 5), "84", fontsize=8, rotate=90)
    # A Ø22 hole at 1:2 as sixteen separate strokes, and an ellipse beside it.
    r = 11 * PT_PER_MM / 2
    for cx, sx in ((600, 1.0), (700, 0.5)):
        pts = [(cx + r * sx * math.cos(2 * math.pi * k / 16),
                300 + r * math.sin(2 * math.pi * k / 16)) for k in range(17)]
        for a, b in zip(pts, pts[1:]):
            page.draw_line(a, b, width=0.96)
    return doc, page


def test_parts_list_rows_read_upward_past_a_stray_letter():
    _doc, page = _page()
    rows = sorted(read_parts_list(page), key=lambda r: r.item)
    assert [(r.item, r.qty, r.material_no, r.description) for r in rows] == [
        ("1", 1, "012-0001", "HEM-profile 160 L=2960"),
        ("2", 3, "012-0002", "Cutting plate 100x50x10"),
    ]
    assert rows[1].raw_material.startswith("1.0038")


def test_title_block_values_beside_and_below_their_labels():
    _doc, page = _page()
    tb = read_title_block(page)
    assert tb["Material"]["value"] == "012-0000"      # not the barcode's copy
    assert tb["Weight"]["value"] == "36,2 kg"
    assert tb["Scale"]["value"] == "1:2"


def test_weld_callouts():
    _doc, page = _page()
    got = sorted(read_welds(page), key=lambda c: c.ink[1])
    assert [(c.throat_mm, c.count, c.length_mm, c.pitch_mm, c.places) for c in got] == [
        (6, 2, 40, 60, 1), (4, 1, 10, None, 1), (6, None, None, None, 8)]
    assert [c.total_mm for c in got] == [80, 10, None]


def test_a_hole_is_a_round_ring_of_strokes_and_an_ellipse_is_not():
    _doc, page = _page()
    rings = find_rings(page)
    assert len(rings) == 1
    assert rings[0].diameter_mm(PT_PER_MM / 2) == pytest.approx(22, abs=0.5)


def test_scale_is_measured_from_a_dimension():
    _doc, page = _page()
    scale, n = measured_scale(page)
    assert n == 1 and scale == pytest.approx(PT_PER_MM / 2, rel=0.01)


# -- the whole PDF Mech set ------------------------------------------------------

#: The reading of every sheet, recorded 10 Dec 2026 and checked by hand on
#: 012-5871 (15 weld lines, 680 mm). Weight gaps are findings, not misreads:
#: 012-6316/6325 state their coupling plate as its cutting blank, and folded
#: plates are counted without bend allowance.
EXPECTED = {
    "012-5871": dict(parts=5, bought_in=0, title_kg=10.1, computed_kg=12.01, welds=15, weld_mm=680.0, rings=1, basis="PRINTED_AND_MEASURED_AGREE", version="00"),
    "012-5965": dict(parts=3, bought_in=0, title_kg=49.6, computed_kg=49.88, welds=2, weld_mm=0, rings=2, basis="PRINTED_AND_MEASURED_AGREE", version="00"),
    "012-6315": dict(parts=14, bought_in=0, title_kg=134.3, computed_kg=126.7, welds=16, weld_mm=100.0, rings=8, basis="PRINTED_UNCORROBORATED", version="00"),
    "012-6316": dict(parts=13, bought_in=0, title_kg=36.2, computed_kg=68.13, welds=30, weld_mm=2400.0, rings=100, basis="PRINTED_UNCORROBORATED", version="00"),
    "012-6325": dict(parts=13, bought_in=0, title_kg=36.2, computed_kg=68.13, welds=29, weld_mm=2300.0, rings=100, basis="PRINTED_UNCORROBORATED", version="00"),
    "012-6345": dict(parts=3, bought_in=0, title_kg=517.3, computed_kg=522.12, welds=2, weld_mm=0, rings=0, basis="PRINTED_AND_MEASURED_AGREE", version="00"),
    "012-6355": dict(parts=3, bought_in=0, title_kg=684.0, computed_kg=690.38, welds=2, weld_mm=0, rings=0, basis="PRINTED_AND_MEASURED_AGREE", version="00"),
    "012-6566": dict(parts=7, bought_in=0, title_kg=478.9, computed_kg=552.94, welds=7, weld_mm=0, rings=2, basis="PRINTED_UNCORROBORATED", version="01"),
    "012-6638": dict(parts=9, bought_in=0, title_kg=473.0, computed_kg=530.67, welds=24, weld_mm=4020.0, rings=33, basis="PRINTED_AND_MEASURED_AGREE", version="00"),
    "012-6730": dict(parts=8, bought_in=0, title_kg=24.1, computed_kg=24.75, welds=5, weld_mm=0, rings=2, basis="PRINTED_AND_MEASURED_AGREE", version="00"),
    "012-6741": dict(parts=11, bought_in=1, title_kg=28.7, computed_kg=54.04, welds=24, weld_mm=1180.0, rings=33, basis="MEASURED", version="00"),
    "012-6873": dict(parts=11, bought_in=1, title_kg=30.9, computed_kg=58.08, welds=24, weld_mm=1180.0, rings=33, basis="MEASURED", version="00"),
}


def test_the_whole_set_reads_as_recorded():
    if not all((MECH / f"{n}.pdf").is_file() for n in EXPECTED):
        pytest.skip(f"PDF Mech sheets not in {MECH}")
    got = {}
    for n in EXPECTED:
        project, rep = build(MECH / f"{n}.pdf")
        w = rep["weight"]
        got[n] = dict(parts=rep["parts"], bought_in=len(rep["bought_in"]),
                      title_kg=w["title_kg"], computed_kg=w["computed_kg"],
                      welds=rep["welds"], weld_mm=rep["weld_length_mm"],
                      rings=len(rep["hole_rings"]),
                      basis=rep["printed_scale_by_page"][1]["basis"],
                      version=rep["title_block"].get("Version"))
        sheet = project.sheets[0]
        assert sheet.provenance.drawing_number == n
        # Every part is blocked on the drawing that details it.
        for _a, p in project.all_parts():
            assert any(r.startswith("PART_DETAILED_ON_OWN_DRAWING")
                       for r in p.nc_block_reasons), p.part_mark
    assert got == EXPECTED


def test_every_section_on_the_set_resolves():
    if not all((MECH / f"{n}.pdf").is_file() for n in EXPECTED):
        pytest.skip(f"PDF Mech sheets not in {MECH}")
    for n in EXPECTED:
        project, _ = build(MECH / f"{n}.pdf")
        for _a, p in project.all_parts():
            if p.part_type in ("MAIN_MEMBER", "SECONDARY_MEMBER"):
                assert p.profile.resolved and p.profile.mass_per_m, (n, p.part_mark)
