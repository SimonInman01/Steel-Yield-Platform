"""A different end plate at each end of the member.

One mark with a quantity of two is settled by the length chain alone: there is a
plate at each end and they are the same plate. A *different* mark at each end
closes the very same chain - B34 is 10 + 3810 + 10 across F63 and F52 - but the
chain cannot say which is which.

Until this was read, both marks were left at station 0. Neither met the member,
so the weld rules had nothing to weld to and B34 came out of the converter with
no weld on it at all. Five drawings on the MERK set were in that state, C13's
column among them: its 20 mm base plate and 12 mm cap were stacked on each other
at the foot.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from src.pdf_vector import SourceIndex, TextObj
from src.section_views import end_plates_by_section

from .conftest import B34_PDF

TITLE_PT = 32.0                 # section titles and cutting marks are set large


@dataclass
class _Part:
    part_mark: str


@dataclass
class _View:
    label: str
    bbox: tuple
    # What segmentation assigned to this view. A real View carries this, and
    # a section is read from its own text rather than from whatever falls
    # inside its box: the boxes overlap on a dense sheet, and reading one as
    # a rectangle gave K323's E-E six of the elevation's parts on top of its
    # own. The cutting-mark letters on the elevation are deliberately absent
    # here - they are the elevation's ink, not the section's.
    text_ids: list = field(default_factory=list)


@dataclass
class _Layout:
    views: list


def _text(i, s, x, y, size=TITLE_PT):
    return TextObj(id=f"t{i}", text=s, x0=x - 5, y0=y - 5, x1=x + 5, y1=y + 5,
                   size=size, font="f", dir=(1.0, 0.0))


def _sheet(cut_x: dict, tagged: dict, titles: dict):
    """A sheet carrying cutting marks, section titles and part tags.

    ``cut_x`` is {letter: page x of the pair of marks on the elevation},
    ``titles`` is {letter: (x, y) of the "A - A" title}, and ``tagged`` is
    {letter: part mark labelled inside that section view}.
    """
    texts, n = [], 0
    for letter, x in cut_x.items():
        for y in (600.0, 1200.0):            # one above the member, one below
            n += 1
            texts.append(_text(n, letter, x, y))
    views = []
    for letter, (tx, ty) in titles.items():
        n += 1
        texts.append(_text(n, f"{letter} - {letter}", tx, ty))
        title_id = texts[-1].id
        n += 1
        texts.append(_text(n, tagged[letter], tx + 150, ty - 170, size=12.0))
        tag_id = texts[-1].id
        views.append(_View(label=f"{letter} - {letter}",
                           bbox=(tx - 250, ty - 500, tx + 250, ty + 40),
                           text_ids=[title_id, tag_id]))
    idx = SourceIndex(page_rect=(0, 0, 3370, 2384), texts=texts,
                      lines=[], circles=[], images=0)
    return idx, _Layout(views=views)


def test_the_section_that_names_a_plate_says_which_end_it_is_on():
    idx, layout = _sheet(cut_x={"A": 550.0, "B": 3169.0},
                         titles={"A": (274.0, 1212.0), "B": (1213.0, 2038.0)},
                         tagged={"A": "F63", "B": "F52"})
    ends = end_plates_by_section([_Part("F63"), _Part("F52")], idx, layout)
    assert ends == {"F63": "START", "F52": "FINISH"}


def test_the_answer_follows_the_marks_not_the_alphabet():
    """Reading A as the start and B as the finish would be right by luck on B34
    and wrong on B41, where the same two marks are the other way round."""
    idx, layout = _sheet(cut_x={"A": 3169.0, "B": 550.0},
                         titles={"A": (274.0, 1212.0), "B": (1213.0, 2038.0)},
                         tagged={"A": "F63", "B": "F52"})
    ends = end_plates_by_section([_Part("F63"), _Part("F52")], idx, layout)
    assert ends == {"F52": "START", "F63": "FINISH"}


def test_nothing_is_placed_when_no_section_names_a_plate():
    """Silence is not permission to guess: getting this wrong mirrors the bolt
    group onto the wrong end of the beam."""
    idx, layout = _sheet(cut_x={"A": 550.0, "B": 3169.0},
                         titles={"A": (274.0, 1212.0), "B": (1213.0, 2038.0)},
                         tagged={"A": "F63", "B": "F63"})
    assert end_plates_by_section([_Part("F63"), _Part("F52")], idx, layout) is None


def test_a_title_alone_is_not_a_cutting_mark():
    """The view title "A - A" is set at the same size as the marks. Only the
    marks come in pairs sharing an x, which is what tells them apart."""
    idx, layout = _sheet(cut_x={"A": 550.0}, titles={"A": (274.0, 1212.0),
                                                     "B": (1213.0, 2038.0)},
                         tagged={"A": "F63", "B": "F52"})
    assert end_plates_by_section([_Part("F63"), _Part("F52")], idx, layout) is None


def test_more_than_two_candidates_is_not_this_rule():
    idx, layout = _sheet(cut_x={"A": 550.0, "B": 3169.0},
                         titles={"A": (274.0, 1212.0), "B": (1213.0, 2038.0)},
                         tagged={"A": "F63", "B": "F52"})
    assert end_plates_by_section(
        [_Part("F63"), _Part("F52"), _Part("F99")], idx, layout) is None


# -- drawing-backed -------------------------------------------------------

pytestmark_b34 = pytest.mark.skipif(not B34_PDF.is_file(),
                                    reason="B34 reference PDF not available")


@pytestmark_b34
def test_b34_puts_a_plate_on_each_end(b34):
    asm = b34.project.sheets[0].assemblies[0]
    got = {p.part_mark: p.instance_placements[0][0]
           for p in asm.parts if p.part_type == "PLATE"}
    assert got == {"F63": -10.0, "F52": 3810.0}     # 10 + 3810 + 10 = 3830


@pytestmark_b34
def test_b34_records_the_chain_and_the_sections_that_settled_it(b34):
    pair = b34.diag["end_plate_pair"]
    assert pair["chain"] == "3810 + 10 + 10 = 3830"
    assert pair["ends"] == {"F63": "START", "F52": "FINISH"}


@pytestmark_b34
def test_b34_plates_are_welded_once_they_reach_the_member(b34):
    """The plates were sitting at station 0 touching nothing, so the end-plate
    rule fired and produced nothing: 0 welds on a fully welded assembly."""
    from src.weld_rules import generate_welds

    asm = b34.project.sheets[0].assemblies[0]
    res = generate_welds(asm, 4.0, 'z')
    assert res["welds"] == 16
    assert res["by_rule"]["END_PLATE"] == 16
    assert res["total_length_mm"] > 2000.0
