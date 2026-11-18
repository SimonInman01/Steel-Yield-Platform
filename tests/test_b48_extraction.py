"""B48 - second reference drawing. Guards the generalisation fixes.

B48 differs from B50 in three ways that each broke an assumption:
  * its B-B section label sits inside the title block band
  * its views do not share one scale (the sheet prints 1:15 and 1:20)
  * its plate holes are dimensioned from the member, not the plate edge
"""

from __future__ import annotations

import pytest

from .conftest import B48_PDF

pytestmark = pytest.mark.skipif(not B48_PDF.is_file(), reason="B48 reference PDF not available")


def test_schedule_found_despite_section_label_inside_title_block(b48):
    """The 'B - B' label sits at the same height as the schedule."""
    assert b48.diag["schedule"]["found"] is True
    asm = b48.assembly
    assert asm.assembly_mark == "B48"
    assert asm.quantity == 1
    assert asm.overall_length_mm == 5318.0
    assert asm.total_mass_kg == 229.9


def test_four_views_including_two_sections(b48):
    labels = {v["label"] for v in b48.diag["views"]}
    assert {"Vooraanzicht", "Bovenaanzicht", "A - A", "B - B"} <= labels


def test_views_do_not_absorb_the_sheet_border(b48):
    """A view bbox spanning the whole page means border lines leaked in."""
    frame = b48.diag["frame"]
    for v in b48.diag["views"]:
        if not v["bbox"]:
            continue
        x0, y0, x1, y1 = v["bbox"]
        assert x0 >= frame[0] and x1 <= frame[2]
        assert y0 >= frame[1] and y1 <= frame[3]


def test_sheet_carries_two_scales_and_this_is_detected(b48):
    """Printed as 'Schaal: 1:15  1:20'. The ratio must come out 4:3."""
    assert b48.diag["scale_is_uniform_across_views"] is False
    assert any("MULTIPLE_SCALES_ON_SHEET" in w for w in b48.project.warnings)
    resolved = {
        v["label"]: v["pt_per_mm"]
        for v in b48.diag["scale_per_view"].values() if v["resolved"]
    }
    assert resolved["A - A"] / resolved["B - B"] == pytest.approx(20.0 / 15.0, rel=0.01)


def test_parts_resolved(b48):
    main = b48.assembly.main_part
    assert main.profile.designation == "IPE300"
    assert main.profile.depth_mm == 300.0
    assert main.manufacturing_length_mm == 5298.0
    plate = next(p for p in b48.assembly.parts if p.part_mark == "F74")
    assert plate.thickness_mm == 10.0
    assert plate.width_mm == 150.0
    assert plate.manufacturing_length_mm == 260.0
    assert plate.quantity_per_assembly == 2


def test_length_reconciles(b48):
    """5298 + 10 + 10 = 5318."""
    assert not any("length_reconciliation" in c.semantic_key for c in b48.project.conflicts)


def test_plate_contour_and_holes(b48):
    plate = next(p for p in b48.assembly.parts if p.part_mark == "F74")
    contour = plate.features.contours[0]
    assert max(p[0] for p in contour.points) == pytest.approx(260.0, abs=0.05)
    assert max(p[1] for p in contour.points) == pytest.approx(150.0, abs=0.05)
    assert len(plate.features.holes) == 4
    # DSTV frame: X along the 260 length, Y across the 150 width.
    assert sorted({round(h.x_mm) for h in plate.features.holes}) == [105, 185]
    assert sorted({round(h.y_mm) for h in plate.features.holes}) == [35, 115]


def test_holes_corroborated_via_member_frame(b48):
    g = next(x for x in b48.diag["geometry"] if x["part"] == "F74")
    hc = g["hole_check"]
    assert hc["corroborated"] == hc["checked"]
    refs = {d["check"]: d["reference"] for d in hc["details"]}
    assert refs["first_hole_x"].startswith("member_")
    assert refs["last_hole_x"].startswith("member_")


def test_plate_offset_negative_fifteen(b48):
    g = next(x for x in b48.diag["geometry"] if x["part"] == "F74")
    dy, dz = g["placement_dy_dz"]
    assert dy == pytest.approx(0.0, abs=0.05)
    assert dz == pytest.approx(-15.0, abs=0.1)


def test_release_still_blocked_on_document_control(b48):
    from src.fabrication_schema import ReleaseState
    plate = next(p for p in b48.assembly.parts if p.part_mark == "F74")
    assert plate.geometry_status.value == "VALIDATED_FEATURE_GEOMETRY"
    assert plate.release_state is ReleaseState.BLOCKED_RFI
