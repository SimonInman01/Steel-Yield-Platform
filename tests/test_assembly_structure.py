"""An assembly has to read as one object, not as a pile in the same file.

IFC gives an element exactly one parent. A part aggregated into an
``IfcElementAssembly`` belongs to the assembly; it reaches the storey through
the assembly and must not also appear in the storey's
``IfcRelContainedInSpatialStructure``.

Both were being written. K323 came out of the converter with every one of its
46 parts aggregated into the assembly **and** listed in the storey beside it,
so a viewer walking the spatial tree found 46 loose pieces next to an empty-
looking assembly. Every part was present, correctly placed and correctly
shaped - the file simply did not say they were one thing.

Nothing caught it because every check this project had counted parts, bodies,
holes and positions, and all of those were right. What was wrong was the one
relationship nobody had asserted.
"""

from __future__ import annotations

import pytest

ifcopenshell = pytest.importorskip("ifcopenshell")

from src.fabrication_schema import (Assembly, DrawingSheet,  # noqa: E402
                                    FabricationProject, Part, ProfileDef,
                                    Provenance)
from src.ifc_fmv_writer import FmvWriter                      # noqa: E402


def _plate(mark, t=10.0, w=200.0, length=300.0, station=1000.0):
    p = Part(part_mark=mark, assembly_mark="A1", part_type="PLATE",
             ifc_class="IfcPlate", thickness_mm=t, width_mm=w,
             manufacturing_length_mm=length,
             profile=ProfileDef(designation=f"PLT{t:g}*{w:g}", family="PLT",
                                resolved=True, thickness_mm=t, width_mm=w))
    p.instance_placements = [(station, 0.0, 0.0)]
    p.instance_labels = [f"{mark}-01"]
    return p


def _member(mark="M1"):
    p = Part(part_mark=mark, assembly_mark="A1", part_type="MAIN_MEMBER",
             ifc_class="IfcBeam", manufacturing_length_mm=5000.0,
             profile=ProfileDef(designation="IPE300", family="IPE",
                                resolved=True, depth_mm=300.0, width_mm=150.0,
                                web_thickness_mm=7.1, flange_thickness_mm=10.7,
                                fillet_radius_mm=15.0))
    p.instance_placements = [(0.0, 0.0, 0.0)]
    p.instance_labels = [f"{mark}-01"]
    return p


def _built(parts, mark="A1"):
    asm = Assembly(assembly_mark=mark, quantity=1, parts=parts,
                   overall_length_mm=5000.0)
    sheet = DrawingSheet(
        sheet_id="S1", assemblies=[asm],
        provenance=Provenance(source_file="x.pdf", source_path="x.pdf",
                              sha256="0" * 64, file_size=1, page_count=1))
    project = FabricationProject(project_name="t", project_number="P1",
                                 sheets=[sheet])
    w = FmvWriter(project)
    return w.build()


def _parents(f):
    """Every element, and how many parents each one claims."""
    seen: dict[int, int] = {}
    for rel in f.by_type("IfcRelAggregates"):
        for o in rel.RelatedObjects:
            seen[o.id()] = seen.get(o.id(), 0) + 1
    for rel in f.by_type("IfcRelContainedInSpatialStructure"):
        for o in rel.RelatedElements:
            seen[o.id()] = seen.get(o.id(), 0) + 1
    return seen


def test_the_storey_holds_the_assembly_and_not_its_parts():
    f = _built([_member(), _plate("F1"), _plate("F2", station=4000.0)])
    contained = [o for rel in f.by_type("IfcRelContainedInSpatialStructure")
                 for o in rel.RelatedElements]
    assert [o.is_a() for o in contained] == ["IfcElementAssembly"]


def test_every_part_reaches_the_storey_through_the_assembly():
    f = _built([_member(), _plate("F1"), _plate("F2", station=4000.0)])
    asm = f.by_type("IfcElementAssembly")[0]
    aggregated = [o for rel in f.by_type("IfcRelAggregates")
                  if rel.RelatingObject == asm for o in rel.RelatedObjects]
    assert len(aggregated) >= 3
    marks = {o.Tag for o in aggregated}
    assert {"M1", "F1", "F2"} <= marks


def test_no_element_claims_two_parents():
    """The rule, asserted directly. An element aggregated into an assembly
    and also contained in the storey has two, and a viewer has to pick."""
    f = _built([_member(), _plate("F1"), _plate("F2", station=4000.0)])
    twice = {i: n for i, n in _parents(f).items() if n > 1}
    assert not twice, f"{len(twice)} element(s) declared under two parents"


def test_the_spatial_chain_above_the_assembly_is_intact():
    """Project -> site -> building -> storey -> assembly. Breaking the
    double-declaration must not break the chain that makes the file open."""
    f = _built([_member(), _plate("F1")])
    asm = f.by_type("IfcElementAssembly")[0]
    storey = [rel.RelatingStructure
              for rel in f.by_type("IfcRelContainedInSpatialStructure")][0]
    assert storey.is_a("IfcBuildingStorey")

    def parent_of(obj):
        for rel in f.by_type("IfcRelAggregates"):
            if obj in rel.RelatedObjects:
                return rel.RelatingObject
        return None

    building = parent_of(storey)
    site = parent_of(building)
    project = parent_of(site)
    assert building.is_a("IfcBuilding")
    assert site.is_a("IfcSite")
    assert project.is_a("IfcProject")
    assert asm.Tag == "A1"


def test_a_part_with_no_solid_is_still_part_of_the_assembly():
    """A fitting whose station is unknown is written without geometry. It is
    still steel on the drawing, so it stays in the assembly - dropping it
    would shrink the model to the parts that happened to be placed."""
    stray = _plate("F9")
    stray.instance_placements = [(0.0, 0.0, 0.0)]      # unplaced
    f = _built([_member(), _plate("F1"), stray])
    asm = f.by_type("IfcElementAssembly")[0]
    aggregated = [o for rel in f.by_type("IfcRelAggregates")
                  if rel.RelatingObject == asm for o in rel.RelatedObjects]
    by_tag = {o.Tag: o for o in aggregated}
    assert "F9" in by_tag
    assert by_tag["F9"].Representation is None
    # and the assembly is not empty because of it: the member beside it is
    # built, so "no solid" is this part's answer rather than the file's.
    assert by_tag["M1"].Representation is not None
