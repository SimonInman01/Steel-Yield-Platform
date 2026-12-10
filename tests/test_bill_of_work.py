"""The bill of work: quantities a price is built from, and how each is known."""

from __future__ import annotations

import pytest

from src import bill_of_work as bow
from src.fabrication_schema import (Assembly, DrawingSheet, FabricationProject,
                                    Hole, MaterialDef, Part, ProfileDef, Provenance, Weld)


def _project(asm_qty=2):
    beam = Part(part_mark="B1", assembly_mark="A1", part_type="MAIN_MEMBER",
                quantity_per_assembly=1, manufacturing_length_mm=2000,
                mass_kg_computed=152.4,
                profile=ProfileDef(designation="HEM160", family="HEM", dstv_code="I",
                                   resolved=True, depth_mm=180, width_mm=166,
                                   web_thickness_mm=14, mass_per_m=76.2),
                material=MaterialDef(grade="S235JR"))
    beam.features.holes = [Hole(feature_id="h1", diameter_mm=22),
                           Hole(feature_id="h2", diameter_mm=22),
                           Hole(feature_id="h3", diameter_mm=18, slot_length_mm=30)]
    beam.features.copes = 1
    beam.nc_block_reasons = ["REVIEWER_APPROVAL_NOT_RECORDED", "HOLE_FACE_SEMANTICS_UNRESOLVED"]
    plate = Part(part_mark="P1", assembly_mark="A1", part_type="PLATE",
                 quantity_per_assembly=4, manufacturing_length_mm=200, width_mm=100,
                 thickness_mm=10, mass_kg_computed=1.57,
                 profile=ProfileDef(designation="PLT10*100", family="PLT", dstv_code="B",
                                    resolved=True, thickness_mm=10))
    welds = [Weld(weld_id="w1", weld_type="FILLET", throat_a_mm=4, length_mm=40, count=3),
             Weld(weld_id="w2", weld_type="FILLET", throat_a_mm=4, length_mm=None, count=8),
             Weld(weld_id="w3", weld_type="FILLET", throat_a_mm=6, length_mm=100, count=1)]
    asm = Assembly(assembly_mark="A1", quantity=asm_qty, parts=[beam, plate], welds=welds)
    return FabricationProject(sheets=[DrawingSheet(sheet_id="S1", assemblies=[asm], provenance=Provenance(source_file="D1.pdf", source_path="D1.pdf", sha256="0", file_size=0, page_count=1))])


def test_part_rows_carry_quantities_and_how_they_are_known():
    rows = {r["mark"]: r for r in bow.rows_for(_project(), drawing="D1") if r["line"] == "PART"}
    b, p = rows["B1"], rows["P1"]
    assert (b["qty_total"], b["kg_total"], b["weight_basis"]) == (2, 304.8, "COMPUTED_FROM_STATED_SIZE")
    assert b["holes_by_diameter"] == "22x2" and b["holes_total"] == 4 and b["slots_total"] == 2
    assert b["copes_notches_total"] == 2 and b["end_cuts_total"] == 4
    # 2h + 4b - 2tw = 996 mm of perimeter, over 2 m.
    assert b["paint_m2_each"] == pytest.approx(1.992)
    assert b["open_issues"] == "HOLE_FACE_SEMANTICS_UNRESOLVED"     # routine reason hidden
    assert p["qty_total"] == 8 and p["grade"] == "NOT_STATED"
    assert p["open_issues"].startswith("MATERIAL_GRADE_NOT_STATED")
    assert p["plate_cut_perimeter_mm_total"] == 8 * 600 and p["cut_basis"] == "STATED_BLANK"
    assert p["paint_m2_each"] == pytest.approx((2 * 200 * 100 + 2 * 300 * 10) / 1e6, abs=1e-3)
    assert p["end_cuts_total"] == ""


def test_full_joint_welds_are_counted_not_dropped():
    welds = {r["weld_size"]: r for r in bow.rows_for(_project(), drawing="D1") if r["line"] == "WELD"}
    assert (welds["a4"]["weld_mm"], welds["a4"]["weld_joints_unmeasured"]) == (240.0, 16)
    assert welds["a4"]["open_issues"].startswith("WELD_FULL_JOINT_LENGTH_NOT_PRINTED")
    assert (welds["a6"]["weld_mm"], welds["a6"]["weld_joints_unmeasured"]) == (200.0, 0)


def test_bought_in_and_unassigned_holes_from_the_reading():
    diag = {"bought_in": [{"item": "9", "qty": 2, "material_no": "M6", "description": "nut M6"}],
            "hole_rings": [{"diameter_mm": 22}, {"diameter_mm": 22}, {"diameter_mm": None}]}
    rows = bow.rows_for(_project(asm_qty=1), diag, drawing="D1")
    bought = next(r for r in rows if r["line"] == "BOUGHT_IN")
    seen = next(r for r in rows if r["line"] == "HOLES_SEEN")
    assert bought["qty_total"] == 2 and bought["kg_total"] == ""
    assert seen["holes_by_diameter"] == "22x2|?x1"


def test_summary_totals_and_round_trip(tmp_path):
    rows = bow.rows_for(_project(), drawing="D1")
    path = bow.write(rows, tmp_path / "bow.csv")
    back = bow.read(path)
    assert [r["mark"] for r in back] == [r["mark"] for r in rows]
    s = {(r["group"], r["key"]): r for r in bow.summary(back)}
    assert s[("steel", "total")]["value"] == pytest.approx((304.8 + 8 * 1.57) / 1000, abs=1e-4)
    assert s[("tonnage_by_grade", "NOT_STATED")]["value"] == pytest.approx(0.0126, abs=1e-4)
    assert s[("weld_by_size", "a4")]["note"] == "plus 16 full-length joint(s) not measured"
    assert s[("open", "parts_not_released")]["value"] == 2
