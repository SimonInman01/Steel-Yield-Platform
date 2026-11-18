"""Stage 5/6 - dimensional semantics, note scoping and conflict resolution."""

from __future__ import annotations

import pytest

from src.conflict_engine import (
    parse_scoped_note_grades,
    part_material_scope,
    reconcile_assembly_length,
    resolve_by_authority,
)
from src.fabrication_schema import Assembly, Part, ProfileDef, Resolution, SourceEvidence

from .conftest import B50_PDF

pytestmark_pdf = pytest.mark.skipif(not B50_PDF.is_file(), reason="B50 reference PDF not available")


# -- pure unit tests (no PDF needed) ---------------------------------------

def test_authority_resolves_schedule_over_general_note():
    c = resolve_by_authority(
        "C1", "F76|material_grade", "note vs schedule",
        [
            {"authority": "GENERAL_NOTE", "value": "S235JR", "source": "note"},
            {"authority": "SCHEDULE", "value": "S275", "source": "schedule"},
        ],
    )
    assert c.resolution is Resolution.RESOLVED_BY_RULE
    assert c.resolved_value == "S275"
    assert c.blocks_nc is False


def test_equal_authority_is_never_auto_resolved():
    c = resolve_by_authority(
        "C2", "F76|length", "two explicit details disagree",
        [
            {"authority": "PART_DETAIL_EXPLICIT", "value": 210, "source": "detail A"},
            {"authority": "PART_DETAIL_EXPLICIT", "value": 212, "source": "detail B"},
        ],
    )
    assert c.resolution is Resolution.REQUIRES_REVIEW
    assert c.resolved_value is None
    assert c.blocks_nc is True


def test_note_scoping_binds_hollow_grades_to_hollow_sections_only():
    notes = [
        "Materiaalsoorten en kwaliteiten: Platen en profielen S235JR volgens "
        "NEN-EN 10025-2, buis en kokerprofielen: S355J2H",
        "volgens NEN-EN 10210-1 (warmvervaardigd) S275J0H volgens NEN-EN 10219-1",
    ]
    got = {g: s for g, s, _n in parse_scoped_note_grades(notes)}
    assert got["S235JR"] == "OPEN"
    assert got["S355J2H"] == "HOLLOW"
    # Continuation line carries the hollow scope forward.
    assert got["S275J0H"] == "HOLLOW"


def test_compound_word_does_not_leak_open_scope():
    """'kokerprofielen' contains 'profielen' - it must stay HOLLOW."""
    got = parse_scoped_note_grades(["kokerprofielen S355J2H"])
    assert got == [("S355J2H", "HOLLOW", "kokerprofielen S355J2H")]


def test_part_material_scope():
    assert part_material_scope(ProfileDef(designation="IPE200", family="IPE")) == "OPEN"
    assert part_material_scope(ProfileDef(designation="PLT10*150", family="PLT")) == "OPEN"
    assert part_material_scope(ProfileDef(designation="RHS100", family="RHS")) == "HOLLOW"
    assert part_material_scope(None) is None


def _assembly(member_len: float, envelope: float, plate_t: float | None = 10.0, qty: int = 2):
    main = Part(part_mark="B50", assembly_mark="B50", part_type="MAIN_MEMBER",
                manufacturing_length_mm=member_len)
    parts = [main]
    if plate_t is not None:
        parts.append(Part(part_mark="F76", assembly_mark="B50", part_type="PLATE",
                          thickness_mm=plate_t, quantity_per_assembly=qty))
    return Assembly(assembly_mark="B50", overall_length_mm=envelope, parts=parts)


def test_length_reconciliation_is_not_a_conflict():
    """2911 and 2931 are different measurements. Reconcile, never average."""
    conflict, msgs = reconcile_assembly_length(_assembly(2911.0, 2931.0))
    assert conflict is None
    assert any("2911" in m and "2931" in m for m in msgs)
    assert any("never averaged" in m for m in msgs)


def test_length_residual_raises_review():
    conflict, _msgs = reconcile_assembly_length(_assembly(2911.0, 2950.0))
    assert conflict is not None
    assert conflict.resolution is Resolution.REQUIRES_REVIEW
    assert conflict.blocks_nc is True
    # The residual is reported, and no averaged value is invented.
    assert conflict.resolved_value is None


def test_length_chain_without_end_plates_flags():
    conflict, _ = reconcile_assembly_length(_assembly(2911.0, 2931.0, plate_t=None))
    assert conflict is not None


def test_only_end_plates_extend_the_envelope():
    """An assembly full of cleats must not have every plate summed into the
    envelope: B35 has 14 plates but only two 10 mm ones sit on the ends."""
    main = Part(part_mark="B35", assembly_mark="B35", part_type="MAIN_MEMBER",
                manufacturing_length_mm=11570.0)
    parts = [
        main,
        Part(part_mark="F13", assembly_mark="B35", part_type="PLATE",
             thickness_mm=10.0, quantity_per_assembly=4),
        Part(part_mark="F46", assembly_mark="B35", part_type="PLATE",
             thickness_mm=10.0, quantity_per_assembly=7),
        Part(part_mark="F47", assembly_mark="B35", part_type="PLATE",
             thickness_mm=10.0, quantity_per_assembly=2),
    ]
    asm = Assembly(assembly_mark="B35", overall_length_mm=11590.0, parts=parts)
    conflict, msgs = reconcile_assembly_length(asm)
    assert conflict is None                       # 11570 + 2 x 10 = 11590
    assert any("11590" in m for m in msgs)


# -- mixed end plates -----------------------------------------------------
#
# The two ends need not carry the same plate. Searching one mark at a time
# resolved only the equal-thickness assemblies and left every mixed pair open:
# seventeen of the thirty-two length conflicts on the MERK set.


def _mixed(member, envelope, thicknesses):
    """An assembly whose plates are the given thicknesses, one mark each."""
    main = Part(part_mark="M", assembly_mark="A", part_type="MAIN_MEMBER",
                manufacturing_length_mm=member)
    parts = [main] + [
        Part(part_mark=f"F{i}", assembly_mark="A", part_type="PLATE",
             thickness_mm=t, quantity_per_assembly=1)
        for i, t in enumerate(thicknesses)
    ]
    return Assembly(assembly_mark="A", overall_length_mm=envelope, parts=parts)


def test_two_different_end_plates_reconcile():
    """B24: a 10 mm plate at one end, an 8 mm at the other."""
    conflict, msgs = reconcile_assembly_length(_mixed(4819.0, 4837.0, [10.0, 8.0]))
    assert conflict is None
    assert any("4837" in m for m in msgs)


def test_base_plate_under_a_thinner_cap_reconciles():
    """C13: a 20 mm base plate and a 12 mm cap = 32 mm."""
    conflict, _ = reconcile_assembly_length(_mixed(6668.0, 6700.0, [20.0, 12.0, 10.0]))
    assert conflict is None


def test_a_mixed_pair_that_does_not_close_still_blocks():
    """Widening the search must not turn it into a search for any excuse."""
    conflict, _ = reconcile_assembly_length(_mixed(5785.0, 5817.0, [20.0, 10.0, 15.0]))
    assert conflict is not None
    assert conflict.resolution is Resolution.REQUIRES_REVIEW
    assert conflict.blocks_nc is True


def test_one_millimetre_against_two_ten_millimetre_plates_reconciles():
    """B8, B10 and B12: 19 mm of residual against two 10 mm plates.

    A plate thickness is a stock size and is exact. The residual is the
    difference of two lengths, each printed rounded to the millimetre, so it can
    sit a millimetre off a reading that is nonetheless right. Blocking three
    sheets on that sent a detailer looking for a part that was never missing.
    """
    conflict, msgs = reconcile_assembly_length(_mixed(6099.0, 6118.0, [10.0, 10.0, 10.0]))
    assert conflict is None
    assert "Length reconciliation PASS" in msgs[0]
    assert "printed rounded" in msgs[0]          # and it says it was not exact


def test_the_rounding_allowance_does_not_stretch_to_a_second_millimetre():
    """Two 10 mm plates explain 19, 20 and 21. They do not explain 18 or 22 -
    that is a different part, not a rounding."""
    assert reconcile_assembly_length(_mixed(6099.0, 6117.0, [10.0, 10.0]))[0] is not None
    assert reconcile_assembly_length(_mixed(6099.0, 6121.0, [10.0, 10.0]))[0] is not None


def test_a_near_miss_beyond_the_rounding_still_says_how_far_off_it_is():
    """SP8's family: far enough out to be a real question, and the message has
    to name the closest reading - 'no plate accounts for it' is not help."""
    conflict, _ = reconcile_assembly_length(_mixed(6099.0, 6122.0, [10.0, 10.0, 10.0]))
    assert conflict is not None
    assert "3 mm short of the residual" in conflict.description
    assert "drawing question" in conflict.description


def test_a_shortfall_reads_the_other_way_round():
    """C11: 32 mm against a 20 and a 10, so the plates fall 2 mm short."""
    conflict, _ = reconcile_assembly_length(_mixed(5785.0, 5817.0, [20.0, 10.0]))
    assert conflict is not None
    assert "2 mm short of the residual" in conflict.description


def test_a_residual_nothing_is_near_gets_no_invented_note():
    """SP8: 185 mm against 10 mm plates. Naming a closest reading there would
    be noise, not help."""
    conflict, _ = reconcile_assembly_length(_mixed(110.0, 295.0, [10.0, 10.0]))
    assert conflict is not None
    assert "closest end-plate reading" not in conflict.description


# -- drawing-backed -------------------------------------------------------

@pytestmark_pdf
def test_b50_material_conflict_resolved_to_schedule(b50):
    mats = [c for c in b50.project.conflicts if "material_grade" in c.semantic_key]
    assert len(mats) == 2                      # one per part, S235JR note vs S275 schedule
    for c in mats:
        assert c.resolution is Resolution.RESOLVED_BY_RULE
        assert c.resolved_value == "S275"
        assert c.blocks_nc is False


@pytestmark_pdf
def test_b50_hollow_grades_not_applied_to_i_section(b50):
    text = " ".join(c.description for c in b50.project.conflicts)
    assert "S355J2H" not in text
    assert "S275J0H" not in text


@pytestmark_pdf
def test_b50_length_reconciles(b50):
    assert not any("length_reconciliation" in c.semantic_key for c in b50.project.conflicts)
    assert any("2931" in m for m in b50.assembly.validation_messages)


@pytestmark_pdf
def test_explicit_dimensions_captured(b50):
    values = {d.value_mm for d in b50.project.dimensions}
    for expected in (10, 22, 35, 45, 80, 95, 105, 155, 2911, 2931):
        assert expected in values, f"missing drawing dimension {expected}"


# -- readings that cannot be true -----------------------------------------
#
# The parts-list banner reads "Merk: B21   lengte (mm): 5653". Both values are
# paired to their key by proximity, and where the cutting list sits directly
# under the banner the pairing can take a value out of a row instead. B21
# shipped a model marked SP2 with an overall length of 79 mm, and B26 one marked
# SP4 - then argued with itself about a negative residual as though the detailer
# had asked it a question.

def test_the_negative_residual_never_reaches_the_reviewer():
    """A residual of -5536 mm is not a detailing question, and putting it in
    front of somebody as one wastes the only expensive thing here."""
    main = Part(part_mark="B21", assembly_mark="B21", part_type="MAIN_MEMBER",
                manufacturing_length_mm=5615.0)
    asm = Assembly(assembly_mark="B21", overall_length_mm=None, parts=[main])
    conflict, _msgs = reconcile_assembly_length(asm)
    assert conflict is None          # no overall length: nothing to reconcile


def test_a_refused_length_leaves_nothing_to_argue_about():
    """Once the misread value is dropped the length check has no two numbers to
    compare, which is the honest state - not a conflict with a nonsense answer."""
    main = Part(part_mark="SP6", assembly_mark="SP6", part_type="MAIN_MEMBER",
                manufacturing_length_mm=279.0)
    asm = Assembly(assembly_mark="SP6", overall_length_mm=None, parts=[main])
    assert reconcile_assembly_length(asm)[0] is None


# -- drawing-backed -------------------------------------------------------

_B21 = B50_PDF.parent / "Merk B21 - MERK.pdf"


@pytest.mark.skipif(not _B21.is_file(), reason="B21 reference PDF not available")
def test_b21_refuses_the_banner_values_it_cannot_have_read():
    """Its banner gave an overall length of 79 mm against a 5615 mm member, and
    a mark of SP2 against a drawing field reading [B.21]. Both are refused and
    said out loud; neither reaches the model as a fact."""
    from src.pipeline import run

    project, _diag = run(_B21)
    blockers = " | ".join(project.blockers)
    assert "ASSEMBLY_LENGTH_MISREAD" in blockers
    assert "ASSEMBLY_MARK_DISAGREES" in blockers

    asm = project.sheets[0].assemblies[0]
    assert asm.overall_length_mm is None          # not carried
    assert asm.assembly_mark.endswith("?")        # not trusted
    assert not [c for c in project.conflicts
                if "length_reconciliation" in c.semantic_key]


# -- the breakdown the sheet prints ---------------------------------------
#
# Inferring the breakdown from the schedule asks which plates *could* account
# for the excess, and answers with every subset that adds up. The sheet usually
# states it: B13 prints 10 | 5795 | 10 under an assembly length of 5815, and the
# whole C family prints 20 | 5785 | 12 under 5817 - which no subset of that
# schedule reproduces, because the 12 mm part is not in it.

class _Text:
    def __init__(self, text, cx=0.0, cy=1000.0, vertical=False):
        self.text, self.cx, self.cy, self.vertical = str(text), cx, cy, vertical


def _chain(*values, cy=1000.0):
    return [_Text(v, cx=100.0 + i * 80.0, cy=cy) for i, v in enumerate(values)]


def test_the_printed_breakdown_resolves_what_the_schedule_cannot():
    """C1, C3, C6, C8, C11 and C12. The 12 mm end is not a part on the sheet, so
    no pairing of the scheduled plates ever reaches 32 mm."""
    conflict, msgs = reconcile_assembly_length(
        _mixed(5785.0, 5817.0, [20.0, 10.0, 15.0]), _chain(20, 5785, 12))
    assert conflict is None
    assert "printed on the sheet as 20 mm + 12 mm (one at each end)" in msgs[0]


def test_the_printed_breakdown_is_tried_before_the_schedule():
    """Both routes would pass here. The printed one is the evidence; the
    schedule route only offers thicknesses to choose among."""
    conflict, msgs = reconcile_assembly_length(
        _mixed(5795.0, 5815.0, [10.0, 10.0]), _chain(10, 5795, 10))
    assert conflict is None
    assert "printed on the sheet" in msgs[0]


def test_a_chain_without_the_member_in_it_is_not_a_breakdown():
    """A row of numerals that happens to close on the assembly length says
    nothing about where the extra material is."""
    conflict, _ = reconcile_assembly_length(
        _mixed(5785.0, 5817.0, [15.0]), _chain(2000, 1817, 2000))
    assert conflict is not None


def test_a_chain_with_more_than_two_ends_is_not_a_breakdown():
    """A member has two ends. Four segments is some other chain."""
    conflict, _ = reconcile_assembly_length(
        _mixed(5785.0, 5817.0, [15.0]), _chain(10, 10, 5785, 12))
    assert conflict is not None


def test_no_printed_chain_falls_back_to_the_schedule():
    conflict, msgs = reconcile_assembly_length(_mixed(4819.0, 4837.0, [10.0, 8.0]), [])
    assert conflict is None
    assert "accounted for by" in msgs[0]


def test_one_reading_is_reported_once_however_many_marks_carry_it():
    """B8 has seven plate marks, every one of them 10 mm. Naming each pairing
    printed twenty-two readings of a single physical fact."""
    conflict, msgs = reconcile_assembly_length(
        _mixed(6099.0, 6118.0, [10.0] * 7), [])
    assert conflict is None
    assert "a 10 mm plate at each end" in msgs[0]
    assert msgs[0].count("one at each end") == 0
    assert "which two are the end plates is not decided here" in msgs[0]


def test_a_plate_at_one_end_only_prints_two_segments():
    """SP8: an assembly built from plates alone, 288 | 7 under a length of 295.
    Two numerals are not enough to trust as a hole chain and are enough here,
    because one of them has to be the member's own length."""
    conflict, msgs = reconcile_assembly_length(
        _mixed(288.0, 295.0, [10.0, 10.0]), _chain(288, 7))
    assert conflict is None
    assert "printed on the sheet as 7 mm (at one end)" in msgs[0]


def test_two_numerals_that_do_not_include_the_member_say_nothing():
    conflict, _ = reconcile_assembly_length(
        _mixed(288.0, 295.0, [10.0]), _chain(150, 145))
    assert conflict is not None
