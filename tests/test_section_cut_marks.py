"""Reading a cutting mark: which line it is, which row reads it, what it cuts.

Three separate faults, all of which left a part sitting on the assembly origin
while the sheet said plainly where it was.

**The arrowhead is not the cutting line.** Both are drawn in the same ink, both
are short vertical strokes just clear of the member, and the arrowhead is the
*nearer* of the two to the section letter - about 6 pt against 13. Taking the
nearest put C11's D - D twenty points out, which is 52 mm, and it only
survived because a printed dimension happened to fall inside the snap
tolerance. The letter is set level with the line it names, so the letter's own
height picks it out.

**A chain can only speak near its ticks.** C11's first ordinate row runs 3470
straight to 5785 across a shortened span, so a cut at 4800 was read by
measuring 918 mm back from the far tick - across the break. Another row on the
same sheet prints 4615 and 4765 and has a tick 13 pt from that cut.

**Hatching says whether the plane cuts the part.** A section draws what the
plane passes through hatched and what is merely visible beyond it as a plain
outline. C11 hatches F50 in D - D; K352 draws P1321 in B - B as a bare outline
with its holes, and taking B - B's station for it puts the plate 330 mm wrong.

These run against the sheets themselves, and skip where a sheet is not on this
machine - the rule is what is being pinned, and it cannot be pinned on a
drawing nobody has.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

pymupdf = pytest.importorskip("pymupdf")

from src.balloon_placement import (enclosing_box, leader_foot,  # noqa: E402
                                   leader_ink)
from src.pdf_layout import build_layout  # noqa: E402
from src.pdf_vector import extract  # noqa: E402
from src.section_views import (find_section_marks, hatched_at,  # noqa: E402
                               member_band as section_band)

SEARCH = [
    ROOT / "drawings",
    Path(r"C:\TeklaStructuresModels\Reference DIGI-STEEL TEKLA-EXTEND-V11.0 1"
         r"\Reference DIGI-STEEL TEKLA-EXTEND-V11.0\PlotFiles"),
    Path(r"C:\TeklaStructuresModels\VS21-0097 Nieuwbouw Engineering Center"
         r"\VS21-0097 Nieuwbouw Engineering Center\PlotFiles"),
    Path.home() / "OneDrive - Voortman Steel Group" / "Pictures" / "PlotFiles",
]


def sheet(name: str) -> Path:
    for root in SEARCH:
        p = root / name
        if p.is_file():
            return p
    pytest.skip(f"{name} is not on this machine")


def read(name: str):
    page = pymupdf.open(sheet(name))[0]
    idx = extract(page)
    return idx, build_layout(idx)


def elevation_band(idx, layout, scale=0.378275):
    elev = next((v for v in layout.views if v.kind == "FRONT"), None)
    assert elev is not None, "no front elevation on this sheet"
    for depth in (230.0, 240.0, 200.0, 300.0, 160.0, 180.0, 220.0, 260.0):
        band = section_band(idx.lines, elev.bbox, scale, depth)
        if band:
            return elev, band
    pytest.skip("no member band found on this sheet")


def test_the_letter_picks_the_cutting_line_not_the_arrowhead():
    idx, layout = read("Merk C11 - MERK.pdf")
    elev, band = elevation_band(idx, layout)
    marks = {m.letter: m.page_x
             for m in find_section_marks(idx, elev.bbox, band)}
    # The magenta cutting lines C11 draws, read off the sheet.
    assert marks.get("B") == pytest.approx(1620.3, abs=1.0)
    assert marks.get("D") == pytest.approx(2078.9, abs=1.0)
    # The arrowheads sit about 20 pt away and must not be what was taken.
    for letter, arrowhead in (("B", 1600.4), ("D", 2059.1)):
        assert abs(marks[letter] - arrowhead) > 10.0, (
            f"{letter} - {letter} was read off its arrowhead again")


def test_every_letter_on_the_sheet_gets_its_mark():
    """B and C were lost entirely: their cut line is one stroke each side."""
    idx, layout = read("Merk C11 - MERK.pdf")
    elev, band = elevation_band(idx, layout)
    letters = {m.letter for m in find_section_marks(idx, elev.bbox, band)}
    assert {"A", "B", "C", "D"} <= letters


def test_a_cut_is_read_from_a_row_with_a_tick_beside_it():
    """Not from a row whose nearest tick is a shortened span away."""
    from src.ordinate_placement import find_ordinate_chains
    from src.section_views import _chain_for

    idx, layout = read("Merk C11 - MERK.pdf")
    elev, band = elevation_band(idx, layout)
    chains = find_ordinate_chains(idx.lines, idx.texts, 0.378275, 5785.0)
    assert len(chains) > 1, "this sheet draws several ordinate rows"

    row = _chain_for(chains, 2078.9)
    near = min(abs(xt - 2078.9) for _v, xt in row.ticks)
    assert near < 20.0, "the row chosen has no tick near the cut"
    # The first row is the one that cannot speak there.
    far = min(abs(xt - 2078.9) for _v, xt in chains[0].ticks)
    assert far > 300.0 and row is not chains[0]


def test_hatching_tells_a_cut_part_from_one_seen_beyond_it():
    idx, _layout = read("Merk C11 - MERK.pdf")
    ink = leader_ink(idx.lines)

    def hatched(mark: str) -> bool:
        for t in idx.texts:
            if (t.text or "").strip() != mark:
                continue
            box = enclosing_box(t, ink)
            foot = leader_foot(box, ink) if box else None
            if foot is not None and hatched_at(idx.lines, foot):
                return True
        return False

    assert hatched("F50"), "D - D hatches F50: the plane goes through it"
    assert hatched("P16"), "B - B hatches P16: the plane goes through it"


def test_a_bolt_cross_is_not_hatching():
    """K352 draws P1321 beyond the cut, with four oblique strokes beside it."""
    idx, _layout = read("Merk K352 - KOLOM.pdf")
    ink = leader_ink(idx.lines)
    feet = []
    for t in idx.texts:
        if (t.text or "").strip() != "P1321":
            continue
        box = enclosing_box(t, ink)
        foot = leader_foot(box, ink) if box else None
        if foot is not None:
            feet.append(foot)
    assert feet, "P1321 is drawn with a leader on this sheet"
    assert not any(hatched_at(idx.lines, f) for f in feet), (
        "crossed strokes marking holes were counted as hatching")


def test_hatch_needs_three_parallel_strokes():
    """Two is a weld symbol or one bolt cross; the rule asks for three."""
    class L:
        def __init__(self, x0, y0, x1, y1):
            self.x0, self.y0, self.x1, self.y1 = x0, y0, x1, y1

    def hatch(n):
        return [L(100 + 4 * i, 100, 104 + 4 * i, 96) for i in range(n)]

    assert not hatched_at(hatch(2), (102, 98))
    assert hatched_at(hatch(3), (102, 98))
    # A cross at one spot is not hatch, however many times it is drawn.
    cross = [L(100, 100, 104, 96), L(100, 96, 104, 100)] * 3
    assert not hatched_at(cross, (102, 98))
