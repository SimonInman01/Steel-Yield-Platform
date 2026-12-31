"""Stage 8/9 - IFC2X3 output, property sets and NC release gating."""

from __future__ import annotations

import math

import numpy as np
import pytest

import ifcopenshell
import ifcopenshell.geom

from src.fabrication_schema import Part, ReleaseState
from src.nc_release import approve_for_nc

from .conftest import B50_PDF

pytestmark = pytest.mark.skipif(not B50_PDF.is_file(), reason="B50 reference PDF not available")


@pytest.fixture(scope="module")
def model(b50_ifc):
    return ifcopenshell.open(str(b50_ifc))


def _psets(element) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for rel in element.IsDefinedBy or []:
        if not rel.is_a("IfcRelDefinesByProperties"):
            continue
        d = rel.RelatingPropertyDefinition
        if d.is_a("IfcPropertySet"):
            out[d.Name] = {
                p.Name: (p.NominalValue.wrappedValue if p.NominalValue else None)
                for p in d.HasProperties
            }
    return out


def _world(element):
    s = ifcopenshell.geom.settings()
    s.set("use-world-coords", True)
    sh = ifcopenshell.geom.create_shape(s, element)
    v = np.array(sh.geometry.verts).reshape(-1, 3)
    f = np.array(sh.geometry.faces).reshape(-1, 3)
    a, b, c = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    vol = abs(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6.0)
    return v.min(0) * 1000.0, v.max(0) * 1000.0, vol * 1e9      # mm, mm, mm3


# -- schema and structure -------------------------------------------------

def test_schema_is_ifc2x3(model):
    assert model.schema == "IFC2X3"


def test_owner_history_present(model):
    """Mandatory in IFC2X3, unlike IFC4."""
    assert model.by_type("IfcOwnerHistory")
    for e in model.by_type("IfcRoot"):
        assert e.OwnerHistory is not None


def test_units_are_millimetres(model):
    units = [u for ua in model.by_type("IfcUnitAssignment") for u in ua.Units]
    length = next(u for u in units if u.is_a("IfcSIUnit") and u.UnitType == "LENGTHUNIT")
    assert length.Prefix == "MILLI" and length.Name == "METRE"


def test_spatial_and_assembly_hierarchy(model):
    assert len(model.by_type("IfcProject")) == 1
    assert len(model.by_type("IfcSite")) == 1
    assert len(model.by_type("IfcBuildingStorey")) == 1
    asms = model.by_type("IfcElementAssembly")
    assert len(asms) == 1
    asm = asms[0]
    assert asm.Name == "B50"
    assert asm.AssemblyPlace == "FACTORY"
    kids = [o for rel in model.by_type("IfcRelAggregates")
            if rel.RelatingObject == asm for o in rel.RelatedObjects]
    steel = {k.Name for k in kids if not k.is_a("IfcFastener")}
    assert steel == {"B50", "F76-01", "F76-02"}
    # Welds are aggregated into the assembly alongside the parts.
    assert all(k.is_a("IfcFastener") for k in kids if k.Name not in steel)


def test_quantity_two_plate_becomes_two_elements(model):
    assert len(model.by_type("IfcPlate")) == 2
    assert len(model.by_type("IfcBeam")) == 1


def test_beam_uses_catalogue_i_profile(model):
    prof = model.by_type("IfcIShapeProfileDef")
    assert len(prof) == 1
    p = prof[0]
    assert p.ProfileName == "IPE200"
    assert p.OverallDepth == 200.0
    assert p.OverallWidth == 100.0
    assert p.WebThickness == 5.6
    assert p.FlangeThickness == 8.5
    assert p.Position is not None          # mandatory in IFC2X3


def test_validated_holes_are_cut_into_the_plate_solid(model):
    voided = model.by_type("IfcArbitraryProfileDefWithVoids")
    assert len(voided) == 1
    assert len(voided[0].InnerCurves) == 4
    for circle in voided[0].InnerCurves:
        assert circle.is_a("IfcCircle")
        assert circle.Radius == pytest.approx(11.0, abs=0.05)


# -- geometry -------------------------------------------------------------

def test_beam_world_geometry(model):
    beam = model.by_type("IfcBeam")[0]
    mn, mx, vol = _world(beam)
    assert mx[0] - mn[0] == pytest.approx(2911.0, abs=0.2)    # length along +X
    assert mx[1] - mn[1] == pytest.approx(100.0, abs=0.2)     # flange width
    assert mx[2] - mn[2] == pytest.approx(200.0, abs=0.2)     # depth
    # The solid is the *finished* part, so it is lighter than the schedule's
    # 65.1 kg. That figure is the nominal 22.4 kg/m over 2911 mm, which is the
    # bar before anything is cut from it; B50's two 72 x 105 copes take 1.57 kg
    # of flange and web back out. Asserting the solid against the schedule mass
    # only passed while the copes were being missed.
    assert vol / 1e9 * 7850 == pytest.approx(63.6, rel=0.02)
    assert 22.4 * 2.911 == pytest.approx(65.1, rel=0.01)       # the schedule figure


def test_plates_sit_at_both_ends(model):
    xs = sorted(_world(p)[0][0] for p in model.by_type("IfcPlate"))
    assert xs[0] == pytest.approx(-10.0, abs=0.2)
    assert xs[1] == pytest.approx(2911.0, abs=0.2)


def test_assembly_envelope_matches_drawing(model):
    lo, hi = [], []
    for e in model.by_type("IfcBeam") + model.by_type("IfcPlate"):
        mn, mx, _ = _world(e)
        lo.append(mn[0])
        hi.append(mx[0])
    assert max(hi) - min(lo) == pytest.approx(2931.0, abs=0.3)


def test_plate_vertical_offset_applied(model):
    plate = model.by_type("IfcPlate")[0]
    mn, mx, _ = _world(plate)
    assert (mn[2] + mx[2]) / 2 == pytest.approx(65.0, abs=0.3)
    assert mx[2] - mn[2] == pytest.approx(210.0, abs=0.2)
    assert mx[1] - mn[1] == pytest.approx(150.0, abs=0.2)


# -- property sets and release -------------------------------------------

def test_required_psets_present(model):
    plate = next(p for p in model.by_type("IfcPlate") if p.Name == "F76-01")
    ps = _psets(plate)
    for name in (
        "Pset_FabricationManufacturingView", "Pset_FabricationIdentity",
        "Pset_FabricationGeometry", "Pset_FabricationFeatures",
        "Pset_FabricationNC", "Pset_DrawingEvidence",
    ):
        assert name in ps, f"missing {name}"


def test_exchange_view_declared(model):
    plate = model.by_type("IfcPlate")[0]
    v = _psets(plate)["Pset_FabricationManufacturingView"]
    assert v["ExchangeView"] == "LogicSteel Fabrication Manufacturing View v0.1"
    assert v["IfcSchema"] == "IFC2X3"
    assert v["SourceStatus"] == "DRAWING_DERIVED_DRAFT"


def test_header_declares_the_view(model):
    desc = " ".join(model.header.file_description.description)
    assert "ViewDefinition [LogicSteel Fabrication Manufacturing View v0.1]" in desc
    assert "ExchangeRequirement [Fabrication Manufacturing View]" in desc
    assert "SourceStatus [DRAWING_DERIVED_DRAFT]" in desc


def test_project_level_exchange_declaration(model):
    """A consumer must be able to identify the view without opening an element."""
    project = model.by_type("IfcProject")[0]
    v = _psets(project)["Pset_FabricationManufacturingView"]
    assert v["ExchangeView"] == "LogicSteel Fabrication Manufacturing View v0.1"
    assert v["IfcSchema"] == "IFC2X3"
    assert v["IsCertifiedReferenceView"] == "FALSE"
    assert v["SourceDocument"] == "Merk B50 - MERK.pdf"
    assert len(v["SourceHash"]) == 64
    assert v["ProjectReleaseState"] == "BLOCKED"
    assert v["ProjectBlockerCount"] == 3


def test_every_fabrication_object_declares_the_view(model):
    """Assembly and all parts, not just some of them."""
    for e in model.by_type("IfcElementAssembly") + model.by_type("IfcBeam") + model.by_type("IfcPlate"):
        assert "Pset_FabricationManufacturingView" in _psets(e), e.Name


def test_nc_release_is_blocked_and_never_auto_approved(model):
    for e in model.by_type("IfcBeam") + model.by_type("IfcPlate"):
        nc = _psets(e)["Pset_FabricationNC"]
        assert nc["NCReleaseState"] != "APPROVED_FOR_NC"
        assert nc["NCBlockReason"]
        assert nc["NCReviewer"] in (None, "UNRESOLVED")


def test_unknowns_written_as_token_not_zero(model):
    plate = model.by_type("IfcPlate")[0]
    ident = _psets(plate)["Pset_FabricationIdentity"]
    assert ident["DrawingStatus"] == "UNKNOWN"
    assert ident["DrawingRevision"] == "UNRESOLVED"


def test_evidence_ids_travel_into_the_ifc(model):
    plate = model.by_type("IfcPlate")[0]
    ev = _psets(plate)["Pset_DrawingEvidence"]
    assert ev["DrawingObjectIDs"]
    assert ev["VectorGeometryStatus"] == "VECTOR"
    assert ev["OCRFallbackUsed"] == "FALSE"
    assert ev["ConflictStatus"] == "CONFLICTS_PRESENT"


def test_source_hash_recorded(model, b50):
    expected = b50.project.sheets[0].provenance.sha256
    plate = model.by_type("IfcPlate")[0]
    assert _psets(plate)["Pset_FabricationIdentity"]["SourceHash"] == expected


# -- release gate ---------------------------------------------------------

def test_approve_for_nc_refuses_while_blockers_remain(b50):
    for part in b50.assembly.parts:
        assert approve_for_nc(part, "A. Reviewer") is False
        assert part.release_state is not ReleaseState.APPROVED_FOR_NC


def test_approve_for_nc_refuses_empty_reviewer():
    p = Part(part_mark="X", assembly_mark="A", nc_block_reasons=["REVIEWER_APPROVAL_NOT_RECORDED"])
    assert approve_for_nc(p, "  ") is False
    assert approve_for_nc(p, "Named Engineer") is True
    assert p.release_state is ReleaseState.APPROVED_FOR_NC
    assert p.nc_block_reasons == []


def test_plate_geometry_validated_but_release_blocked(b50):
    """Geometry status and NC release are separate axes."""
    plate = next(p for p in b50.assembly.parts if p.part_mark == "F76")
    assert plate.geometry_status.value == "VALIDATED_FEATURE_GEOMETRY"
    assert plate.release_state is ReleaseState.BLOCKED_RFI
    assert plate.machine_route == "V-325"


# -- welds ----------------------------------------------------------------

def test_welds_generated_from_rules(model):
    """B50 has two end plates, so the rule is the member section perimeter -
    cut to where the plate is actually there. Its plate sits 65 mm high, so the
    bottom flange has no plate and gets no weld.

    Eight runs an end, not seven: the boundary of the contact is the section
    where the plate covers it *and the plate's own edge where it does not*. F76
    stops 40 mm below the member's centreline, across the web, and that edge is
    welded too - a short run the section outline alone never produces.
    """
    welds = model.by_type("IfcFastener")
    assert len(welds) == 16
    for w in welds:
        assert w.Representation is not None      # every weld has a solid

    lengths = [round(_psets(w)["Pset_FabricationWeld"]["WeldLength"], 2)
               for w in welds]
    assert lengths.count(5.6) == 2               # the plate's lower edge, web thick


def test_weld_runs_respect_the_root_radius(model):
    """A run stops at each root fillet it dies into - and only there.

    The deduction belongs to the *end* of a run, not the run. Taken per run, as
    it was, the web loses it once when it meets a fillet at both ends, and a
    flange outer face loses it despite meeting none - which is why an IPE300 end
    plate totalled short of the 1157.8 mm the reference export gives.

    On an IPE200 (b=100, d=200, tf=8.5, tw=5.6, r=12) that leaves four distinct
    runs: the flange outer face at its full 100, the flange undersides at
    (100-5.6)/2 less one fillet, the flange tips at 8.5, and the web faces less
    a fillet at each end.
    """
    half = (2 * 12.0 - math.pi * 12.0 / 2) / 2
    lengths = {
        round(_psets(w)["Pset_FabricationWeld"]["WeldLength"], 2)
        for w in model.by_type("IfcFastener")
    }
    assert 100.0 in lengths, f"flange outer face should be full width: {sorted(lengths)}"
    assert round((100.0 - 5.6) / 2 - half, 2) in lengths, sorted(lengths)
    assert 8.5 in lengths, f"flange tip should be the flange thickness: {sorted(lengths)}"
    # B50's plate is the extended kind - it stands 65 mm high and leaves the
    # bottom flange bare - so its web run is clipped and cannot show the full
    # unclipped length. That identity is checked directly in
    # test_corrected_defects.test_end_plate_perimeter_totals_the_section.
    web = max(lengths)
    assert web < 200.0 - 2 * 8.5 - 2 * half, sorted(lengths)


def test_welds_lie_on_the_joint(model):
    """A fillet must sit in the free corner, not inside the steel."""
    for w in model.by_type("IfcFastener"):
        p = _psets(w)["Pset_FabricationWeld"]
        assert p["GeometryCheck"] == "ON_JOINT"
        assert (p["PenetrationFraction"] or 0.0) <= 0.01


def test_weld_symbol_overrides_the_general_note(model):
    """B50 notes 'Lassen a=4' and every end-plate joint carries a 3.

    So the symbol governs, and the sheet's own convention says what the 3
    means: the note is written 'a=4, volgens NEN-EN-ISO 2553:2014', and in
    ISO 2553 'a' is the design throat. A bare numeral beside a symbol takes
    the sheet's convention, so 3 is a 3 mm throat and the leg is 4.24.

    This previously recorded leg 3 and throat 2.12 - the same number read as
    the other dimension, specifying every weld on the drawing about thirty
    per cent under. An earlier version of this docstring asserted "Tekla
    agrees (z=3)" with nothing in the repository checking it, and in the same
    breath called the symbol a=3; if the fabricator's model really does hold
    z=3 for an a=3 symbol then the model disagrees with its own drawing note,
    which is worth their knowing either way.
    """
    throats, legs, sources = set(), set(), set()
    for w in model.by_type("IfcFastener"):
        p = _psets(w)["Pset_FabricationWeld"]
        throats.add(p["ThroatThickness_a"])
        legs.add(p["LegLength_z"])
        sources.add(p["SourceOfRecord"])
    assert throats == {3.0}, "the symbol states a 3 mm throat"
    assert legs == {4.24}, "and an equal-leg fillet of 3 mm throat has a 4.24 leg"
    assert sources == {"DRAWING_SYMBOL"}
