"""Which numbers on a sheet are marks.

A drawing office's marking is a convention, not a fact of the trade. The
fabricator said so about this one - "This is not a solid rule but one you should
be able to identify and validate" - and then stated it plainly: three digits for
an assembly, four for a part, a part being its assembly with a leading 1.
"Assemblies 552 - parts 1552".

So the convention is stated in ``rules/marks/<issuer>.yaml`` and checked against
the sheet before it is used. These tests hold that line: a convention that does
not hold must be refused, because applied anyway it renames every piece on the
drawing with confident nonsense.
"""

from __future__ import annotations

import pytest

from src.mark_rules import MarkConvention, find_marks, validate


@pytest.fixture
def conv():
    c = MarkConvention.load("eltel_pl")
    if c is None:
        pytest.skip("no mark convention for eltel_pl")
    return c


# -- what the convention says ---------------------------------------------

def test_three_digits_at_mark_size_is_an_assembly(conv):
    assert conv.kind_of("552", 14.2, 31.9) == "ASSEMBLY"


def test_four_digits_at_mark_size_is_a_part(conv):
    assert conv.kind_of("1552", 9.2, 22.8) == "PART"


def test_a_dimension_at_body_size_is_neither(conv):
    """318 three-figure runs on 00007662 against 29 real marks. Digit count
    alone would read every one of them as an assembly."""
    assert conv.kind_of("149", 5.7, 14.0) is None


def test_a_value_set_on_its_side_is_not_a_mark(conv):
    """The sheet sets its vertical dimensions on their side at mark size and
    mark digit count - 200, 230, 330 - and they were read as assemblies until
    the reading direction was tested. Measured: real marks run 2.25-2.47 wide
    for their height, sideways values 0.47, nothing between."""
    assert conv.kind_of("200", 15.2, 7.1) is None


def test_the_stated_relation_names_the_owner(conv):
    assert conv.assembly_of("1552") == "552"


def test_something_that_is_not_a_number_is_not_a_mark(conv):
    assert conv.kind_of("L200", 14.2, 31.9) is None


# -- the convention being checked -----------------------------------------

def _runs(*items):
    """(text, x0, y0, x1, y1) with mark proportions."""
    out = []
    for n, (text, h) in enumerate(items):
        w = h * 2.3
        out.append((text, 100.0, n * 40.0, 100.0 + w, n * 40.0 + h))
    return out


def test_a_convention_that_holds_says_so(conv):
    marks = find_marks(_runs(("552", 14.2), ("1552", 9.2)), conv)
    chk = validate(marks, conv)
    assert chk.holds
    assert chk.assemblies == ["552"] and chk.parts == ["1552"]


def test_a_part_whose_assembly_is_not_on_the_sheet_breaks_it(conv):
    """Either the convention is wrong or the reading is. Both are reasons to
    stop, and neither is a reason to rename anything."""
    marks = find_marks(_runs(("552", 14.2), ("1999", 9.2)), conv)
    chk = validate(marks, conv)
    assert not chk.holds
    assert "1999" in chk.orphans
    assert any("NOT_HERE" in n for n in chk.notes)


def test_one_kind_alone_is_not_enough_to_check_anything(conv):
    chk = validate(find_marks(_runs(("552", 14.2)), conv), conv)
    assert not chk.holds
    assert any("NOT_ENOUGH_MARKS" in n for n in chk.notes)


# -- against the sheet itself ---------------------------------------------

from pathlib import Path  # noqa: E402

pymupdf = pytest.importorskip("pymupdf")


def _eltel():
    from src.drawings import find
    hit = find("00007662")
    if hit is None:
        pytest.skip("ELTEL reference PDF not available")
    return pymupdf.open(hit)[0]


@pytest.fixture(scope="module")
def sheet_check():
    from src.eltel_sheet import _strings, marks_on
    return marks_on(_strings(_eltel()))


def test_the_convention_holds_on_the_drawing_it_was_stated_for(sheet_check):
    _marks, chk = sheet_check
    assert chk.holds, chk.notes


def test_the_assembly_marks_are_an_unbroken_run(sheet_check):
    """551 to 579 with nothing missing and nothing stray. A classifier picking
    up noise does not produce a contiguous sequence."""
    _marks, chk = sheet_check
    found = sorted(int(a) for a in chk.assemblies)
    assert found == list(range(551, 580))


def test_no_dimension_value_is_among_them(sheet_check):
    """200, 230 and 330 are vertical dimensions, and all three were classified
    as assemblies before the reading direction was tested."""
    _marks, chk = sheet_check
    assert not {"200", "230", "330"} & set(chk.assemblies)
