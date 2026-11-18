"""Where on the page a datum is drawn.

A reviewer cannot point at a dimension tick on an IFC, because the tick is not
in one - it is on the sheet. So a model that records only *what* a value is
cannot support being taught *how* it was read, and every teaching action the
fabricator asked for - identify the tick, the assembly mark, the part mark, a
solid hole, a hidden hole, the material - needs the ink as well as the number.

These tests pin the coordinate to the thing it proves: a hole's ink is the
circle it was read from, not its strip, its chain or its label.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pymupdf = pytest.importorskip("pymupdf")

from src.eltel_sheet import build  # noqa: E402


def _eltel():
    from src.drawings import find
    hit = find("00007662")
    if hit is None:
        pytest.skip("ELTEL reference PDF not available")
    return pymupdf.open(hit)[0]


@pytest.fixture(scope="module")
def sheet():
    return build(_eltel(), "00007662")[0]


def test_every_hole_says_where_its_circle_is_drawn(sheet):
    holes = [h for p in sheet.parts for h in p.features.holes]
    assert holes
    assert all(h.evidence.ink is not None for h in holes)


def test_the_ink_is_a_box_on_the_page(sheet):
    for p in sheet.parts:
        for h in p.features.holes:
            x0, y0, x1, y1 = h.evidence.ink
            assert x1 > x0 and y1 > y0


def test_the_box_is_the_size_of_the_hole_not_of_its_strip(sheet):
    """A hole's proof is its own circle. Handed the strip instead, a reviewer
    asked to confirm one hole is shown forty."""
    for p in sheet.parts:
        for h in p.features.holes:
            x0, _y0, x1, _y1 = h.evidence.ink
            assert x1 - x0 < 40.0


def test_a_part_says_where_its_label_is_drawn(sheet):
    assert all(p.evidence.ink is not None for p in sheet.parts)


def test_two_holes_on_one_part_point_at_different_ink(sheet):
    """Ink copied from the part down onto each of its features looks populated
    and is useless - every hole would highlight the same place."""
    part = next(p for p in sheet.parts if len(p.features.holes) > 3)
    boxes = {h.evidence.ink for h in part.features.holes}
    assert len(boxes) == len(part.features.holes)


def test_the_ink_of_a_hole_sits_inside_the_page(sheet):
    page = _eltel()
    for p in sheet.parts:
        for h in p.features.holes:
            x0, y0, x1, y1 = h.evidence.ink
            assert 0 <= x0 and 0 <= y0
            assert x1 <= page.rect.x1 + 1 and y1 <= page.rect.y1 + 1


def test_the_ink_lands_on_a_circle_that_is_actually_drawn(sheet):
    """The box being the right size and inside the page is not the same as it
    being in the right place - a uniform offset passes both. This is the check
    that fails if the coordinate is off: the centre of the box must coincide
    with the centre of a circle the extractor found."""
    from src.pdf_vector import extract
    circles = extract(_eltel()).circles
    centres = {(round(c.cx, 1), round(c.cy, 1)) for c in circles}

    checked = 0
    for p in sheet.parts:
        for h in p.features.holes:
            x0, y0, x1, y1 = h.evidence.ink
            cx, cy = round((x0 + x1) / 2, 1), round((y0 + y1) / 2, 1)
            assert any(abs(cx - a) <= 0.2 and abs(cy - b) <= 0.2
                       for a, b in centres), \
                f"{p.part_mark} {h.feature_id} ink centre {cx},{cy} is not a circle"
            checked += 1
    assert checked > 100
