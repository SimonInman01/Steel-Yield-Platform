"""A part that holds other parts.

The fabricator's words: "576 should have the hierarchy of assembly, then 2
parts", and "576 is split into 1556 / 1558". So 576 is not a plate that happens
to share a sheet with 1556 and 1558 - it is the thing they are part of, and a
flat list of forty-odd pieces says nothing about which piece goes with which.

The composition itself is a reviewer's answer and not a reading, and these tests
are written so that stays visible: they check that a *stated* composition is
applied faithfully and that an unstated one is left alone. The evidence for
reading it off the sheet is there - an assembly mark is set in a rounded
balloon and a part mark in a rectangular box, both larger than the body text -
but until that classifier exists, guessing would put real parts inside
assemblies that do not contain them.
"""

from __future__ import annotations

import pytest

from src.eltel_sheet import apply_composition
from src.fabrication_schema import (Assembly, ManufacturingFeatures, Part,
                                    ProfileDef, SourceEvidence)

EV = SourceEvidence(page=1, extraction_method="NATIVE_VECTOR",
                    confidence=1.0, raw_value="test")


def _part(mark: str) -> Part:
    return Part(part_mark=mark, assembly_mark="00007662", part_type="PLATE",
                ifc_class="IfcPlate",
                profile=ProfileDef(designation="BL10*330-429", raw_text="",
                                   family="PLT",
                                   ifc_profile_class="IfcRectangleProfileDef",
                                   dstv_code="B", resolved=True,
                                   thickness_mm=10.0, width_mm=330.0,
                                   depth_mm=330.0, evidence=EV),
                features=ManufacturingFeatures(), evidence=EV)


@pytest.fixture
def sheet():
    asm = Assembly(assembly_mark="00007662", quantity=1)
    asm.parts = [_part(m) for m in ("576", "1556", "1558", "578")]
    return asm, {"refused": []}


# -- the composition a reviewer has stated --------------------------------

def test_the_children_point_at_their_parent(sheet):
    asm, report = sheet
    apply_composition(asm, report)
    held = {p.part_mark: p.parent_mark for p in asm.parts}
    assert held["1556"] == "576"
    assert held["1558"] == "576"


def test_the_parent_is_not_made_a_child_of_itself(sheet):
    asm, report = sheet
    apply_composition(asm, report)
    assert next(p for p in asm.parts if p.part_mark == "576").parent_mark is None


def test_a_part_nobody_placed_stays_where_it_is(sheet):
    """578 is a standalone plate - the fabricator said so. Nothing may quietly
    adopt it just because it shares a sheet with an assembly."""
    asm, report = sheet
    apply_composition(asm, report)
    assert next(p for p in asm.parts if p.part_mark == "578").parent_mark is None


def test_the_parent_records_that_this_came_from_a_reviewer(sheet):
    """The one thing on the part that is not read from the sheet says so on its
    face, so it cannot later be mistaken for a reading."""
    asm, report = sheet
    apply_composition(asm, report)
    parent = next(p for p in asm.parts if p.part_mark == "576")
    assert any("CONFIRMED_BY_REVIEWER" in m for m in parent.validation_messages)


def test_a_child_that_is_not_on_the_sheet_is_reported_not_ignored():
    """A composition that half applies looks finished. If 1558 is missing the
    reader has to say so, because the nest it builds is then incomplete."""
    asm = Assembly(assembly_mark="00007662", quantity=1)
    asm.parts = [_part(m) for m in ("576", "1556")]
    report = {"refused": []}
    apply_composition(asm, report)
    assert any("1558" in line for line in report["refused"])


def test_a_sheet_without_the_parent_is_left_entirely_alone():
    asm = Assembly(assembly_mark="00007662", quantity=1)
    asm.parts = [_part(m) for m in ("1556", "1558")]
    report = {"refused": []}
    apply_composition(asm, report)
    assert all(p.parent_mark is None for p in asm.parts)
    assert report["refused"] == []


# -- what the IFC then says -----------------------------------------------
#
# A nest is only worth building if it survives into the file. IFC states
# containment with IfcRelAggregates, and the rule that matters is that an
# element hangs under exactly one parent: written under both the nest and the
# top assembly, a viewer shows the plate twice and the piece count is wrong.

ifcopenshell = pytest.importorskip("ifcopenshell")

from src.fabrication_schema import (DrawingSheet, FabricationProject,  # noqa: E402
                                    Provenance)
from src.ifc_fmv_writer import FmvWriter  # noqa: E402


@pytest.fixture
def written(sheet):
    asm, report = sheet
    apply_composition(asm, report)
    for p in asm.parts:
        p.manufacturing_length_mm = 429.0
        p.thickness_mm = 10.0
        p.width_mm = 330.0
        p.instance_placements = [(0.0, 100.0, 0.0)]
        p.instance_labels = [f"{p.part_mark}-01"]
        p.placement_status = "LAID_OUT_FOR_VIEWING_NOT_ERECTION"
    doc = DrawingSheet(
        sheet_id="00007662",
        provenance=Provenance(source_file="t.pdf", source_path="t.pdf",
                              sha256="0" * 64, file_size=1, page_count=1,
                              source_system="ELTEL"),
        assemblies=[asm])
    return FmvWriter(FabricationProject(sheets=[doc])).build()


def test_the_sub_assembly_is_its_own_assembly_in_the_file(written):
    """576 holds 1556 and 1558, so it is an assembly and is written as one.

    00007662 is not. It is the drawing these were detailed on, and an
    assembly of that name is a thing nobody builds - see
    tests/test_ifc_assemblies_only.py.
    """
    names = {a.Name for a in written.by_type("IfcElementAssembly")}
    assert names == {"576"}


def _under(f, name):
    """What hangs directly under one assembly, by the mark each element is an
    instance of. Elements are named per instance - ``1556-01`` - because every
    instance of a quantity is detailed separately."""
    node = next(a for a in f.by_type("IfcElementAssembly") if a.Name == name)
    return {o.Name.rsplit("-", 1)[0]
            for r in f.by_type("IfcRelAggregates") if r.RelatingObject == node
            for o in r.RelatedObjects}


def test_the_children_hang_under_the_sub_assembly(written):
    assert _under(written, "576") >= {"1556", "1558"}


def test_the_parent_keeps_the_material_its_own_label_names(written):
    """576 is a plate as well as an assembly - BL10*330-429 is printed under
    the mark. That element belongs inside the nest, not beside it."""
    assert "576" in _under(written, "576")


def test_no_element_hangs_under_two_parents(written):
    """Aggregated twice, a viewer shows the piece twice and the count is wrong."""
    seen: dict = {}
    for r in written.by_type("IfcRelAggregates"):
        for o in r.RelatedObjects:
            seen[o.id()] = seen.get(o.id(), 0) + 1
    assert [k for k, v in seen.items() if v > 1] == []


def test_a_nested_part_is_not_also_loose(written):
    """There is no top assembly now, so the rule has to hold without one.

    1556 and 1558 belong to 576 and must appear nowhere else; 578 belongs to
    nothing and must still be in the file in its own right, not dropped for
    want of an assembly to sit in.
    """
    aggregated = {o.Name.rsplit("-", 1)[0]
                  for r in written.by_type("IfcRelAggregates")
                  for o in r.RelatedObjects}
    assert {"1556", "1558"} <= aggregated
    assert "578" not in aggregated, "a loose plate is not inside anything"

    named = {e.Name.rsplit("-", 1)[0] for e in written.by_type("IfcPlate")}
    assert "578" in named, "the loose plate has gone missing entirely"
    held = {r.RelatingObject.Name
            for r in written.by_type("IfcRelAggregates")
            for o in r.RelatedObjects
            if o.Name.rsplit("-", 1)[0] in ("1556", "1558")}
    assert held == {"576"}
