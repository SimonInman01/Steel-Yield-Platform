"""Stage 0-4 regression tests against the B50 reference drawing."""

from __future__ import annotations

import pytest

from .conftest import B50_PDF


pytestmark = pytest.mark.skipif(not B50_PDF.is_file(), reason="B50 reference PDF not available")


def test_intake_classifies_native_vector(b50):
    prov = b50.project.sheets[0].provenance
    assert prov.geometry_mode.value == "VECTOR"
    assert prov.source_system and "Tekla" in prov.source_system
    assert len(prov.sha256) == 64
    assert prov.language == "nl"


def test_title_block_fields(b50):
    prov = b50.project.sheets[0].provenance
    assert prov.project_number == "2019-0412"
    assert prov.project_name == "DIGI-STEEL REFERENCE"
    assert prov.drawn_by == "HJV"
    assert prov.drawing_scale == "1:5"
    assert prov.sheet_format == "A3"


def test_empty_status_field_is_unknown_not_blank(b50):
    """The Status box exists but is empty. That is a document-control finding,
    not a missing field, and it must not be silently treated as approved."""
    prov = b50.project.sheets[0].provenance
    assert prov.drawing_status == "UNKNOWN"
    assert any(b.startswith("DRAWING_STATUS_UNKNOWN") for b in b50.project.blockers)


def test_execution_class_placeholder_blocks(b50):
    """Hard rule 8: 'XXX' is an unresolved placeholder, not an execution class."""
    hit = [b for b in b50.project.blockers if "EXECUTION_CLASS_UNRESOLVED" in b]
    assert hit
    assert "XXX" in hit[0]


def test_note_panel_above_title_block_rule_is_still_harvested(b50):
    """The EN 1090-2 note panel sits above the title block's top rule; the wider
    annotation zone must still pick it up."""
    kv = b50.diag["title_block_keys"]
    assert kv["Uitvoeringsklasse"] == "XXX"
    assert kv["Functionele tolerantie klasse"] == "1"


def test_possible_revision_is_flagged_not_adopted(b50):
    """'Tekening: A  [B.50]' may hide a revision letter. Flag it, never adopt it."""
    assert b50.project.sheets[0].provenance.drawing_revision is None
    assert any("POSSIBLE_REVISION_IN_DRAWING_FIELD" in w for w in b50.project.warnings)


def test_views_segmented(b50):
    labels = {v["label"] for v in b50.diag["views"]}
    assert {"Vooraanzicht", "Bovenaanzicht", "A - A"} <= labels
    section = next(v for v in b50.diag["views"] if v["label"] == "A - A")
    assert section["kind"] == "SECTION"
    assert section["circle_count"] == 4


def test_schedule_rows(b50):
    asm = b50.assembly
    assert asm.assembly_mark == "B50"
    assert asm.quantity == 6
    assert asm.overall_length_mm == 2931.0
    assert asm.total_mass_kg == 70.0
    assert [p.part_mark for p in asm.parts] == ["B50", "F76"]


def test_main_member_resolved_against_catalogue(b50):
    main = b50.assembly.main_part
    assert main.part_mark == "B50"
    assert main.part_type == "MAIN_MEMBER"
    assert main.ifc_class == "IfcBeam"
    assert main.profile.designation == "IPE200"
    assert main.profile.resolved
    assert main.profile.depth_mm == 200.0
    assert main.profile.width_mm == 100.0
    assert main.material.grade == "S275"
    assert main.manufacturing_length_mm == 2911.0
    assert main.quantity_per_assembly == 1
    assert main.quantity_in_project == 6


def test_plate_row_parsed(b50):
    plate = next(p for p in b50.assembly.parts if p.part_mark == "F76")
    assert plate.part_type == "PLATE"
    assert plate.ifc_class == "IfcPlate"
    assert plate.thickness_mm == 10.0
    assert plate.width_mm == 150.0
    assert plate.manufacturing_length_mm == 210.0
    assert plate.quantity_per_assembly == 2
    assert plate.quantity_in_project == 12


def test_mass_cross_check_within_tolerance(b50):
    for part in b50.assembly.parts:
        assert part.mass_kg is not None
        assert part.mass_kg_computed is not None
        rel = abs(part.mass_kg_computed - part.mass_kg) / part.mass_kg
        assert rel <= 0.02, f"{part.part_mark} mass delta {rel:.3%}"


def test_weld_instruction_captured(b50):
    for part in b50.assembly.parts:
        assert part.features.weld_instruction
        assert "a=4" in part.features.weld_instruction


def test_unknowns_are_never_zero(b50):
    """Hard rule 9: an unresolved value is None, never 0."""
    for part in b50.assembly.parts:
        for field in ("manufacturing_length_mm", "mass_kg", "thickness_mm"):
            v = getattr(part, field)
            assert v is None or v > 0


# -- end copes ------------------------------------------------------------
#
# B50's elevation is shortened, so the band search that gates the member-feature
# route never matches and both copes went unread. The beam came out square and
# its end plates were welded round a bottom flange that stops 72 mm short.


def test_b50_has_a_bottom_cope_at_each_end(b50):
    copes = b50.assembly.main_part.features.cope_features
    assert len(copes) == 2
    assert {c.end for c in copes} == {"START", "FINISH"}
    for c in copes:
        assert c.flange == "BOTTOM"
        assert c.length_mm == pytest.approx(72.0, abs=0.2)
        assert c.depth_mm == pytest.approx(105.0, abs=0.2)


def test_b50_cope_depth_and_the_remaining_web_account_for_the_section(b50):
    """95 + 105 = 200 is printed on the sheet, and the two dimensions are what
    prove the cut: neither alone fixes it."""
    cope = b50.assembly.main_part.features.cope_features[0]
    depth = b50.assembly.main_part.profile.depth_mm
    assert cope.depth_mm + 95.0 == pytest.approx(depth, abs=0.2)


def test_b50_copes_cite_the_strokes_they_were_read_from(b50):
    for c in b50.assembly.main_part.features.cope_features:
        assert c.source == "DRAWING"
        assert len(c.evidence.source_object_ids) >= 2   # the closing V and the cut face
        assert c.evidence.extraction_method == "NATIVE_VECTOR"


def test_b50_top_flange_is_not_coped(b50):
    """Only the bottom flange is cut. Coping both would halve the weld again and
    leave the end plate attached to a stub."""
    assert all(c.flange == "BOTTOM"
               for c in b50.assembly.main_part.features.cope_features)


def test_b50_welds_stop_at_the_cope(b50_ifc):
    """759 mm, not the 939 mm of an uncoped IPE200: the bottom flange is not
    there to weld to, and neither is the bottom half of the web."""
    import re

    runs = [float(m) for m in
            re.findall(r"FILLET fillet a=[\d.]+ z=[\d.]+ l=([\d.]+)",
                       b50_ifc.read_text(encoding="utf-8"))]
    assert len(runs) == 16
    assert sum(runs) == pytest.approx(759.36, abs=1.0)
    # The web run is what the cope shortens; an uncoped IPE200 gives 128.92.
    assert max(runs) == pytest.approx(100.0, abs=0.1)      # the top flange face
    assert sorted(runs)[-3] == pytest.approx(83.92, abs=0.5)
