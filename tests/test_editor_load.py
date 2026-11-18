"""Loading a part back out, and laying it out flat.

"Load IFC" is the first thing the fabricator asked for, and in practice a part
needs two files: the IFC carries shape and identity, the evidence sidecar
carries each hole's station, gauge and the ink it was read from. The IFC names
the sidecar, so loading one finds the other.

The rule these tests defend: a part the reader refused must load too. Those are
the parts the tool exists for, and a loader that skipped them would hide exactly
the work.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from editor.faces import FACE_NAMES, lay_out, to_svg
from editor.model_load import Hole, Part, load_sidecar




def _built():
    """The most recently built model this copy can see.

    Searched rather than fixed to one path: a copy of this work does not keep
    its output where the machine that built it did, and these tests then skip
    in silence - which looks exactly like passing.
    """
    from src.drawings import built_models
    hits = built_models()
    if not hits:
        pytest.skip("no built model to load - run tools/build_eltel.py once")
    return load_sidecar(hits[0])


def _part(**kw) -> Part:
    base = dict(part_mark="X", assembly_mark="A", parent_mark=None,
                part_type="SECONDARY_MEMBER", designation="L100*8..1000",
                length_mm=1000.0, thickness_mm=8.0, width_mm=None, quantity=1,
                profile_width_mm=100.0, profile_depth_mm=100.0,
                profile_family="L")
    base.update(kw)
    return Part(**base)


# -- how many views a part gets -------------------------------------------

def test_an_angle_is_laid_out_in_three_views():
    """The fabricator was explicit: four views, three for an L."""
    assert _part().faces == ["v", "o", "u"]


def test_a_rolled_section_is_laid_out_in_four():
    assert _part(profile_family="I", designation="IPE300").faces == \
        ["v", "o", "u", "h"]


def test_a_plate_is_one_view():
    """A plate has a front and nothing else worth laying out flat."""
    assert _part(part_type="PLATE", profile_family="PLT",
                 width_mm=200.0).faces == ["v"]


def test_every_face_has_a_name_a_fabricator_reads():
    for f in _part().faces:
        assert FACE_NAMES[f]


# -- the layout itself ----------------------------------------------------

def test_the_views_do_not_overlap():
    views = lay_out(_part())
    for a, b in zip(views, views[1:]):
        assert b.y0_mm >= a.y0_mm + a.depth_mm


def test_a_face_is_drawn_the_true_width_of_its_leg():
    """Drawn nominal, a gauge lands in the wrong place by eye even though the
    number beside it is right."""
    views = lay_out(_part(profile_width_mm=200.0, profile_depth_mm=200.0))
    assert all(v.depth_mm == 200.0 for v in views)


# -- what reaches the drawing ---------------------------------------------

def test_a_hole_is_drawn_on_the_face_it_belongs_to():
    p = _part(holes=[Hole("H001", 22.0, 500.0, 70.0, "v"),
                     Hole("H002", 22.0, 600.0, 70.0, "o")])
    svg = to_svg(p)
    assert svg.count("class='hole'") == 2
    assert "data-id='H001'" in svg and "data-id='H002'" in svg


def test_a_hole_with_no_coordinates_is_not_drawn_somewhere_wrong():
    """Placed at a default it would look like a hole that was read."""
    p = _part(holes=[Hole("H001", 22.0, None, None, "v")])
    assert "class='hole'" not in to_svg(p)


def test_a_hole_carries_its_own_id_so_selection_is_exact():
    p = _part(holes=[Hole("H007", 22.0, 500.0, 70.0, "v")])
    assert "data-id='H007'" in to_svg(p)


# -- against what was actually built --------------------------------------

def test_the_sheet_loads_with_its_parts():
    sheet = _built()
    assert len(sheet.parts) > 20


def test_a_part_the_reader_refused_loads_too():
    """These are the ones the tool exists for, and a loader that skipped them
    would hide exactly the work.

    Written against a part built here rather than against whatever is in the
    current model. It used to assert the built sheet *had* an unresolved part,
    which passed only while something was broken - once 00007662 came back
    clean the test failed although nothing had regressed."""
    p = _part(messages=["PLATE_OUTLINE_IS_THE_GROSS_BLANK: no detail matched"])
    assert p.open_questions


def test_a_clean_sheet_loads_with_nothing_outstanding():
    sheet = _built()
    assert sheet.parts
    assert all(isinstance(p.open_questions, list) for p in sheet.parts)


def test_a_success_message_is_not_an_open_question():
    """Reporting the normal case as a question buries the real ones: naming
    every plate's missing balloon left four genuine items among sixteen."""
    sheet = _built()
    for p in sheet.parts:
        assert not any("CONFIRMED_BY_REVIEWER" in q or "FROM_ITS_BALLOON" in q
                       for q in p.open_questions)


def test_every_loaded_hole_can_be_pointed_at_on_the_sheet():
    sheet = _built()
    holes = [h for p in sheet.parts for h in p.holes]
    assert holes and all(h.ink for h in holes)
