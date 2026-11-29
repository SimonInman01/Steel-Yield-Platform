"""A part drawn past the edge of the view that draws it.

A view's box is the smallest one round the geometry a label managed to claim,
and the claim is by containment: a stroke outside the box can never get in, so
the box can never grow to hold it. That is fine until a fitting overhangs the
member.

K324 and K352 each hang a pair of L70/7 angles over the end of the column,
3 mm past the end line. The Bovenaanzicht's box stops 0.03 pt short of them.
Every stroke of both angles was thrown out of the stroke pool before anything
could be walked, so the two views that draw the pair apart drew nothing, the
elevation drew them on top of one another and saw one, and one of the two sat
on the assembly origin on both sheets.

``_in_bbox`` has always allowed a finished outline this much slack, for exactly
this reason. Gathering the strokes an outline is *made of* under a tighter rule
than the one the outline itself is accepted under is the fault; one tolerance,
used in both places.

**And an angle is drawn as an angle.** Seen end-on these are not 70 x 70
rectangles but L-shapes - six edges and a 7 mm leg - so no rectangle search can
find them. The walk closes them, and the outline's extent is what is matched.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

pymupdf = pytest.importorskip("pymupdf")

from src.ordinate_placement import (VIEW_BOX_PAD_PT, _padded,  # noqa: E402
                                    plates_drawn_across_an_ink_change)
from src.pdf_layout import build_layout  # noqa: E402
from src.pdf_vector import extract  # noqa: E402

SEARCH = [
    ROOT / "drawings",
    Path(r"C:\TeklaStructuresModels\VS21-0097 Nieuwbouw Engineering Center"
         r"\VS21-0097 Nieuwbouw Engineering Center\PlotFiles"),
    Path.home() / "OneDrive - Voortman Steel Group" / "Pictures" / "PlotFiles",
]

#: Both sheets solve to the same scale, and say so to six figures.
SCALE = 0.267173
#: L70/7 seen end-on: the angle's own cross-section, 70 by 70 over its legs.
ANGLE_MM = 70.0


def sheet(name: str) -> Path:
    for root in SEARCH:
        if (root / name).is_file():
            return root / name
    pytest.skip(f"{name} is not on this machine")


def page(name: str):
    pg = pymupdf.open(sheet(name))[0]
    idx = extract(pg)
    return pg, idx, build_layout(idx)


def box(loop):
    xs = [p[0] for p in loop]
    ys = [p[1] for p in loop]
    return min(xs), min(ys), max(xs), max(ys)


def _angles(drawings, view_bbox):
    """The L70/7 cross-sections this view draws, by their offset in page y."""
    out = []
    for r in plates_drawn_across_an_ink_change(drawings, view_bbox):
        w, h = (r.x1 - r.x0) / SCALE, (r.y1 - r.y0) / SCALE
        if abs(w - ANGLE_MM) <= 1.2 and abs(h - ANGLE_MM) <= 1.2:
            out.append(round((r.y0 + r.y1) / 2.0, 2))
    return sorted(out)


# -- the tolerance --------------------------------------------------------

def test_a_box_is_padded_on_every_side():
    assert _padded((10.0, 20.0, 30.0, 40.0), pad=2.0) == (8.0, 18.0, 32.0, 42.0)


def test_the_default_is_the_one_an_outline_is_accepted_with():
    from src.ordinate_placement import _in_bbox

    class _R:
        x0, y0, x1, y1 = 0.0, 0.0, 10.0, 10.0

    box_ = (VIEW_BOX_PAD_PT, VIEW_BOX_PAD_PT, 100.0, 100.0)
    # A rectangle this far outside the box is accepted, so the strokes it is
    # made of have to be gathered.
    assert _in_bbox(_R(), box_)
    assert _padded(box_)[0] <= _R.x0


# -- the sheets -----------------------------------------------------------

@pytest.mark.parametrize("mark", ["K324", "K352"])
@pytest.mark.parametrize("kind", ["TOP", "BOTTOM"])
def test_both_angles_are_drawn_in_every_counting_view(mark, kind):
    """Two of them, 320 mm apart - which is the only statement on the sheet
    that there are two."""
    pg, _idx, layout = page(f"Merk {mark} - KOLOM.pdf")
    view = next(v for v in layout.views if v.kind == kind)
    found = _angles(pg.get_drawings(), view.bbox)
    assert len(found) == 2, found
    assert abs(abs(found[1] - found[0]) / SCALE - 320.0) <= 1.5


@pytest.mark.parametrize("mark", ["K324", "K352"])
def test_the_box_the_layout_built_stops_short_of_them(mark):
    """The fault, stated. Walked over the box as drawn, the angles are not
    there at all - their strokes were dropped from the pool before the walk
    began, so there was nothing to find and nothing to say so."""
    from src.outline_trace import loops_across_an_ink_change

    pg, _idx, layout = page(f"Merk {mark} - KOLOM.pdf")
    plan = next(v for v in layout.views if v.kind == "TOP")

    def angles(bbox):
        out = []
        for lp in loops_across_an_ink_change(pg.get_drawings(), bbox):
            x0, y0, x1, y1 = box(lp)
            if (abs((x1 - x0) / SCALE - ANGLE_MM) <= 1.2
                    and abs((y1 - y0) / SCALE - ANGLE_MM) <= 1.2
                    and x1 > plan.bbox[2] - 30.0):
                out.append((round(x0, 2), round(y0, 2)))
        return sorted(out)

    assert angles(plan.bbox) == []
    assert len(angles(_padded(plan.bbox))) == 2
    # And only just outside: the overhang is 3 mm of steel, not a view away.
    over = max(x1 for x1 in
               (box(lp)[2] for lp in loops_across_an_ink_change(
                   pg.get_drawings(), _padded(plan.bbox))))
    assert 0 < over - plan.bbox[2] <= VIEW_BOX_PAD_PT
