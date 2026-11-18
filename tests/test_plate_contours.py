"""Stage 7 - scale calibration, plate contours and hole reconstruction."""

from __future__ import annotations

import pytest

from src.fabrication_schema import Contour, Hole, ReleaseState, SourceEvidence
from src.geometry_reconstruct import (
    RectCandidate,
    build_plate_contour,
    find_rectangles,
    snap_to_explicit_dimensions,
)
from src.pdf_vector import LineObj

from .conftest import B50_PDF

pytestmark_pdf = pytest.mark.skipif(not B50_PDF.is_file(), reason="B50 reference PDF not available")


def _rect_lines(x0, y0, x1, y1):
    return [
        LineObj("line_1", x0, y0, x0, y1),
        LineObj("line_2", x1, y0, x1, y1),
        LineObj("line_3", x0, y0, x1, y0),
        LineObj("line_4", x0, y1, x1, y1),
    ]


def test_find_rectangles_returns_true_coordinates_not_grid_keys():
    """A sub-point rounding error here propagates into every hole coordinate."""
    rects = find_rectangles(_rect_lines(126.79, 1136.49, 367.53, 1473.53))
    assert len(rects) == 1
    r = rects[0]
    assert r.w == pytest.approx(240.74, abs=1e-6)
    assert r.h == pytest.approx(337.04, abs=1e-6)


def test_find_rectangles_ignores_open_shapes():
    lines = _rect_lines(0, 0, 100, 50)[:3]      # missing one edge
    assert find_rectangles(lines) == []


def test_contour_is_closed_and_simple():
    rect = RectCandidate(0.0, 0.0, 240.74, 337.04, ["line_1"])
    c = build_plate_contour(rect, 1.6049519818313946, "F76-OUT", ["line_1"])
    assert c.closed and c.simple
    assert c.status == "VALIDATED"
    length = max(p[0] for p in c.points)
    width = max(p[1] for p in c.points)
    assert length == pytest.approx(210.0, abs=0.01)
    assert width == pytest.approx(150.0, abs=0.01)
    assert c.area_mm2 == pytest.approx(150.0 * 210.0, rel=1e-4)


def test_snap_reports_uncorroborated_without_moving_geometry():
    """Cross-checking never edits a coordinate (hard rules 1 and 4)."""
    contour = Contour(contour_id="c", points=[(0, 0), (210, 0), (210, 150), (0, 150)],
                      closed=True, simple=True)
    holes = [Hole(feature_id="H1", diameter_mm=22.0, x_mm=95.0, y_mm=37.3)]
    before = (holes[0].x_mm, holes[0].y_mm)
    result = snap_to_explicit_dimensions(holes, contour, [35.0, 80.0, 95.0, 22.0])
    assert (holes[0].x_mm, holes[0].y_mm) == before
    names = {d["check"]: d["corroborated"] for d in result["details"]}
    assert names["first_hole_y"] is False               # 37.3 is not a printed dimension
    assert result["corroborated"] < result["checked"]


def test_member_frame_corroborates_holes_dimensioned_from_the_member():
    """B48 prints 110|80|110 across the IPE300 depth, not from the plate edge."""
    # DSTV frame: X along the 260 length, Y across the 150 width.
    contour = Contour(contour_id="c", points=[(0, 0), (260, 0), (260, 150), (0, 150)],
                      closed=True, simple=True)
    holes = [
        Hole(feature_id="H1", diameter_mm=22.0, x_mm=105.0, y_mm=35.0),
        Hole(feature_id="H2", diameter_mm=22.0, x_mm=185.0, y_mm=35.0),
    ]
    printed = [35.0, 80.0, 110.0, 22.0]

    plate_only = snap_to_explicit_dimensions(holes, contour, printed)
    assert plate_only["corroborated"] < plate_only["checked"]   # 105 / 75 are not printed

    with_member = snap_to_explicit_dimensions(
        holes, contour, printed,
        member={"depth_mm": 300.0, "width_mm": 150.0, "dy": 0.0, "dz": -15.0},
    )
    assert with_member["corroborated"] == with_member["checked"]
    refs = {d["check"]: d["reference"] for d in with_member["details"]}
    assert refs["first_hole_x"].startswith("member_")
    assert refs["last_hole_x"].startswith("member_")
    # The plate-edge value is still reported alongside, so nothing is hidden.
    first_x = next(d for d in with_member["details"] if d["check"] == "first_hole_x")
    assert first_x["plate_edge_mm"] == 105.0
    assert first_x["derived_mm"] == 110.0


# -- drawing-backed -------------------------------------------------------

@pytestmark_pdf
def test_scale_corroborated_by_independent_anchor_kinds(b50):
    sc = b50.diag["scale"]
    assert sc["resolved"] is True
    assert set(sc["anchor_kinds"]) == {"HOLE", "PLATE", "PROFILE"}
    assert sc["pt_per_mm"] == pytest.approx(1.60495, abs=5e-4)
    assert sc["residual_max_mm"] < 0.05


@pytestmark_pdf
def test_scale_outliers_are_rejected_and_logged(b50):
    assert b50.diag["scale"]["rejected_outliers"] >= 1


@pytestmark_pdf
def test_plate_contour_matches_schedule(b50):
    plate = next(p for p in b50.assembly.parts if p.part_mark == "F76")
    contour = plate.features.contours[0]
    length = max(p[0] for p in contour.points)
    width = max(p[1] for p in contour.points)
    assert length == pytest.approx(210.0, abs=0.05)  # schedule length
    assert width == pytest.approx(150.0, abs=0.05)   # PLT10*150
    assert contour.closed and contour.simple


@pytestmark_pdf
def test_four_holes_reconstructed_from_native_vectors(b50):
    plate = next(p for p in b50.assembly.parts if p.part_mark == "F76")
    holes = plate.features.holes
    assert len(holes) == 4
    for h in holes:
        assert h.diameter_mm == pytest.approx(22.0, abs=0.05)
        assert h.coordinate_status == "VECTOR_DERIVED"
        assert h.datum == "PLATE_LOCAL_DSTV_X_ALONG_LENGTH_Y_ACROSS_WIDTH"
    # DSTV part-local frame: X along the 210 length, Y across the 150 width.
    xs = sorted({round(h.x_mm) for h in holes})
    ys = sorted({round(h.y_mm) for h in holes})
    assert xs == [95, 175]                           # along length
    assert ys == [35, 115]                           # 35 + 80 + 35 = 150
    for h in holes:
        assert h.face == "v"


@pytestmark_pdf
def test_every_hole_check_corroborated_by_printed_dimensions(b50):
    g = next(x for x in b50.diag["geometry"] if x["part"] == "F76")
    hc = g["hole_check"]
    assert hc["checked"] == 10
    assert hc["corroborated"] == 10


@pytestmark_pdf
def test_plate_offset_from_member_is_proven(b50):
    """Plate is centred laterally and sits 65 mm above the member centre."""
    g = next(x for x in b50.diag["geometry"] if x["part"] == "F76")
    assert g["member_section_found"] is True
    dy, dz = g["placement_dy_dz"]
    assert dy == pytest.approx(0.0, abs=0.05)
    assert dz == pytest.approx(65.0, abs=0.1)
    assert g["placement_status"] == "VALIDATED"


@pytestmark_pdf
def test_holes_carry_evidence(b50):
    plate = next(p for p in b50.assembly.parts if p.part_mark == "F76")
    for h in plate.features.holes:
        assert h.evidence.source_object_ids
        assert any(i.startswith("circle_") for i in h.evidence.source_object_ids)
        assert h.evidence.extraction_method == "NATIVE_VECTOR"


# -- a bolt run is dimensioned end to end ---------------------------------
#
# B34 prints 70 | 160 | 70 across three rows at 80 centres and never prints the
# 80. Looking only for the pitch itself, both its plates came back 11/13
# corroborated and stuck at CANDIDATE_FEATURES - a fully dimensioned plate
# called unproven because the detailer dimensioned the run, not the gap.

def test_a_printed_run_span_proves_the_pitch_inside_it():
    from src.geometry_reconstruct import _run_spans

    spans = _run_spans([70.0, 150.0, 230.0], 80.0, 0.75)
    assert ("run_of_2_gaps", 160.0) in spans


def test_a_span_across_unequal_gaps_proves_nothing():
    """Three holes at 70, 150, 260 are not a run: 160 + 110 happens to total
    270, and calling that a pitch would invent a spacing nothing has."""
    from src.geometry_reconstruct import _run_spans

    assert _run_spans([70.0, 150.0, 260.0], 80.0, 0.75) == []


def test_two_holes_have_a_pitch_but_no_run_span():
    """With one gap the span *is* the pitch; offering it as corroboration would
    only let the check confirm itself."""
    from src.geometry_reconstruct import _run_spans

    assert _run_spans([70.0, 150.0], 80.0, 0.75) == []


def test_a_longer_run_offers_every_span_it_contains():
    from src.geometry_reconstruct import _run_spans

    spans = dict(_run_spans([0.0, 80.0, 160.0, 240.0], 80.0, 0.75))
    assert spans["run_of_2_gaps"] == 160.0
    assert spans["run_of_3_gaps"] == 240.0


# -- the profile taxonomy -------------------------------------------------
#
# Stated by the fabricator: B, I, U, RO, M, RU. The DSTV code is what a machine
# reads, so it is the backbone of a family rather than whatever designation a
# drawing happens to print. Two families on the MERK set resolved to nothing
# until they were catalogued, and every part on twelve sheets came out as bare
# stock as a result.

def _resolver():
    import inspect

    import src.profile_normalise as m
    cls = [o for _n, o in vars(m).items()
           if inspect.isclass(o) and hasattr(o, "resolve_profile")][0]
    return cls()


def _profile(designation):
    from src.fabrication_schema import SourceEvidence

    return _resolver().resolve_profile(designation, SourceEvidence())


def test_an_angle_is_seventy_by_seventy_not_seventy_by_seven():
    """L70/7 is a rolled steel angle 70 x 70 x 7: the leg is repeated, and the
    second figure is the thickness. Read as 70 x 7 it is a flat bar."""
    p = _profile("L70/7")
    assert p.resolved
    assert (p.depth_mm, p.width_mm, p.thickness_mm) == (70.0, 70.0, 7.0)


def test_the_angle_mass_agrees_with_the_schedule():
    """AN1 is 45.2 kg over 6125 mm - 7.38 kg/m, which is what fixes the reading
    of the notation as a fact rather than a guess."""
    assert _profile("L70/7").mass_per_m == pytest.approx(7.38, abs=0.02)
    assert _profile("L90/9").mass_per_m == pytest.approx(12.2, abs=0.05)


def test_a_koker_is_a_hollow_section():
    """KW80/4 is 80 x 80 x 4 - B13's 54.6 kg over 5795 mm is 9.42 kg/m."""
    p = _profile("KW80/4")
    assert p.resolved
    assert (p.depth_mm, p.width_mm, p.thickness_mm) == (80.0, 80.0, 4.0)
    assert p.mass_per_m == pytest.approx(9.41, abs=0.02)


@pytest.mark.parametrize("designation,code", [
    ("IPE200", "I"), ("HEA240", "I"), ("HEB200", "I"),
    ("L70/7", "L"), ("KW80/4", "M"), ("PLT10*150", "B"),
])
def test_every_resolved_profile_carries_its_dstv_code(designation, code):
    assert _profile(designation).dstv_code == code


@pytest.mark.parametrize("designation,ifc_class", [
    ("IPE200", "IfcIShapeProfileDef"),
    ("L70/7", "IfcLShapeProfileDef"),
    ("KW80/4", "IfcRectangleHollowProfileDef"),
])
def test_each_shape_gets_its_own_ifc_profile(designation, ifc_class):
    """Everything that was not a plate used to be written as an I-section, which
    asks a profile for its web thickness. An angle has a leg; the writer raised
    a TypeError and the whole drawing converted to nothing."""
    assert _profile(designation).ifc_profile_class == ifc_class


def test_a_profile_not_in_the_catalogue_still_refuses_to_resolve():
    """The catalogue is trusted. Widening it must not turn it into a guesser."""
    p = _profile("L1000/99")
    assert not p.resolved
    assert p.block_reason == "PROFILE_NOT_IN_CATALOGUE"


# -- the drawing border ---------------------------------------------------
#
# A border frames the sheet, so its rules run within a few percent of the page.
# Content never does - and at an 80% threshold it did. B31's IPE300 is 3810 mm
# at 1:10, which draws 3057 pt across a 3370 pt page, so the beam's own flanges
# were taken for the border and the frame came out a 121 pt sliver. Its
# elevation and its A-A fell outside it and were never built, and six fully
# dimensioned holes went missing. AN1 lost its elevation the same way, to the
# 6125 overall dimension line.

def _sheet_lines(page_w=3370.0, page_h=2384.0, extra=()):
    from src.pdf_vector import LineObj

    out = []
    n = 0

    def add(x0, y0, x1, y1):
        nonlocal n
        n += 1
        out.append(LineObj(id=f"l{n}", x0=x0, y0=y0, x1=x1, y1=y1,
                           colour=(0.0, 0.0, 0.0)))

    add(0.0, 1.0, page_w, 1.0)                     # page edge
    add(0.0, page_h, page_w, page_h)
    add(0.0, 0.0, 0.0, page_h)
    add(page_w, 0.0, page_w, page_h)
    add(40.0, 41.0, page_w - 40, 41.0)             # the border
    add(40.0, page_h - 40, page_w - 40, page_h - 40)
    add(40.0, 0.0, 40.0, page_h)
    add(page_w - 40, 0.0, page_w - 40, page_h)
    for x0, y0, x1, y1 in extra:
        add(x0, y0, x1, y1)
    return out


class _Idx:
    def __init__(self, lines, page=(0.0, 0.0, 3370.0, 2384.0)):
        self.lines = lines
        self.page_rect = page
        self.texts = []
        self.circles = []


def test_the_border_is_found_on_a_plain_sheet():
    from src.pdf_layout import detect_frame

    frame = detect_frame(_Idx(_sheet_lines()))
    assert [round(v) for v in frame] == [40, 41, 3330, 2344]


def test_a_beam_drawn_nearly_full_width_is_not_the_border():
    """B31's flanges span 3057 pt of a 3370 pt page - 91%, and over the old
    threshold."""
    from src.pdf_layout import detect_frame

    beam = [(150.0, 1112.0, 3207.0, 1112.0), (150.0, 1233.0, 3207.0, 1233.0)]
    frame = detect_frame(_Idx(_sheet_lines(extra=beam)))
    assert [round(v) for v in frame] == [40, 41, 3330, 2344]


def test_a_long_dimension_line_is_not_the_border():
    """AN1's 6125 overall runs 2820 pt and took the bottom of the frame with
    it, cutting off the elevation and every hole in it."""
    from src.pdf_layout import detect_frame

    dim = [(270.0, 1590.0, 3090.0, 1590.0)]
    frame = detect_frame(_Idx(_sheet_lines(extra=dim)))
    assert [round(v) for v in frame] == [40, 41, 3330, 2344]


def test_a_sheet_with_no_border_at_all_says_so():
    from src.pdf_layout import detect_frame
    from src.pdf_vector import LineObj

    only_content = [LineObj(id="a", x0=150.0, y0=1112.0, x1=3207.0, y1=1112.0,
                            colour=(0.0, 0.0, 0.0))]
    assert detect_frame(_Idx(only_content)) is None
