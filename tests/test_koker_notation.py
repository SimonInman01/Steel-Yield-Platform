"""A square hollow section read from its own designation.

Most section names are labels. ``IPE300`` states a depth and says nothing
about its web, its flange or its root radius, so the catalogue is the only
honest source for it and a profile string that does not resolve there must
not be emitted as a parametric profile.

``KK250/8`` is different in kind. It states 250 across the flats and an 8 mm
wall - **every parameter an IfcRectangleHollowProfileDef requires.** Reading
it is reading the drawing, not guessing at it, which is the same ground the
plate notation already stands on.

What the string does *not* say is the corner radius and the mass per metre.
Both are left unread. The temptation is to compute the mass from sharp
corners, and that is exactly the trap: on VS21-0097 the K323 schedule prints
Pr2136 KK250/8 x 11650 at 701.3 kg - 60.20 kg/m, against 60.79 for the same
section with square corners. A derived weight would be wrong by one percent
and would reconcile against the schedule's own total, hiding itself. An
absent one is reported.

This existed before as ``KW``, enumerated one size at a time. ``KK`` is the
same family under the other Dutch spelling, and enumerating it would mean
sourcing dimensions for sections the drawings already spell out.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from src.fabrication_schema import Part, ProfileDef, SourceEvidence
from src.profile_normalise import Catalogues


@pytest.fixture(scope="module")
def cat():
    return Catalogues()


def _read(cat, text):
    return cat.resolve_profile(text, SourceEvidence())


# -- what the notation states ----------------------------------------------

@pytest.mark.parametrize("text, across, wall", [
    ("KK250/8", 250.0, 8.0),        # K323, K324, K352, K354
    ("KK250/10", 250.0, 10.0),      # K345
    ("kk200/6", 200.0, 6.0),        # case is not meaning
    ("KK 200 / 6", 200.0, 6.0),     # nor is spacing
    ("KK120/6.3", 120.0, 6.3),      # a fractional wall is a real size
])
def test_a_koker_is_square_and_states_its_own_size(cat, text, across, wall):
    p = _read(cat, text)
    assert p.resolved
    assert p.depth_mm == across
    assert p.width_mm == across     # square: one number, both faces
    assert p.thickness_mm == wall


def test_it_is_written_as_a_hollow_section_not_an_i(cat):
    """An I-section writer asks a profile for its web and a koker has none.

    Twelve sheets once lost every part they had to exactly this, the moment
    their profiles started resolving, so the family has to reach the hollow
    writer and not the default one.
    """
    p = _read(cat, "KK250/8")
    assert p.family == "KK"
    assert p.ifc_profile_class == "IfcRectangleHollowProfileDef"
    assert p.dstv_code == "M"       # what a machine reads for a hollow section


# -- what the notation withholds -------------------------------------------

def test_the_corner_radius_is_left_unread(cat):
    assert _read(cat, "KK250/8").fillet_radius_mm is None


def test_the_mass_is_left_unread_rather_than_derived(cat):
    """60.79 kg/m with square corners against 60.20 printed. Don't.

    One percent is small enough to pass a weight reconciliation and large
    enough to be wrong, which is the worst size an error can be.
    """
    assert _read(cat, "KK250/8").mass_per_m is None


def test_the_evidence_says_what_was_read_and_what_was_not(cat):
    note = _read(cat, "KK250/8").evidence.note or ""
    assert "250 x 250" in note
    assert "unread" in note


# -- readings that are not sections ----------------------------------------

@pytest.mark.parametrize("text", [
    "KK100/50",     # two 50 mm walls leave no steel between them
    "KK100/50.0",
    "KK8/250",      # the numbers the wrong way round
])
def test_a_wall_that_cannot_fit_inside_the_face_is_a_misread(cat, text):
    """Not a section with odd proportions - a misread of the digits.

    Letting it through would resolve a profile whose bore is zero or
    negative, and the datum of a whole assembly can hang off this.
    """
    p = _read(cat, text)
    assert not p.resolved
    assert p.block_reason == "PROFILE_NOT_IN_CATALOGUE"


@pytest.mark.parametrize("text", [
    "KK250",            # no wall stated
    "KK250*150/8",      # a rectangular koker states both faces
    "KKA/B",
])
def test_only_the_square_spelling_is_read(cat, text):
    """One number means one face repeated. Two numbers mean two faces, and
    reading the first as both would square a section that is not square."""
    assert not _read(cat, text).resolved


# -- nothing else moved ----------------------------------------------------

def test_the_enumerated_koker_still_comes_from_the_catalogue(cat):
    """KW80/4 carries a radius and a mass because someone sourced them."""
    p = _read(cat, "KW80/4")
    assert p.resolved and p.family == "KW"
    assert p.mass_per_m == pytest.approx(9.41)
    assert p.fillet_radius_mm == pytest.approx(6.0)


@pytest.mark.parametrize("text", ["UNP999", "UNP241"])
def test_a_channel_is_never_read_from_its_name(cat, text):
    """UNP240 is 240 deep and the rest - the flange, the web, the radii - is
    in a standard, not in the name. This is the line the KK rule must not be
    read as crossing, and it still holds now that the channels are
    catalogued: a size the catalogue has not got stays unresolved, because
    there is nothing in the string to read it from.
    """
    assert not _read(cat, text).resolved


def test_a_catalogued_channel_resolves_from_the_catalogue(cat):
    """The sizes that do resolve do so by lookup, never by notation."""
    p = _read(cat, "UNP240")
    assert p.resolved and p.family == "UNP"
    assert p.web_thickness_mm and p.flange_thickness_mm


def test_an_i_section_still_needs_its_catalogue(cat):
    p = _read(cat, "IPE300")
    assert p.resolved and p.mass_per_m is not None


# -- the writer takes it ---------------------------------------------------

def test_a_koker_with_no_radius_writes_a_hollow_profile():
    """Both fillet radii are optional in IFC, so absent is writable."""
    import ifcopenshell

    from src.ifc_fmv_writer import FmvWriter

    w = FmvWriter.__new__(FmvWriter)
    w.f = ifcopenshell.file(schema="IFC2X3")
    part = Part(part_mark="Pr2136", assembly_mark="K323",
                part_type="SECONDARY_MEMBER",
                profile=ProfileDef(designation="KK250/8", family="KK",
                                   ifc_profile_class="IfcRectangleHollowProfileDef",
                                   resolved=True, depth_mm=250.0, width_mm=250.0,
                                   thickness_mm=8.0))
    prof = w._section_profile(part)
    assert prof.is_a("IfcRectangleHollowProfileDef")
    assert prof.XDim == 250.0 and prof.YDim == 250.0
    assert prof.WallThickness == 8.0
    assert prof.OuterFilletRadius is None
    assert prof.InnerFilletRadius is None


# -- and admits it through the gate ---------------------------------------
#
# Writing the profile was only half of it. ``_part_geometry`` asks
# ``_has_section_dimensions`` whether there is enough of a section to extrude,
# and that gate kept its own list of hollow families. The dispatch learned
# ``KK`` when the notation reader did; the gate did not. So K323's column was
# measured correctly, named correctly, asked for a web thickness a box section
# has no such thing as, refused - and written into the IFC as
# ``IFCMEMBER(..., 'KK250/8 / POSITION UNRESOLVED - no geometry written')``.
#
# One list now, read by both.

def _gate(**dims):
    from src.ifc_fmv_writer import FmvWriter
    w = FmvWriter.__new__(FmvWriter)
    part = Part(part_mark="Pr", assembly_mark="A", part_type="MAIN_MEMBER",
                profile=ProfileDef(designation="X", resolved=True, **dims))
    return w._has_section_dimensions(part)


def test_a_koker_read_from_its_notation_is_enough_to_extrude():
    assert _gate(family="KK", depth_mm=250.0, width_mm=250.0, thickness_mm=8.0)


@pytest.mark.parametrize("family", ["KK", "KW", "SHS", "RHS"])
def test_every_hollow_family_is_judged_by_the_same_three_dimensions(family):
    assert _gate(family=family, depth_mm=80.0, width_mm=80.0, thickness_mm=4.0)
    # The wall is wanted as much as the face: the profile writer reads it
    # unconditionally, and a hollow section let through without one reaches
    # float(None) and ends the conversion of the whole drawing.
    assert not _gate(family=family, depth_mm=80.0, width_mm=80.0)


def test_the_two_lists_the_writer_keeps_are_one_list():
    """The drift itself, asserted. A family the dispatch sends to the hollow
    profile writer must be one the gate measures as a hollow section."""
    from src.ifc_fmv_writer import HOLLOW_FAMILIES

    w_src = (Path(__file__).resolve().parent.parent
             / "src" / "ifc_fmv_writer.py").read_text(encoding="utf-8")
    assert w_src.count("HOLLOW_FAMILIES") == 3        # defined once, read twice
    assert set(HOLLOW_FAMILIES) == {"KK", "KW", "SHS", "RHS"}


def test_an_i_section_still_needs_its_web_and_flange():
    assert not _gate(family="IPE", depth_mm=300.0, width_mm=150.0)
    assert _gate(family="IPE", depth_mm=300.0, width_mm=150.0,
                 web_thickness_mm=7.1, flange_thickness_mm=10.7)
