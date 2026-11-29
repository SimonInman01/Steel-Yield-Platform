"""A bent plate may not be rotated to satisfy the ordering rule.

Of a flat's three dimensions the smallest is the thickness, the middle the
width and the largest the length. That is a **permission to rotate the part**,
not a measurement: an ordinary flat may be turned so that its larger dimension
becomes its length, and a bent plate may not, because the fold fixes which way
the material is developed.

F4035 is the proof. It is 167.28 long and 200 wide - length shorter than width
- because it is folded. Applying the ordering rule to it turns the part across
its own axis and transposes every hole with it.

Nothing in this corpus says BEND, BENT, WRAP or DEVELOPED in any text the
sheet carries. The only thing that says a plate is folded is the drafting
convention: a dashed line laid across the edge view at the fold.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import regress  # noqa: E402

from src.part_detail import read as read_detail  # noqa: E402


def _pdfs() -> Path:
    found = regress.corpus()
    if found is None:
        pytest.skip("the drawing/NC1 test corpus is not on this machine")
    return found[0]


def _detail(name: str):
    import pymupdf

    path = _pdfs() / name
    if not path.is_file():
        pytest.skip(f"{name} is not in this copy of the corpus")
    return read_detail(pymupdf.open(path)[0])


def test_the_fold_is_read_off_the_edge_view():
    """A dashed line through the whole thickness, where no word says bend."""
    detail = _detail("F4035 - wrap around.pdf")
    assert detail.bent
    assert len(detail.fold_lines_pt) == 2


def test_every_plate_read_as_folded_is_one_the_issuer_named():
    """Independent confirmation: the filenames played no part in finding them.

    Thirteen sheets in this corpus are named "wrap around" by the issuer.
    The fold-line convention finds eleven of them and no other flat, so what
    it finds is the convention and not some other dashed line.

    The two it misses - F4037 and F4048 - are not missed because of the
    fold. Both carry the dashed line and it is detected; their part outline
    never closes into a loop, so the reader refuses the sheet before the
    fold is ever reached. That is an outline-tracing gap, recorded here
    rather than hidden by a looser assertion.
    """
    import pymupdf

    folded, named, unread = set(), set(), set()
    for pdf in sorted(_pdfs().glob("F*.pdf")):
        mark = pdf.stem.split(" -")[0].strip()
        if "wrap around" in pdf.name.lower():
            named.add(mark)
        try:
            detail = read_detail(pymupdf.open(pdf)[0])
        except Exception:                             # noqa: BLE001
            continue
        if detail is None:
            unread.add(mark)
        elif detail.bent:
            folded.add(mark)
    assert named, "no 'wrap around' sheets in this copy of the corpus"
    # No flat is called folded unless the issuer also calls it folded.
    assert not folded - named, f"not named as folded: {sorted(folded - named)}"
    # Every named one is either read and folded, or not read at all.
    assert not named - folded - unread, \
        f"named folded, read, and not detected: {sorted(named - folded - unread)}"
    assert len(folded) >= 11


def test_a_bent_plate_is_never_sized_by_the_ordering_rule():
    """Stated, or unresolved - never rotated.

    Where the sheet states the size the sheet decides. Where it does not,
    there is nothing left to settle which dimension is the length, and
    saying so is the answer. Calling the larger one the length would
    transpose the part and every hole on it.
    """
    import pymupdf

    checked = 0
    for pdf in sorted(_pdfs().glob("*.pdf")):
        try:
            detail = read_detail(pymupdf.open(pdf)[0])
        except Exception:                             # noqa: BLE001
            continue
        if detail is None or not detail.bent:
            continue
        checked += 1
        sized = [n for n in detail.notes if n.startswith("SIZE_")]
        assert len(sized) == 1
        assert sized[0].startswith(("SIZE_STATED", "SIZE_UNRESOLVED_BENT")), \
            f"{pdf.name} was sized by the ordering rule: {sized[0]}"
    assert checked, "no folded sheets found to check"


def test_an_unbent_flat_may_still_be_rotated():
    """The rule narrows the ordering rule; it does not withdraw it."""
    detail = _detail("F1001 - .pdf")
    assert not detail.bent
    assert detail.length_mm > detail.width_mm


def test_the_holes_of_a_folded_plate_land_where_the_drawing_puts_them():
    """The view box was swapped once per hole instead of once per part.

    Swapping inside the loop rebound the box each time, so it flipped back
    and forth and only the first hole on the part came out in the right
    place. The second was sixteen millimetres away - a hole that looks
    perfectly reasonable on screen and is scrap on the floor.
    """
    import pymupdf

    from src.part_detail import build

    assembly, _report = build(
        pymupdf.open(_pdfs() / "F4035 - wrap around.pdf")[0], "F4035")
    holes = sorted((h.x_mm, h.y_mm) for h in assembly.parts[0].features.holes)
    assert len(holes) == 2
    assert holes[0] == pytest.approx((73.0, 124.0), abs=0.2)
    assert holes[1] == pytest.approx((108.9, 75.9), abs=0.2)


def test_a_thickness_no_flat_is_supplied_in_is_refused():
    """The detail reader is handed beam sheets and must not answer.

    Before this it paired two views that were not the part's and returned
    plates 5,739 mm thick and 80 m long. Every hole those readings claimed
    was wrong, and withdrawing them took hole precision from 65% to 85%.
    """
    for name in ("M4021 - Column shaft.pdf", "M4022 - Column shaft.pdf"):
        path = _pdfs() / name
        if not path.is_file():
            continue
        assert _detail(name) is None, f"{name} was read as a flat"
