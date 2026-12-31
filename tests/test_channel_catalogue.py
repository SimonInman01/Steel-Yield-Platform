"""The channel the drawings use, and the writer that had never seen one.

``UNP240`` is a DIN 1026-1 tapered-flange channel, 240 deep. It was named in
``rules/authority_policy.yaml`` as a family this reader expects and mapped to
DSTV code ``U`` in ``src/dstv_nc1.py`` - and it was in none of the four
catalogue files, so every UNP on VS21-0097 resolved to nothing: no dimensions,
no mass, no geometry, and nothing for the placement pass to match an outline
against.

The entry is DIN 1026-1 and the drawing set states two of its sizes back:

    K323 and K354   Pr1909  UNP240 x 700, 3 off, 71.1 kg   -> 33.86 kg/m
    K345            Pr1904  UNP220 x 700, 6 off, 125.8 kg  -> 29.95 kg/m

against 33.2 and 29.4 in the standard. Both run 2.0 % over, in the same
direction, agreeing with each other to within a tenth of a percent. That is a
systematic difference rather than a misread, and it is deliberately NOT
absorbed: the standard figure is stored, so the 2 % surfaces as a
MASS_MISMATCH for a reviewer instead of being quietly reconciled away.

The writer needed teaching too. ``_section_profile`` sent anything that was
not a plate, an angle or a hollow section to the I-section writer, which asks
a profile for an overall width and a web and will build a channel as a
symmetrical beam - the wrong steel, with no error raised. That is the third
time this trap has been found in this one file, so the families are written
out as lists that the dispatch and the dimension gate both read.
"""

from __future__ import annotations

import pytest

from src.fabrication_schema import Part, ProfileDef, SourceEvidence
from src.profile_normalise import Catalogues


@pytest.fixture(scope="module")
def cat():
    return Catalogues()


def _read(cat, text):
    return cat.resolve_profile(text, SourceEvidence())


# -- the section ------------------------------------------------------------

def test_the_channel_on_these_sheets_resolves(cat):
    p = _read(cat, "UNP240")
    assert p.resolved and p.family == "UNP"
    assert p.depth_mm == 240.0
    assert p.width_mm == 85.0
    assert p.web_thickness_mm == 9.5
    assert p.flange_thickness_mm == 13.0
    assert p.mass_per_m == pytest.approx(33.2)


def test_a_channel_is_not_an_i_section(cat):
    """It has one web at the back, not one in the middle. Written as an
    IfcIShapeProfileDef it would be a symmetrical beam of the same depth."""
    assert _read(cat, "UNP240").ifc_profile_class == "IfcUShapeProfileDef"
    assert _read(cat, "IPE300").ifc_profile_class == "IfcIShapeProfileDef"


def test_the_machine_code_the_family_was_always_mapped_to(cat):
    from src.dstv_nc1 import CODE_BY_FAMILY

    assert CODE_BY_FAMILY["UNP"] == "U"
    assert _read(cat, "UNP240").dstv_code == "U"


@pytest.mark.parametrize("designation,mass", [
    ("UNP80", 8.64), ("UNP140", 16.0), ("UNP220", 29.4),
    ("UNP240", 33.2), ("UNP300", 46.2), ("UNP400", 71.8),
])
def test_the_range_is_the_standards(cat, designation, mass):
    assert _read(cat, designation).mass_per_m == pytest.approx(mass)


@pytest.mark.parametrize("text", ["UNP999", "UNP241", "UNP", "UNP0"])
def test_a_size_the_standard_does_not_roll_is_refused(cat, text):
    """No notation rule here: a channel's name states a depth and nothing
    about its flange, its web or its radii, so the catalogue is the only
    honest source and a size it does not hold stays unresolved."""
    assert not _read(cat, text).resolved


def test_two_channels_one_digit_apart_stay_different(cat):
    a, b = _read(cat, "UNP220"), _read(cat, "UNP240")
    assert a.depth_mm != b.depth_mm
    assert a.mass_per_m != b.mass_per_m


# -- the 2 % is reported, not reconciled -----------------------------------

def test_the_sheets_own_weight_is_two_percent_over_and_stays_that_way(cat):
    """If this ever starts agreeing exactly, somebody has fitted the
    catalogue to the schedule, which is the one thing it must not do."""
    for designation, qty, length_mm, total_kg in (
        ("UNP240", 3, 700.0, 71.1),
        ("UNP220", 6, 700.0, 125.8),
    ):
        printed = total_kg / qty / (length_mm / 1000.0)
        stored = _read(cat, designation).mass_per_m
        assert printed / stored == pytest.approx(1.020, abs=0.002)
        assert stored != pytest.approx(printed, abs=0.2)


# -- the writer ------------------------------------------------------------

def test_a_channel_is_built_as_a_channel():
    import ifcopenshell

    from src.ifc_fmv_writer import FmvWriter

    w = FmvWriter.__new__(FmvWriter)
    w.f = ifcopenshell.file(schema="IFC2X3")
    part = Part(
        part_mark="Pr1909", assembly_mark="K323", part_type="SECONDARY_MEMBER",
        profile=ProfileDef(designation="UNP240", family="UNP",
                           ifc_profile_class="IfcUShapeProfileDef",
                           resolved=True, depth_mm=240.0, width_mm=85.0,
                           web_thickness_mm=9.5, flange_thickness_mm=13.0,
                           fillet_radius_mm=13.0, mass_per_m=33.2),
    )
    prof = w._section_profile(part)
    assert prof.is_a("IfcUShapeProfileDef")
    assert prof.Depth == 240.0 and prof.FlangeWidth == 85.0
    assert prof.WebThickness == 9.5 and prof.FlangeThickness == 13.0
    assert prof.FilletRadius == 13.0
    # The flange taper is a rolling detail the schedule never states and
    # nothing downstream measures. Writing a slope would change the area
    # without changing the mass that is checked against it.
    assert prof.FlangeSlope is None


def test_every_family_the_dispatch_knows_the_gate_knows_too():
    """Each of the three times a family reached the I-section writer by
    accident, it was because two lists had drifted apart. One list each."""
    from src.ifc_fmv_writer import (ANGLE_FAMILIES, CHANNEL_FAMILIES,
                                    HOLLOW_FAMILIES)

    src = __import__("pathlib").Path(
        __file__).resolve().parent.parent / "src" / "ifc_fmv_writer.py"
    text = src.read_text(encoding="utf-8")
    for name in ("ANGLE_FAMILIES", "CHANNEL_FAMILIES", "HOLLOW_FAMILIES"):
        assert text.count(name) == 3        # defined once, read twice
    assert not set(ANGLE_FAMILIES) & set(CHANNEL_FAMILIES)
    assert not set(HOLLOW_FAMILIES) & set(CHANNEL_FAMILIES)


def test_a_channel_has_enough_section_to_be_extruded():
    from src.ifc_fmv_writer import FmvWriter

    w = FmvWriter.__new__(FmvWriter)
    ok = Part(part_mark="a", assembly_mark="b", part_type="SECONDARY_MEMBER",
              profile=ProfileDef(designation="UNP240", family="UNP",
                                 resolved=True, depth_mm=240.0, width_mm=85.0,
                                 web_thickness_mm=9.5, flange_thickness_mm=13.0))
    bare = Part(part_mark="a", assembly_mark="b", part_type="SECONDARY_MEMBER",
                profile=ProfileDef(designation="UNP240", family="UNP",
                                   resolved=True, depth_mm=240.0, width_mm=85.0))
    assert w._has_section_dimensions(ok)
    assert not w._has_section_dimensions(bare)
