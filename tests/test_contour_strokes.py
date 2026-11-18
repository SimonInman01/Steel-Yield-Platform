"""Stroke colour: what is the part, and what only talks about it.

A Tekla sheet draws the part outline in black and every annotation in its own
colour. That is the only thing separating a contour cut from a dimension running
along one - a 105 mm dimension line standing off a flange face, with its 72 mm
extension line back to the member end, draws exactly the L that a cope draws.

These pin the classifier itself. The consequence is tested in test_end_copes.py,
where a blue L at the right depth and length must yield no cope.
"""

from __future__ import annotations

import pytest

from src.pdf_vector import LineObj


def _line(colour):
    return LineObj(id="l", x0=0.0, y0=0.0, x1=10.0, y1=0.0, colour=colour)


def test_black_is_the_part():
    assert _line((0.0, 0.0, 0.0)).is_contour


def test_no_colour_set_is_the_part():
    """A page that sets no stroke colour is drawing in the default, which is
    black. Treating unset as "not contour" loses the outline entirely."""
    assert _line(None).is_contour


@pytest.mark.parametrize("name,colour", [
    ("dimension and extension lines", (0.2, 0.2, 0.6)),
    ("centre and leader lines", (0.0, 0.502, 0.502)),
    ("section arrows and weld symbols", (0.769, 0.0, 0.804)),
    ("hidden detail", (0.439, 0.42, 0.439)),
])
def test_every_annotation_colour_on_the_merk_set_is_not_the_part(name, colour):
    assert not _line(colour).is_contour, name


def test_near_black_still_counts_as_the_part():
    """Printers and exporters nudge black off zero. A contour must not stop
    being one over a hundredth of a channel."""
    assert _line((0.05, 0.05, 0.05)).is_contour


def test_dark_grey_hidden_detail_is_not_the_part():
    """The dashed hidden outline is grey, not black: it is a real edge, but of
    something behind the face being viewed, so it is not this contour."""
    assert not _line((0.3, 0.3, 0.3)).is_contour
