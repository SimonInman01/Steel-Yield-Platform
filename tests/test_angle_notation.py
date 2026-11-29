"""An equal angle found in the catalogue, and admitted to placement.

Two rules, and they only mean anything together.

**The spelling.** ``L60/10`` is a 60 x 60 angle with a 10 mm leg - the leg is
repeated, not halved, which is what the EN block's own family note says and how
its sections are keyed. Every one of K323's thirty-two angles resolved to
nothing: no family, no dimensions, no mass. A part with no dimensions cannot be
drawn, cannot be placed and cannot be weighed, so they were absent from the
model however well the sheet drew them.

Nothing had to be invented to fix it. The project already carries a sourced RSA
table holding ``L60*60*10`` at 8.69 kg/m with radii of 8.0 and 4.0 - the
drawings simply write that angle ``L60/10`` and the table is keyed
``L60*60*10``, so the lookup never hit. The spelling is expanded and the
catalogue is asked; if the catalogue has not got it, it stays unresolved.

That matters for the rule this sits next to: *the catalogue is trusted, and
widening it must not turn it into a guesser*. Nothing here is derived, so the
trust surface is exactly what it was.

The sheet confirms the entry twice over. K323 prints ``P1496`` at 29 off by
100 mm for 25.5 kg and ``P1497`` at 3 off by 250 mm for 6.6 kg - 8.79 and
8.80 kg/m, against the table's 8.69.

**The admission.** Resolving the section achieves nothing on its own, because
the placement pass looked at plates and nothing else: ``part_type != "PLATE"``
skipped every angle and every channel before their outlines were ever
considered. They were on the sheet the whole time - K323 draws twenty-five of
``P1496`` in the elevation alone.

Ported from the September working copy, which had both and was never merged.
What is deliberately NOT ported is the counting that came with it there: it
wrote sixty parts onto a K324 that has twenty-four, and its own clash check
caught them interpenetrating.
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


# -- the designation states the section ------------------------------------

def test_an_angle_the_drawings_spell_with_a_slash_is_found(cat):
    p = _read(cat, "L60/10")
    assert p.resolved
    assert (p.depth_mm, p.width_mm, p.thickness_mm) == (60.0, 60.0, 10.0)
    # It comes from the UK table, which calls the section RSA. That is the
    # catalogue's own name for it and is reported as found rather than
    # rewritten - but everything downstream has to know it is an angle.
    assert p.family == "RSA"
    assert p.ifc_profile_class == "IfcLShapeProfileDef"
    assert p.dstv_code == "L"


def test_an_angle_is_an_angle_under_either_catalogues_name():
    """Dispatching on "L" alone sent an RSA to the I-section writer, which asks
    a profile for a web thickness an angle has no such thing as. Both names,
    one list, read by the dispatch and the dimension gate alike."""
    from src.ifc_fmv_writer import ANGLE_FAMILIES

    assert set(ANGLE_FAMILIES) == {"L", "RSA"}


def test_the_leg_is_repeated_not_halved(cat):
    """L60/10 is 60 x 60 x 10, not 60 x 10 and not 30 x 30."""
    p = _read(cat, "L60/10")
    assert p.depth_mm == p.width_mm == 60.0


def test_the_catalogue_supplies_what_the_name_does_not(cat):
    """The root radius and the mass are not in the string and are not guessed
    from it - they come from the table, and the lookup that found them is
    recorded so the reading can be traced back to its entry."""
    p = _read(cat, "L60/10")
    assert p.fillet_radius_mm == pytest.approx(8.0)
    assert p.mass_per_m == pytest.approx(8.69)
    assert p.catalogue_id == "EN10056:L60*60*10"


def test_the_drawings_own_spelling_is_what_is_reported(cat):
    """The sheet says L60/10. Rewriting it to L60*60*10 in the model would
    report a designation nobody drew."""
    assert _read(cat, "L60/10").designation == "L60/10"


def test_the_printed_weight_confirms_the_reading():
    """Not a test of the code - a test of the reading the code encodes.

    If this ever fails, the notation has been read wrongly and the two
    schedule rows are the evidence that says so.
    """
    for qty, length_mm, total_kg in ((29, 100.0, 25.5), (3, 250.0, 6.6)):
        per_m = total_kg / qty / (length_mm / 1000.0)
        assert per_m == pytest.approx(8.8, abs=0.05)
    sharp = (60 + 60 - 10) * 10 * 7850 / 1e6          # kg/m, no radii
    assert sharp == pytest.approx(8.63, abs=0.01)


# -- the catalogue is still the catalogue ----------------------------------

def test_an_enumerated_angle_keeps_what_someone_sourced(cat):
    """L70/7 carries a root radius and a mass. The notation rule must not
    shadow it - a derived nothing would replace a sourced something."""
    p = _read(cat, "L70/7")
    assert p.resolved and p.family == "L"
    assert p.fillet_radius_mm == pytest.approx(9.0)
    assert p.mass_per_m == pytest.approx(7.38)


def test_the_other_families_are_untouched(cat):
    """The angle rule expands a spelling and asks the catalogue. It must not
    become a way of reading a section out of any name: a channel states a
    depth and nothing else, so a size the catalogue has not got stays
    unresolved."""
    assert not _read(cat, "UNP999").resolved
    assert _read(cat, "UNP240").family == "UNP"      # by lookup, not by name
    assert _read(cat, "IPE300").mass_per_m is not None


# -- widening the catalogue must not make it a guesser ---------------------

@pytest.mark.parametrize("text", [
    "L1000/99",     # no such angle is rolled
    "L250/36",      # one millimetre past the thickest
    "L15/3",        # smaller than the smallest leg
    "L10/60",       # the numbers the wrong way round
    "L60/60",       # a leg as thick as the angle is wide
])
def test_a_name_that_parses_but_is_not_steel_is_refused(cat, text):
    """No bound is written down here. The catalogue is the bound: a string
    that parses and names no entry resolves to nothing, exactly as before."""
    p = _read(cat, text)
    assert not p.resolved
    assert p.block_reason == "PROFILE_NOT_IN_CATALOGUE"


@pytest.mark.parametrize("text", ["L60", "L60/", "L/10", "LA/B"])
def test_only_the_two_number_spelling_is_read(cat, text):
    """``L60`` states a leg and nothing about its thickness."""
    assert not _read(cat, text).resolved


def test_the_starred_spelling_was_already_read_and_still_is(cat):
    """``L60*60*10`` is the same angle written the long way, and a reader for
    it was already here. The notation rule must not shadow or disturb it -
    this asserts the path that existed, so a later change to either is
    visible rather than silent."""
    p = _read(cat, "L60*60*10")
    assert p.resolved
    assert (p.depth_mm, p.width_mm, p.thickness_mm) == (60.0, 60.0, 10.0)


# -- admitted to placement -------------------------------------------------

def _part(mark, kind, designation=None, **dims):
    prof = ProfileDef(designation=designation or "X", **dims) if dims or designation else None
    return Part(part_mark=mark, assembly_mark="K323", part_type=kind, profile=prof)


def test_a_fitting_is_not_only_a_plate():
    """A column carries cleats, brackets and stubs. Read as plates only, none
    of them was ever looked at."""
    from src.ordinate_placement import _is_fitting

    assert _is_fitting(_part("P1324", "PLATE"))
    assert _is_fitting(_part("P1496", "SECONDARY_MEMBER"))
    # The member is the datum, not a fitting on it, and a row the reader could
    # not type is not admitted on a guess.
    assert not _is_fitting(_part("Pr2136", "MAIN_MEMBER"))
    assert not _is_fitting(_part("?", "UNKNOWN"))


def test_a_fitting_without_its_own_thickness_takes_the_sections():
    """A schedule gives a plate its thickness in the profile string, and an
    angle its thickness only through the resolved section."""
    from src.ordinate_placement import _fitting_dims

    angle = _part("P1496", "SECONDARY_MEMBER", "L60/10",
                  resolved=True, depth_mm=60.0, width_mm=60.0, thickness_mm=10.0)
    angle.manufacturing_length_mm = 100.0
    assert _fitting_dims(angle) == (10.0, 60.0, 100.0)


def test_a_part_of_its_own_states_its_own():
    from src.ordinate_placement import _fitting_dims

    plate = _part("P1324", "PLATE")
    plate.thickness_mm, plate.width_mm = 15.0, 185.0
    plate.manufacturing_length_mm = 219.0
    assert _fitting_dims(plate) == (15.0, 185.0, 219.0)


def test_a_fitting_with_no_section_yields_no_outline_to_look_for():
    """Admitting a fitting is right; inventing a width for it would not be.
    The pass that receives these is expected to skip one with no width."""
    from src.ordinate_placement import _fitting_dims

    stub = _part("Pr9999", "SECONDARY_MEMBER", "UNP999")
    stub.manufacturing_length_mm = 700.0
    t, w, L = _fitting_dims(stub)
    assert (t, w) == (0.0, 0.0)
    assert L == 700.0


def test_a_catalogued_channel_now_has_a_width_to_be_found_by():
    """UNP240 used to resolve to nothing, so there was nothing to match its
    outline against. It is 240 x 700 on K323's elevation, drawn twice."""
    from src.ordinate_placement import _fitting_dims

    stub = _part("Pr1909", "SECONDARY_MEMBER", "UNP240",
                 resolved=True, depth_mm=240.0, width_mm=85.0,
                 web_thickness_mm=9.5, flange_thickness_mm=13.0)
    stub.manufacturing_length_mm = 700.0
    t, w, L = _fitting_dims(stub)
    assert (w, L) == (85.0, 700.0)
    # A channel has no single thickness - the catalogue gives a web and a
    # flange - so the dims helper reports none, and the placement pass is
    # written not to require one.
    assert t == 0.0
