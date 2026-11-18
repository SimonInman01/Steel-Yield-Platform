"""What GeometryStatus claims the solid represents.

BASE_SOLID_ONLY means a plain length of section: nothing has been cut from it.
Grading counted holes alone, so B50 was still reported that way with a 72 x 105
notch taken out of each end - a register row saying the beam is a straight cut
when the saw has to cope it twice. The machine route had keyed on copes all
along; this is the status catching up with it.
"""

from __future__ import annotations

import pytest

from src.fabrication_schema import (Cope, FabricationProject, GeometryStatus,
                                    Hole, Part, ProfileDef, ReleaseState)
from src.nc_release import grade_part


def _member(holes=(), copes=()):
    part = Part(
        part_mark="B50", assembly_mark="B50", part_type="MAIN_MEMBER",
        manufacturing_length_mm=2911.0,
        profile=ProfileDef(designation="IPE200", raw_text="IPE200", family="IPE",
                           resolved=True, depth_mm=200.0, width_mm=100.0),
    )
    part.features.holes = list(holes)
    part.features.cope_features = list(copes)
    return part


def _cope(source="DRAWING"):
    return Cope(end="START", flange="BOTTOM", length_mm=72.0, depth_mm=105.0,
                source=source)


def _hole(validated=True):
    h = Hole(feature_id="H1", diameter_mm=22.0, x_mm=100.0, y_mm=50.0, face="v")
    h.validation_status = (ReleaseState.VALIDATED if validated
                           else ReleaseState.REVIEW_REQUIRED)
    if not validated:
        h.block_reason = "WEB_HOLE_POSITION_NOT_FULLY_CORROBORATED"
    return h


@pytest.fixture
def project():
    # No sheet: the title-block blockers are a separate concern and would only
    # add noise to what is being pinned here, which is the geometry status.
    return FabricationProject()


def test_a_plain_length_of_section_is_a_base_solid(project):
    part = _member()
    grade_part(part, project)
    assert part.geometry_status is GeometryStatus.BASE_SOLID_ONLY


def test_a_cope_is_feature_geometry(project):
    """Two 72 x 105 notches are not nothing."""
    part = _member(copes=[_cope()])
    grade_part(part, project)
    assert part.geometry_status is GeometryStatus.VALIDATED_FEATURE_GEOMETRY


def test_a_cope_and_a_proven_hole_together_still_validate(project):
    part = _member(holes=[_hole()], copes=[_cope()])
    grade_part(part, project)
    assert part.geometry_status is GeometryStatus.VALIDATED_FEATURE_GEOMETRY


def test_an_unproven_hole_holds_the_part_back_even_with_a_cope(project):
    """A cope read from the contour does not vouch for a hole nobody has
    located; the weaker feature governs."""
    part = _member(holes=[_hole(validated=False)], copes=[_cope()])
    grade_part(part, project)
    assert part.geometry_status is GeometryStatus.CANDIDATE_FEATURES


def test_a_cope_that_did_not_come_from_the_drawing_does_not_validate(project):
    """Only what the sheet says counts. A cope adopted from a reference export
    is an audit result, not drawing evidence."""
    part = _member(copes=[_cope(source="NC1")])
    grade_part(part, project)
    assert part.geometry_status is GeometryStatus.BASE_SOLID_ONLY
