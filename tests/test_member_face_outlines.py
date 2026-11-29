"""A plate standing on the member, and the mark that reaches back to it.

Two faults, both of which left K323's P1308 on the assembly origin although
the sheet draws it in full - 200 x 205 mm, at the column base.

**The member's face closes the outline.** A fitting welded to the top or
bottom of a member is drawn with three sides; the fourth is the member's own
edge, a line running the whole length of the sheet rather than an edge of the
plate. A rectangle finder looking for four edges of one extent cannot see
that.

**A side is one edge even when it is drawn as two.** Something lands on it
partway and splits it - K323's base plate splits P1308's near side - and each
half alone is too short to be the side of anything. Abutting collinear
segments at one x are one edge. (Emphatically not the rule for an ordinate
row, where each junction is a tick and merging destroys the reading.)

**And the balloon belongs to the view its leader lands in.** A box is placed
where it is legible, which can be outside the view it speaks about: K323 sets
P1308's box 33 pt left of where the elevation's own geometry begins, so the
mark was in no view at all and was dropped. Reading the foot instead also
tightens the refusal the module already makes - a mark whose foot lands in a
section, or off every view, was being read against the chain anyway.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

pymupdf = pytest.importorskip("pymupdf")

from src.balloon_placement import (ALONG_THE_MEMBER, balloons_for,  # noqa: E402
                                   leader_ink)
from src.ordinate_placement import (_merged_verticals,  # noqa: E402
                                    member_band,
                                    plates_on_the_member_face)
from src.pdf_layout import build_layout  # noqa: E402
from src.pdf_vector import extract  # noqa: E402

SEARCH = [
    ROOT / "drawings",
    Path(r"C:\TeklaStructuresModels\VS21-0097 Nieuwbouw Engineering Center"
         r"\VS21-0097 Nieuwbouw Engineering Center\PlotFiles"),
    Path(r"C:\TeklaStructuresModels\Reference DIGI-STEEL TEKLA-EXTEND-V11.0 1"
         r"\Reference DIGI-STEEL TEKLA-EXTEND-V11.0\PlotFiles"),
    Path.home() / "OneDrive - Voortman Steel Group" / "Pictures" / "PlotFiles",
]

K323 = "Merk K323 - KOLOM.pdf"
#: K323's elevation, from the pipeline's own solve.
K323_SCALE = 0.16030107712022
K323_DEPTH = 250.0


def sheet(name: str) -> Path:
    for root in SEARCH:
        if (root / name).is_file():
            return root / name
    pytest.skip(f"{name} is not on this machine")


def read(name: str):
    idx = extract(pymupdf.open(sheet(name))[0])
    return idx, build_layout(idx)


class _L:
    """A line stub: the closer only reads these five things off one."""

    _n = 0

    def __init__(self, x0, y0, x1, y1, contour=True):
        _L._n += 1
        self.x0, self.y0, self.x1, self.y1 = x0, y0, x1, y1
        self.is_contour = contour
        self.id = f"l{_L._n}"


def test_the_face_closes_a_three_sided_outline():
    """Top edge and two sides drawn; the member's face is the fourth."""
    band = (100.0, 140.0)
    lines = [
        _L(10.0, 60.0, 50.0, 60.0),          # the far edge
        _L(10.0, 60.0, 10.0, 100.0),         # near side, down to the face
        _L(50.0, 60.0, 50.0, 100.0),         # far side
        _L(-500.0, 100.0, 900.0, 100.0),     # the member's own face
    ]
    got = plates_on_the_member_face(lines, band, (-600.0, 0.0, 1000.0, 300.0))
    assert len(got) == 1
    r = got[0]
    assert (r.x0, r.y0, r.x1, r.y1) == (10.0, 60.0, 50.0, 100.0)


def test_a_side_drawn_as_two_segments_is_one_side():
    band = (100.0, 140.0)
    lines = [
        _L(10.0, 60.0, 50.0, 60.0),
        _L(10.0, 60.0, 10.0, 80.0),          # split by whatever lands here
        _L(10.0, 80.0, 10.0, 300.0),         # ... and carries on past the face
        _L(50.0, 60.0, 50.0, 100.0),
        _L(-500.0, 100.0, 900.0, 100.0),
    ]
    assert len(plates_on_the_member_face(
        lines, band, (-600.0, 0.0, 1000.0, 300.0))) == 1


def test_a_side_that_stops_short_closes_nothing():
    band = (100.0, 140.0)
    lines = [
        _L(10.0, 60.0, 50.0, 60.0),
        _L(10.0, 60.0, 10.0, 80.0),          # stops well clear of the face
        _L(50.0, 60.0, 50.0, 100.0),
        _L(-500.0, 100.0, 900.0, 100.0),
    ]
    assert plates_on_the_member_face(
        lines, band, (-600.0, 0.0, 1000.0, 300.0)) == []


def test_nothing_is_closed_inside_the_member():
    """A line between the two faces is the member's own detail, not a plate."""
    band = (100.0, 140.0)
    lines = [
        _L(10.0, 120.0, 50.0, 120.0),        # inside the band
        _L(10.0, 120.0, 10.0, 100.0),
        _L(50.0, 120.0, 50.0, 100.0),
        _L(-500.0, 100.0, 900.0, 100.0),
    ]
    assert plates_on_the_member_face(
        lines, band, (-600.0, 0.0, 1000.0, 300.0)) == []


def test_merging_joins_only_abutting_runs():
    lines = [_L(10.0, 0.0, 10.0, 20.0), _L(10.0, 20.0, 10.0, 50.0),
             _L(10.0, 200.0, 10.0, 260.0)]
    runs = _merged_verticals(lines, (0.0, -10.0, 100.0, 400.0))
    spans = sorted((round(lo, 1), round(hi, 1)) for _x, lo, hi, _ids in runs)
    assert spans == [(0.0, 50.0), (200.0, 260.0)]


def test_k323_draws_p1308_in_full_at_the_column_base():
    idx, layout = read(K323)
    elev = next(v for v in layout.views if v.kind == "FRONT")
    band = member_band(idx.lines, K323_SCALE, K323_DEPTH, elev.bbox)
    assert band is not None
    found = plates_on_the_member_face(idx.lines, band, elev.bbox)
    sized = [(r.w / K323_SCALE, r.h / K323_SCALE) for r in found]
    assert any(abs(w - 200.0) <= 2.0 and abs(h - 205.0) <= 2.0
               for w, h in sized), (
        "the 200 x 205 outline at the base was not closed by the member face")


def test_a_balloon_belongs_to_the_view_its_leader_lands_in():
    """P1308's box is outside every view; its foot is on the elevation."""
    idx, layout = read(K323)
    ink = leader_ink(idx.lines)
    found = balloons_for(["P1308"], idx.texts, ink, layout.views)
    assert found, "P1308's mark was dropped because its box sits outside"
    b = found[0]
    assert b.view_kind in ALONG_THE_MEMBER
    # The box really is clear of that view, so the text could never have found it.
    view = next(v for v in layout.views if v.kind == b.view_kind)
    assert b.box[0] < view.bbox[0], "this sheet no longer sets the box outside"
    assert view.bbox[0] <= b.foot[0] <= view.bbox[2]
