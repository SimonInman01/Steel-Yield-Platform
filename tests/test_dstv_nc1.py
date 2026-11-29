"""NC1 output: the format, and the gate that decides what reaches it.

This file is not a drawing or a report. It drives a saw and a drill line, so
the tests here are of two kinds and the second matters more.

The **format** tests check the bytes against five lines lifted from real NC1
files on this machine - unrelated parts, so they teach the layout and supply
no geometry. Column positions are the whole of it: the reference letter sits
at column 14 and steals a column from the field after it, so a writer that
pads naively mirrors every hole across its face.

The **gate** tests check that a part which should not be cut is not cut. Each
one encodes a way a part can be wrong, and the rule in every case is the same:
the part is refused *whole*. A member that should have eleven holes and
arrives with nine is worse than one never cut, because nine holes look right
on the floor.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from src import dstv_nc1
from src.fabrication_schema import (Assembly, Contour, CornerCut, DrawingSheet,
                                    EndCut, FabricationProject, Hole,
                                    MaterialDef, Part, ProfileDef, Provenance,
                                    ReleaseState)


def _project(part) -> FabricationProject:
    return FabricationProject(
        project_number="VS21-0097",
        sheets=[DrawingSheet(
            sheet_id="S",
            provenance=Provenance(source_file="s.pdf", source_path="s.pdf",
                                  sha256="0" * 64, file_size=1, page_count=1),
            assemblies=[Assembly(assembly_mark="A", parts=[part])])])


def _plate(**kw) -> Part:
    """SP6: a 279 x 71.4 x 10 plate with a 15 mm radius at each end of one edge."""
    part = Part(part_mark="SP6", assembly_mark="A", part_type="PLATE",
                manufacturing_length_mm=279.0, width_mm=71.4, thickness_mm=10.0,
                quantity_per_assembly=1,
                profile=ProfileDef(designation="PLT10*71.4", family="PLT",
                                   resolved=True, thickness_mm=10.0,
                                   width_mm=71.4),
                material=MaterialDef(grade="S355J2+N", resolved=True),
                release_state=ReleaseState.APPROVED_FOR_NC)
    part.features.contours.append(Contour(
        contour_id="SP6-OUT", points=[(0.0, 0.0), (279.0, 0.0), (279.0, 71.4)],
        is_outer=True, closed=True, status="OUTLINE_TRACED_FROM_THE_DRAWING"))
    for end in ("START", "FINISH"):
        part.features.corner_cuts.append(CornerCut(
            end=end, corner="BOTTOM", along_mm=15.0, across_mm=15.0,
            kind="RADIUS", radius_mm=15.0, face="PLATE"))
    for k, v in kw.items():
        setattr(part, k, v)
    return part


# -- the format, against real files --------------------------------------

@pytest.mark.parametrize("values,face,ref,want", [
    ([49.0, 40.0, 16.0], "u", "o",
     "  u      49.00o     40.00      16.00"),
    ([149.0, 40.0, 16.0], "u", "o",
     "  u     149.00o     40.00      16.00"),
    ([0.0, 200.0, 0.0, 0.0, 0.0, 0.0, 0.0], "v", "u",
     "  v       0.00u    200.00       0.00       0.00       0.00"
     "       0.00       0.00"),
    ([73.28, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0], None, None,
     "         73.28       0.00       0.00       0.00       0.00"
     "       0.00       0.00"),
    ([276.5, 150.0, -10.0, 0.0, 0.0, 0.0, 0.0], None, None,
     "        276.50     150.00     -10.00       0.00       0.00"
     "       0.00       0.00"),
])
def test_a_feature_line_matches_the_sample_files_byte_for_byte(values, face, ref, want):
    assert dstv_nc1._row(values, face=face, ref=ref) == want


def test_values_end_on_the_fixed_columns_whatever_else_is_on_the_line():
    """Column positions are the format. The reference letter rides in the
    padding at column 14 and moves nothing after it."""
    with_ref = dstv_nc1._row([49.0, 40.0, 16.0], face="u", ref="o")
    without = dstv_nc1._row([49.0, 40.0, 16.0], face="u")
    for line in (with_ref, without):
        assert line.index("49.00") + 5 == 14
        assert line.index("40.00") + 5 == 25
        assert line.index("16.00") + 5 == 36
    assert with_ref[14] == "o" and without[14] == " "


# -- the gate ------------------------------------------------------------

def test_an_approved_part_passes():
    part = _plate()
    assert dstv_nc1.refusals(part, None, _project(part)) == []


def test_a_part_that_is_not_approved_is_refused():
    part = _plate(release_state=ReleaseState.VALIDATED)
    why = dstv_nc1.refusals(part, None, _project(part))
    assert any("APPROVED_FOR_NC" in r for r in why)


def test_a_part_with_a_blocker_is_refused_even_if_marked_approved():
    part = _plate()
    part.nc_block_reasons = ["DRAWING_REVISION_UNKNOWN"]
    assert dstv_nc1.refusals(part, None, _project(part))


def test_a_gross_blank_is_refused():
    """The blank has no corner relief in it, so cutting it makes a wrong part."""
    part = _plate()
    part.features.contours[0].status = "SCHEDULE_DERIVED_RECTANGLE"
    why = dstv_nc1.refusals(part, None, _project(part))
    assert any("gross blank" in r for r in why)


@pytest.mark.parametrize("status", [
    "PENDING_VECTOR_DIMENSION_ASSOCIATION", "CENTRE_MARK_DERIVED",
    "IMPLIED_FROM_CHAIN", "UNRECONCILED", "SOMETHING_NOBODY_HAS_SEEN_YET",
])
def test_a_hole_whose_position_was_not_read_is_refused(status):
    part = _plate()
    part.features.holes.append(Hole(feature_id="H1", diameter_mm=18.0,
                                    x_mm=50.0, y_mm=35.0, face="v",
                                    coordinate_status=status))
    why = dstv_nc1.refusals(part, None, _project(part))
    assert any("H1" in r for r in why), why


def test_a_hole_measured_off_the_drawing_is_not_refused():
    """The case the first version of this gate got backwards.

    VECTOR_DERIVED reads like a warning and means the opposite: the position
    was measured off the drawn geometry. Matching on the word "derived"
    refused every correctly-read hole in the project.
    """
    part = _plate()
    part.features.holes.append(Hole(feature_id="H1", diameter_mm=18.0,
                                    x_mm=50.0, y_mm=35.0, face="v",
                                    coordinate_status="VECTOR_DERIVED"))
    assert dstv_nc1.refusals(part, None, _project(part)) == []


def test_a_hole_with_no_diameter_is_refused():
    part = _plate()
    part.features.holes.append(Hole(feature_id="H1", x_mm=50.0, y_mm=35.0,
                                    face="v", coordinate_status="VECTOR_DERIVED"))
    assert any("diameter" in r for r in
               dstv_nc1.refusals(part, None, _project(part)))


def test_an_end_cut_whose_direction_was_never_read_is_refused():
    """The rake is measured twice over; which flange is long is not read at all.

    Cutting it is a coin toss on which end of the member keeps its length.
    """
    part = _plate()
    part.features.end_cuts.append(EndCut(
        end="FINISH", normal=(0.99, 0.0, -0.16), x_at_centre=270.0,
        angle_deg=9.382, source="DRAWING"))
    why = dstv_nc1.refusals(part, None, _project(part))
    assert any("leans a way nobody read" in r for r in why)


def test_a_part_is_refused_whole_rather_than_cut_short():
    """The rule that matters most: no silent omission.

    A part with one doubtful hole is not written with the other ten.
    """
    part = _plate()
    part.features.holes.append(Hole(feature_id="GOOD", diameter_mm=18.0,
                                    x_mm=50.0, y_mm=35.0, face="v",
                                    coordinate_status="VECTOR_DERIVED"))
    part.features.holes.append(Hole(feature_id="DOUBTFUL", diameter_mm=18.0,
                                    x_mm=90.0, y_mm=35.0, face="v",
                                    coordinate_status="CENTRE_MARK_DERIVED"))
    report = dstv_nc1.write(_project(part), Path("/tmp/never"))
    assert report["written"] == []
    assert report["refused"][0]["part"] == "SP6"


# -- what gets written ---------------------------------------------------

def _written(part) -> str:
    return dstv_nc1.part_to_nc1(part, None, _project(part), "Merk SP6 - MERK.pdf")


def test_the_file_begins_with_st_and_ends_with_en():
    text = _written(_plate()).splitlines()
    assert text[0] == "ST" and text[-1] == "EN"


def test_the_header_carries_the_mark_grade_and_profile_code():
    text = _written(_plate()).splitlines()
    assert text[4] == "  SP6"
    assert text[5] == "  S355J2+N"
    assert text[7] == "  PL10"
    assert text[8] == "  B", "a plate is profile code B"


def test_the_length_appears_twice_on_one_line():
    """The samples do this and a reader may rely on it."""
    line = _written(_plate()).splitlines()[9]
    assert line.count("279.00") == 2 and "," in line


def test_holes_are_written_one_block_per_face():
    part = _plate()
    for n, (face, x) in enumerate([("v", 50.0), ("v", 90.0), ("o", 60.0)], 1):
        part.features.holes.append(Hole(
            feature_id=f"H{n}", diameter_mm=18.0, x_mm=x, y_mm=20.0,
            face=face, coordinate_status="VECTOR_DERIVED"))
    text = _written(part)
    assert text.count("\nBO\n") == 2, "one block per face, not one mixed block"
    assert dstv_nc1._count_block(text, "BO") == 3


def test_the_face_is_named_on_the_first_line_of_a_contour_only():
    rows = _written(_plate()).splitlines()
    ak = rows[rows.index("AK") + 1:]
    assert ak[0].startswith("  v")
    assert ak[1].startswith("   "), "a continuation line repeats no face"


# -- the contour: vertices and radii, not a sampled polygon --------------

def test_a_radiused_corner_is_written_as_a_radius_not_a_polygon():
    """The whole point of reading the radius in the first place.

    The traced outline carries the arc as two dozen points. Written that way
    the machine profiles a twenty-four sided polygon where the drawing asks
    for R15.
    """
    rows = dstv_nc1.contour_rows(_plate())
    assert len(rows) <= 8, f"{len(rows)} vertices - that is a polygon"
    radii = sorted(r for _x, _y, r in rows if r)
    assert radii == [15.0, 15.0]


def test_the_contour_closes_by_repeating_its_first_vertex():
    rows = dstv_nc1.contour_rows(_plate())
    assert rows[0][:2] == rows[-1][:2]


def test_a_square_cornered_plate_writes_four_corners():
    part = _plate()
    part.features.corner_cuts.clear()
    rows = dstv_nc1.contour_rows(part)
    assert [(x, y) for x, y, _r in rows[:-1]] == [
        (0.0, 0.0), (279.0, 0.0), (279.0, 71.4), (0.0, 71.4)]


def test_a_chamfer_is_written_without_a_radius():
    part = _plate()
    part.features.corner_cuts.clear()
    part.features.corner_cuts.append(CornerCut(
        end="START", corner="BOTTOM", along_mm=90.0, across_mm=90.0,
        kind="CHAMFER", face="PLATE"))
    rows = dstv_nc1.contour_rows(part)
    assert all(r == 0.0 for _x, _y, r in rows)
    assert (90.0, 0.0) in [(x, y) for x, y, _ in rows]
    assert (0.0, 90.0) in [(x, y) for x, y, _ in rows]


# -- accounting ----------------------------------------------------------

def test_every_hole_in_the_model_reaches_the_file(tmp_path):
    part = _plate()
    for n in range(1, 7):
        part.features.holes.append(Hole(
            feature_id=f"H{n}", diameter_mm=18.0, x_mm=20.0 * n, y_mm=35.0,
            face="v" if n % 2 else "o", coordinate_status="VECTOR_DERIVED"))
    report = dstv_nc1.write(_project(part), tmp_path)
    assert report["ledger"] == {"holes_in_model": 6, "holes_in_files": 6,
                                "reconciled": True}


def test_the_filename_says_it_is_a_candidate(tmp_path):
    """Several points of the format are unverified. A file that reaches a
    machine by accident has to announce what it is."""
    dstv_nc1.write(_project(_plate()), tmp_path)
    assert [p.name for p in tmp_path.iterdir()] == ["SP6.CANDIDATE.nc1"]


def test_the_report_repeats_what_has_not_been_verified(tmp_path):
    report = dstv_nc1.write(_project(_plate()), tmp_path)
    assert report["status"] == "CANDIDATE_FOR_REVIEW"
    assert len(report["unverified"]) >= 4
    assert any("reference letter" in u for u in report["unverified"])


def test_the_file_is_plain_ascii_with_unix_line_endings(tmp_path):
    """A controller reading this is not forgiving about either."""
    dstv_nc1.write(_project(_plate()), tmp_path)
    raw = (tmp_path / "SP6.CANDIDATE.nc1").read_bytes()
    raw.decode("ascii")
    assert b"\r" not in raw


def test_a_b_profile_states_its_thickness_once_not_as_a_web_and_a_flange():
    """A flat has one thickness through it.

    Web and flange thickness are the two different thicknesses an I, U, RO
    or M section is made of. A B profile has neither, so the plate's
    thickness goes in the flange field and the web field is zero - it was
    written into both, which states a plate as though it were rolled.

    Confirmed with the fabricator before it was changed, because this field
    reaches a machine and a wrong one is scrap rather than a review comment.
    """
    lines = _written(_plate()).splitlines()
    depth, width, flange, web, radius = (lines[10], lines[11], lines[12],
                                         lines[13], lines[14])
    assert depth.strip() == "71.40", "the plate's width is the profile depth"
    assert width.strip() == "10.00", "the plate's thickness"
    assert flange.strip() == "10.00", "the thickness, in the flange field"
    assert web.strip() == "0.00", "a B profile has no web thickness"
    assert radius.strip() == "0.00"
