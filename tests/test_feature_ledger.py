"""Features must survive the write, and be proven to have survived it.

The defect these cover is the expensive one. B22's sixteen holes were extracted
correctly, verified against the NC export, and written to an IFC that contained
none of them - because the writer only cut holes it was fully confident in. The
intermediate JSON looked perfect, so it was reported as fixed. Twice.

So: a hole whose position is known gets cut whatever the cross-checks concluded,
and the delivered file is counted back against the model before anything is
called done.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from src.fabrication_schema import Hole, ReleaseState
from src.ifc_fmv_writer import _locatable
from src.validation import reconcile_features

from .conftest import B48_PDF, B50_PDF


def _hole(**kw):
    base = dict(feature_id="H1", diameter_mm=18.0, x_mm=30.0, y_mm=41.5,
                coordinate_status="VECTOR_DERIVED")
    base.update(kw)
    return Hole(**base)


def test_a_located_hole_is_cut_even_when_cross_checks_failed():
    """The gate that lost B22's holes.

    Corroboration against printed dimensions is a quality signal, not a test of
    whether the hole exists. All twelve of B22's member holes were
    REVIEW_REQUIRED and all twelve agreed with the NC export to half a
    millimetre; refusing to cut them shipped a solid beam.
    """
    assert _locatable(_hole(validation_status=ReleaseState.REVIEW_REQUIRED))


def test_a_hole_with_no_position_is_not_cut():
    """The one case where dropping it is right - there is nowhere to put it."""
    assert not _locatable(_hole(x_mm=None))
    assert not _locatable(_hole(y_mm=None))
    assert not _locatable(_hole(diameter_mm=None))
    assert not _locatable(
        _hole(coordinate_status="PENDING_VECTOR_DIMENSION_ASSOCIATION"))


pdf_needed = pytest.mark.skipif(
    not B50_PDF.is_file(), reason="reference PDF not available")


@pdf_needed
def test_every_recorded_feature_reaches_the_file(b50_ifc: Path, b50):
    ledger = reconcile_features(b50.project, b50_ifc)
    assert ledger["all_accounted"], ledger["errors"]
    for row in ledger["rows"]:
        assert row["found_in_file"] >= row["expected_in_file"], row


@pdf_needed
def test_the_ledger_actually_notices_a_missing_feature(b50_ifc: Path, b50):
    """A ledger that cannot fail is worthless.

    Add a hole to the model that was never written, and the reconciliation must
    report it rather than quietly passing.
    """
    project = b50.project
    part = next(p for _a, p in project.all_parts() if p.features.holes)
    part.features.holes.append(_hole(feature_id="PHANTOM"))
    try:
        ledger = reconcile_features(project, b50_ifc)
        assert not ledger["all_accounted"]
        assert any("FEATURE_LOST_IN_WRITE" in e for e in ledger["errors"])
    finally:
        part.features.holes.pop()


@pytest.mark.skipif(not B48_PDF.is_file(), reason="B48 reference PDF not available")
def test_flange_void_cuts_only_its_own_flange(tmp_path):
    """A face-'o' void was extruded the full section depth.

    That drills the opposite flange as well, so C1's four top-flange holes came
    out as eight. The cut has to stop inside the flange it belongs to.
    """
    import ifcopenshell
    import ifcopenshell.geom
    import numpy as np

    from src.cli import convert

    result = convert(B48_PDF, tmp_path, schema="IFC2X3", author="pytest")
    model = ifcopenshell.open(str(result["outputs"]["IFC draft"]))
    beams = model.by_type("IfcBeam")
    if not beams:
        pytest.skip("no rolled member in this assembly")
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)

    shape = ifcopenshell.geom.create_shape(settings, beams[0])
    verts = np.array(shape.geometry.verts).reshape(-1, 3) * 1000.0
    depth = verts[:, 2].max() - verts[:, 2].min()

    for opening in model.by_type("IfcOpeningElement"):
        if "flange" not in (opening.Description or ""):
            continue
        osh = ifcopenshell.geom.create_shape(settings, opening)
        ov = np.array(osh.geometry.verts).reshape(-1, 3) * 1000.0
        assert (ov[:, 2].max() - ov[:, 2].min()) < depth * 0.5, (
            f"{opening.Name} spans the section instead of one flange")


def _bound_project(part):
    from src.fabrication_schema import (
        Assembly, DrawingSheet, FabricationProject, Provenance,
    )

    return FabricationProject(sheets=[DrawingSheet(
        sheet_id="s",
        provenance=Provenance(source_file="s.pdf", source_path="s.pdf",
                              sha256="0" * 64, file_size=1, page_count=1),
        assemblies=[Assembly(assembly_mark="B", quantity=1, parts=[part])])])


def _w16_beam(**kw):
    from src.fabrication_schema import ManufacturingFeatures, Part, ProfileDef

    profile = ProfileDef(
        designation="IPE300", raw_text="IPE300", family="IPE",
        ifc_profile_class="IfcIShapeProfileDef", depth_mm=300.0, width_mm=150.0,
        web_thickness_mm=7.1, flange_thickness_mm=10.7, fillet_radius_mm=15.0,
        resolved=True,
    )
    return Part(part_mark="B1", assembly_mark="B", part_type="MAIN_MEMBER",
                ifc_class="IfcBeam", profile=profile,
                manufacturing_length_mm=5000.0,
                features=ManufacturingFeatures(**kw))


def _bound_hole(x, y, face="v", dia=22.0, fid="H1"):
    from src.fabrication_schema import Hole

    return Hole(feature_id=fid, diameter_mm=dia, x_mm=x, y_mm=y, face=face)


def test_a_feature_must_lie_in_the_steel_it_is_cut_into():
    """Holes off the part, off the web, or inside a cope are all reported.

    The fabricator's rule: features are bound in the shape, never floating in
    fresh air. Each of these passed every earlier check - they have positions,
    diameters and faces - and only the geometry says they are wrong.
    """
    from src.fabrication_schema import Cope
    from src.validation import check_features_bound

    good = _w16_beam(holes=[_bound_hole(2500.0, 150.0)])
    assert check_features_bound(_bound_project(good)) == []

    off_end = _w16_beam(holes=[_bound_hole(5300.0, 150.0)])
    assert [f["check"] for f in check_features_bound(_bound_project(off_end))] == [
        "HOLE_OFF_THE_END_OF_THE_PART"]

    on_the_edge = _w16_beam(holes=[_bound_hole(6.0, 150.0)])
    assert [f["check"] for f in check_features_bound(_bound_project(on_the_edge))] == [
        "HOLE_TOO_CLOSE_TO_AN_END"]

    # 300 deep, 10.7 flange, 15 root: the clear web runs 25.7 to 274.3.
    in_the_flange = _w16_beam(holes=[_bound_hole(2500.0, 12.0)])
    assert [f["check"] for f in check_features_bound(_bound_project(in_the_flange))] == [
        "WEB_HOLE_OUTSIDE_THE_CLEAR_WEB"]

    # A hole in steel that a cope has already taken away.
    coped = _w16_beam(
        holes=[_bound_hole(60.0, 40.0, face="u")],
        cope_features=[Cope(end="START", flange="BOTTOM", length_mm=150.0,
                            depth_mm=40.0)])
    assert "HOLE_IN_STEEL_A_COPE_HAS_REMOVED" in [
        f["check"] for f in check_features_bound(_bound_project(coped))]


def test_a_raked_cut_crosses_the_axis_inboard_and_that_is_not_a_fault():
    """C1's HEA240 cut crosses 19.00 mm in, which is (230/2)*tan(9.382) exactly.

    A check that did not allow the rake reported a correctly modelled cut; one
    that allows anything would miss a cut floating mid-member.
    """
    import math

    from src.fabrication_schema import EndCut
    from src.validation import check_features_bound

    def beam_with(x, angle):
        a = math.radians(angle)
        return _w16_beam(end_cuts=[EndCut(
            end="FINISH", normal=(math.cos(a), 0.0, -math.sin(a)),
            x_at_centre=x, angle_deg=angle)])

    inset = 150.0 * math.tan(math.radians(9.382))      # half of a 300 deep section
    assert check_features_bound(_bound_project(beam_with(5000.0 - inset, 9.382))) == []
    assert [f["check"] for f in check_features_bound(
        _bound_project(beam_with(2500.0, 9.382)))] == ["CUT_IS_NOT_AT_AN_END"]
    assert [f["check"] for f in check_features_bound(
        _bound_project(beam_with(5000.0, 75.0)))] == ["CUT_ANGLE_IMPLAUSIBLE"]
