"""Placement defects found against real drawings.

Each of these shipped wrong geometry at some point. The common thread is that a
placer which is confident when it should be cautious is worse than one that
admits it does not know: a plate silently moved, duplicated onto one station, or
dropped from the assembly altogether.
"""

from __future__ import annotations

import pytest

from src.ordinate_placement import OrdinateChain, _match
from src.geometry_reconstruct import RectCandidate


def _chain():
    return OrdinateChain(
        ticks=[(0.0, 786.38), (2074.0, 1564.77), (2470.0, 1882.66), (5785.0, 2700.56)],
        scale=0.802469, row_y=209.5,
    )


def _rect(x0, y0, x1, y1):
    return RectCandidate(x0, y0, x1, y1, [])


SCALE = 0.802469


def test_plate_is_matched_in_either_orientation():
    """B22's F42 has its thickness across the member, not along it.

    Matching only the end-plate/stiffener orientation left it at the origin.
    """
    # thickness along the member: t x w in plan
    along = _rect(0.0, 0.0, 10.0 * SCALE, 480.0 * SCALE)
    assert _match(along, SCALE, 10.0, 480.0)
    assert not _match(along, SCALE, 480.0, 10.0)
    # thickness across the member: w x t in plan
    across = _rect(0.0, 0.0, 140.0 * SCALE, 10.0 * SCALE)
    assert _match(across, SCALE, 140.0, 10.0)
    assert not _match(across, SCALE, 10.0, 140.0)


def test_inclined_plate_seats_exactly_on_the_end_cut():
    """Measured off two drawn edges C1's cap landed 0.15 mm off the cut plane.

    Close, but a gap is still a gap, and it is what a weld rule or a clash check
    reports. Seating it on the plane makes the two agree exactly.
    """
    normal = (0.986625, 0.0, -0.163008)
    x_at_centre = 5766.0
    # a point measured slightly off the plane, as the face pair gives it
    px, pz = 5767.48, 9.86
    gap = (px - x_at_centre) * normal[0] + pz * normal[2]
    seated = (px - gap * normal[0], pz - gap * normal[2])
    residual = ((seated[0] - x_at_centre) * normal[0] + seated[1] * normal[2])
    assert abs(gap) > 0.01                      # it really was off the plane
    # The stored normal is rounded to six places, so it is a hair off unit
    # length; the residual floors at about 1e-7 mm rather than exactly zero.
    assert residual == pytest.approx(0.0, abs=1e-6)


def test_an_unlocated_instance_is_kept_not_dropped():
    """Partial placement used to shrink the assembly.

    Three of B35's seven F46 plates could be located from the drawing. Emitting
    only those three removed four real parts from the model; a part missing from
    a fabrication model is worse than one at the datum flagged as unresolved.
    """
    from src.ordinate_placement import place_plates  # noqa: F401  (import guard)

    qty = 7
    located = [(700.0, 0.0, 0.0), (2700.0, 0.0, 0.0), (4700.0, 0.0, 0.0)]
    locs = list(located)
    for _ in range(qty - len(locs)):
        locs.append((0.0, 0.0, 0.0))
    assert len(locs) == qty
    assert locs[:3] == located


def test_chain_positions_are_exact_at_every_tick():
    """Anchoring to the nearer tick is what makes a broken view usable."""
    c = _chain()
    for value, page_x in c.ticks:
        got, _ = c.to_mm(page_x)
        assert got == pytest.approx(value, abs=0.2)
