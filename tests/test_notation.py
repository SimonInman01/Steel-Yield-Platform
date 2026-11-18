"""The vocabulary a sheet is written in.

Every fabricator writes the same facts with different words. Confirmed by the
fabricator on the Polish sheets: **BL is a plate** and **Poz is their piece
mark**. Neither is a detailing difference - it is spelling - so it belongs in a
file that can be extended per issuer, not in the reader.

The danger is a vocabulary quietly widened until something matches. A profile
must add words without losing what it inherits, and must not claim a sheet it
has no evidence for: scored on the merged vocabulary rather than its own
additions, the Polish profile claimed a Dutch sheet with a score of thirteen.
"""

from __future__ import annotations

import pytest

from src.notation import DEFAULT, Notation, available, detect, load, use


class _Text:
    def __init__(self, text):
        self.text = text


def _sheet(*words):
    return [_Text(w) for w in words]


# -- loading and inheriting -----------------------------------------------

def test_the_default_profile_exists_and_names_the_dutch_sheets():
    d = load(DEFAULT)
    assert "PLT" in d.plate_prefixes
    assert d.view_kind("Bovenaanzicht") == "TOP"
    assert d.column_of("Merk") == "pos"


def test_a_profile_adds_words_without_losing_the_ones_it_inherits():
    """A Polish sheet is not a different kind of drawing for being Polish."""
    e = load("eltel_pl")
    assert "BL" in e.plate_prefixes                  # its own
    assert "PLT" in e.plate_prefixes                 # still the default's
    assert e.column_of("Poz") == "pos"               # its own
    assert e.column_of("Merk") == "pos"              # still the default's
    assert e.view_kind("Widok") == "FRONT"
    assert e.view_kind("Bovenaanzicht") == "TOP"


def test_a_profile_keeps_its_own_description():
    assert "Polish" in load("eltel_pl").description
    assert "Polish" not in load(DEFAULT).description


def test_an_unknown_profile_is_refused():
    with pytest.raises(ValueError, match="no notation profile"):
        load("no_such_issuer")


def test_every_profile_on_disk_loads():
    for name in available():
        assert load(name).name == name


# -- reading the notation -------------------------------------------------

@pytest.mark.parametrize("designation,thickness,width", [
    ("PLT10*150", "10", "150"),
    ("BL20*180", "20", "180"),
    ("BL8•100", "8", "100"),          # this issuer's bullet separator
])
def test_the_polish_profile_reads_a_plate(designation, thickness, width):
    m = load("eltel_pl").plate_pattern.match(designation)
    assert m, designation
    assert (m.group("t"), m.group("w")) == (thickness, width)


def test_the_default_profile_does_not_know_bl():
    """Widening the default instead of adding a profile would make BL a plate on
    every sheet, including one where some other issuer uses it for something
    else."""
    assert load(DEFAULT).plate_pattern.match("BL20*180") is None


def test_a_total_row_is_recognised_in_either_language():
    assert load("eltel_pl").is_total_row("Razem")
    assert load("eltel_pl").is_total_row("Totaal per merk")


# -- choosing one ---------------------------------------------------------

def test_a_polish_sheet_is_detected_from_its_own_words():
    chosen, how = detect(_sheet("Poz.", "BL20*180", "Widok", "Przekroj", "Razem"))
    assert chosen.name == "eltel_pl"
    assert how["basis"] == "DETECTED"


def test_a_dutch_sheet_stays_on_the_default():
    """Scored on the merged vocabulary, the Polish profile claimed B50 with a
    score of thirteen - every Dutch word it had inherited."""
    chosen, how = detect(_sheet("Merk", "Profiel", "Aantal", "Bovenaanzicht",
                                "PLT10*150", "Totaal per merk"))
    assert chosen.name == DEFAULT
    assert how["scores"]["eltel_pl"] == 0


def test_a_sheet_with_nothing_recognisable_falls_to_the_default_and_says_so():
    chosen, how = detect(_sheet("1234", "5678"))
    assert chosen.name == DEFAULT
    assert how["basis"] == "DEFAULT"


def test_a_stated_profile_is_used_without_arguing():
    chosen, how = detect(_sheet("Merk", "Profiel"), prefer="eltel_pl")
    assert chosen.name == "eltel_pl"
    assert how["basis"] == "STATED"


def test_one_word_is_not_enough_to_claim_a_sheet():
    """`material` is Polish and nearly Dutch. One near-miss must not hand the
    whole sheet to another issuer's vocabulary."""
    chosen, _how = detect(_sheet("Material"))
    assert chosen.name == DEFAULT


# -- the profile in force -------------------------------------------------

def test_the_profile_in_force_can_be_set_and_reset():
    try:
        assert use("eltel_pl").name == "eltel_pl"
        from src.notation import active
        assert active().column_of("Poz") == "pos"
        assert use(None).name == DEFAULT
        assert active().column_of("Poz") is None
    finally:
        use(DEFAULT)


def test_a_notation_object_can_be_put_in_force_directly():
    try:
        n = load("eltel_pl")
        assert use(n) is n
    finally:
        use(DEFAULT)


# -- confirmed once, then inherited ---------------------------------------
#
# A word nobody recognised is a question, not a failure. Answered once it is
# stored, and the next run reads the sheet with it - which is the whole point:
# a reader should learn an issuer's spelling rather than be rewritten for it.

def test_a_confirmed_word_extends_the_profile():
    from src.notation import extend

    n = extend(load(DEFAULT), {"column": {"ilosc": "qty"},
                               "plate_prefix": {"bl": "plate"},
                               "view": {"widok": "FRONT"}})
    assert n.column_of("Ilosc") == "qty"
    assert n.plate_pattern.match("BL20*180")
    assert n.view_kind("Widok") == "FRONT"


def test_extending_keeps_everything_the_profile_already_knew():
    from src.notation import extend

    n = extend(load(DEFAULT), {"column": {"ilosc": "qty"}})
    assert n.column_of("Aantal") == "qty"        # the Dutch spelling survives
    assert n.plate_pattern.match("PLT10*150")


def test_extending_with_nothing_changes_nothing():
    from src.notation import extend

    base = load(DEFAULT)
    assert extend(base, {}) is base
    assert extend(base, {"column": {}}) is base


def test_the_extended_profile_says_it_was_extended():
    """A vocabulary a person widened is not the one shipped, and the evidence
    has to be able to tell them apart."""
    from src.notation import extend

    n = extend(load(DEFAULT), {"column": {"ilosc": "qty"}})
    assert "reviewer" in n.sources
    assert n.name.endswith("+reviewed")


# -- asking ---------------------------------------------------------------

class _Schedule:
    def __init__(self, near_miss=None):
        self.near_miss = near_miss or {}


def test_an_unrecognised_heading_becomes_a_question():
    from src.notation import questions_from

    qs = questions_from(_Schedule({
        "recognised": {"pos": "Poz"},
        "unrecognised": ["Ilosc", "Dlugosc"],
        "why": "a header needs three known column names; this row had 1",
    }))
    assert {q["key"] for q in qs} == {"column:Ilosc", "column:Dlugosc"}
    assert all("qty" in [o["value"] for o in q["options"]] for q in qs)


def test_a_sheet_whose_schedule_was_found_asks_nothing():
    """Only worth asking where not knowing it cost something."""
    from src.notation import questions_from

    assert questions_from(_Schedule()) == []


def test_a_bare_number_is_not_a_word_to_ask_about():
    from src.notation import questions_from

    qs = questions_from(_Schedule({"unrecognised": ["1234", "Ilosc"]}))
    assert [q["key"] for q in qs] == ["column:Ilosc"]


# -- one issuer's separator is another's minus sign -----------------------
#
# ELTEL write a plate as BL20*180-209, hyphen between the two figures. Adding
# the hyphen to the shared pattern would make PLT10-150 a plate on every sheet
# in the set, so the separators belong to the profile like the words do.

def test_the_polish_profile_reads_a_hyphenated_plate():
    """Drawing 00007662. BL<t>*<w>-<l> is thickness, width, length - verified
    against the chains printed beside each plate: 1551's 86 + 123 = 209 long by
    160 + 20 = 180 wide, and 578's 50 x5 + 105 + 50 x5 = 605."""
    e = load("eltel_pl")
    for designation, want in (("BL20\u2022180-209", ("20", "180", "209")),
                              ("BL20\u2022178-237", ("20", "178", "237")),
                              ("BL22\u2022200-605", ("22", "200", "605")),
                              ("BL8\u2022100-213", ("8", "100", "213")),
                              ("BL20\u202250-50", ("20", "50", "50"))):
        m = e.plate_pattern.match(designation)
        assert m, designation
        assert (m.group("t"), m.group("w"), m.group("l")) == want


def test_the_hyphen_stays_with_the_issuer_that_uses_it():
    """On a sheet from anyone else a hyphen could be a range or a minus."""
    assert load(DEFAULT).plate_pattern.match("PLT10-150") is None
    assert "-" not in load(DEFAULT).separators


def test_a_profile_inherits_its_parents_separators_when_it_states_none():
    assert load(DEFAULT).separators == Notation.separators
    assert set(Notation.separators) <= set(load("eltel_pl").separators)


def test_extending_a_profile_keeps_its_separators():
    """A reviewer confirming a word must not silently narrow the notation."""
    from src.notation import extend

    n = extend(load("eltel_pl"), {"column": {"ilosc": "qty"}})
    assert n.plate_pattern.match("BL20\u2022180-209")
