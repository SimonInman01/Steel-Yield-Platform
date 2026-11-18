"""An IfcElementAssembly is a thing somebody builds, and nothing else is one.

The rule: assemblies are written as assemblies; loose parts stay standalone
and are grouped only by the project number. Neither is dropped and neither is
invented.

Two cases were being written as assemblies and are not:

**The drawing.** A sheet that details twenty loose angles carries them under
its own number, so the IFC claimed every angle belonged to an assembly called
00007662 - which is a drawing, not a thing anybody builds. A viewer showed it
as a level of structure, and a reviewer reasonably asked what it was.

**A single piece.** SP6 is one plate. An assembly of one adds a level of
nesting that says nothing and has to be clicked through in every viewer.

What loose parts genuinely share is the job they are for, so that is what
groups them - an IfcGroup, which says they belong together administratively
without claiming they are assembled together.
"""

from __future__ import annotations

import pytest

ifcopenshell = pytest.importorskip("ifcopenshell")

from src.fabrication_schema import (Assembly, DrawingSheet,  # noqa: E402
                                    FabricationProject, Part, ProfileDef,
                                    Provenance)
from src.ifc_fmv_writer import FmvWriter  # noqa: E402


def _part(mark, parent=None, kind="PLATE"):
    """A plate, or a rolled section where the test needs a member.

    A member carries a section, not a thickness, and the writer rightly
    refuses to invent a flange for it.
    """
    if kind == "MAIN_MEMBER":
        prof = ProfileDef(designation="HEA240", family="HEA", resolved=True,
                          depth_mm=230.0, width_mm=240.0,
                          web_thickness_mm=7.5, flange_thickness_mm=12.0,
                          fillet_radius_mm=21.0)
    else:
        prof = ProfileDef(designation="PLT10*100", family="PLT", resolved=True,
                          thickness_mm=10.0, width_mm=100.0)
    return Part(part_mark=mark, assembly_mark="A", parent_mark=parent,
                part_type=kind, manufacturing_length_mm=500.0,
                width_mm=100.0, thickness_mm=10.0, quantity_per_assembly=1,
                # The pipeline sets this; left at its default a part is written
                # as a generic IfcBuildingElementPart and the test would be
                # checking a shape the real model never produces.
                ifc_class="IfcBeam" if kind == "MAIN_MEMBER" else "IfcPlate",
                profile=prof)


def _project(parts, mark="A", sheet_id="S", number="JOB-1"):
    return FabricationProject(
        project_number=number,
        sheets=[DrawingSheet(
            sheet_id=sheet_id,
            provenance=Provenance(source_file="s.pdf", source_path="s.pdf",
                                  sha256="0" * 64, file_size=1, page_count=1),
            assemblies=[Assembly(assembly_mark=mark, parts=parts)])])


def _write(project):
    return FmvWriter(project, author="pytest").build()


def _names(f, kind):
    return sorted(e.Name for e in f.by_type(kind))


# -- what counts as an assembly ------------------------------------------

def test_two_parts_welded_together_are_an_assembly():
    f = _write(_project([_part("A", kind="MAIN_MEMBER"), _part("F1")]))
    assert _names(f, "IfcElementAssembly") == ["A"]


def test_a_single_part_is_not_an_assembly_of_one():
    f = _write(_project([_part("SP6")], mark="SP6"))
    assert f.by_type("IfcElementAssembly") == []
    assert _names(f, "IfcPlate") == ["SP6"]


def test_a_drawing_number_is_not_an_assembly():
    """Twenty loose angles on one sheet do not make the sheet a thing."""
    parts = [_part(f"L{n}") for n in range(4)]
    f = _write(_project(parts, mark="00007662", sheet_id="00007662"))
    assert f.by_type("IfcElementAssembly") == []
    assert len(f.by_type("IfcPlate")) == 4


def test_a_part_with_sub_parts_is_still_an_assembly():
    """And the sub-assembly nests inside it, rather than sitting beside it.

    576 holds P1, so 576 is itself an assembly and belongs within A - which
    is what IFC means by nesting and what a fabricator means by a sub-weld.
    """
    f = _write(_project([_part("576", kind="MAIN_MEMBER"),
                         _part("P1", parent="576")]))
    assert _names(f, "IfcElementAssembly") == ["576", "A"]
    inner = next(a for a in f.by_type("IfcElementAssembly") if a.Name == "576")
    holding = [r for r in f.by_type("IfcRelAggregates")
               if inner in (r.RelatedObjects or ())]
    assert holding and holding[0].RelatingObject.Name == "A"


# -- loose parts are kept, not dropped -----------------------------------

def test_a_loose_part_is_written_in_its_own_right():
    """Not dropped, not nested in something that does not exist."""
    f = _write(_project([_part("SP6")], mark="SP6"))
    plate = f.by_type("IfcPlate")[0]
    contained = [r for r in f.by_type("IfcRelContainedInSpatialStructure")
                 if plate in r.RelatedElements]
    assert contained, "the part is not in the spatial structure at all"


def test_loose_parts_are_grouped_by_the_project_number():
    parts = [_part(f"L{n}") for n in range(3)]
    f = _write(_project(parts, mark="00007662", sheet_id="00007662",
                        number="7130"))
    groups = f.by_type("IfcGroup")
    assert [g.Name for g in groups] == ["7130"]
    rel = f.by_type("IfcRelAssignsToGroup")[0]
    assert sorted(o.Name for o in rel.RelatedObjects) == ["L0", "L1", "L2"]


def test_parts_inside_an_assembly_are_not_also_grouped_loose():
    """An element belongs under exactly one parent."""
    f = _write(_project([_part("A", kind="MAIN_MEMBER"), _part("F1")]))
    assert f.by_type("IfcGroup") == []


def test_no_project_number_is_said_out_loud_rather_than_guessed():
    """The drawing number would group them - and would be a lie.

    Grouping loose parts under the sheet they were detailed on puts them back
    inside the thing nobody builds, by another name.
    """
    project = _project([_part("L1")], mark="S", sheet_id="S", number=None)
    project.project_name = None
    f = _write(project)
    assert f.by_type("IfcGroup") == []
    assert any(w.startswith("LOOSE_PARTS_UNGROUPED")
               for w in project.warnings), project.warnings


def test_a_group_is_not_an_assembly():
    """IfcGroup says "same job", IfcElementAssembly says "same item"."""
    f = _write(_project([_part("L1")], mark="S", sheet_id="S", number="7130"))
    assert f.by_type("IfcElementAssembly") == []
    assert len(f.by_type("IfcGroup")) == 1


# -- against the sheets this was found on --------------------------------

def test_the_eltel_sheet_no_longer_claims_to_be_an_assembly():
    """00007662 details loose angles and two real assemblies, 576 and 577."""
    import glob

    hits = sorted(glob.glob("../eltel_out/00007662*.ifc"))
    if not hits:
        pytest.skip("00007662 has not been built here")
    f = ifcopenshell.open(hits[0])
    names = _names(f, "IfcElementAssembly")
    assert "00007662" not in names, "the drawing number is being written as one"
    assert names == ["576", "577"]
