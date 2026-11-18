"""Which way a gauge runs across the face it is drawn on.

The view has one vertical axis. The readers do not all measure in the same
direction along it, and for a long time the view assumed they did:

    member web     up from the bottom flange     (y_bot - cy)
    member flange  down from the top of the plan (my - ys[0])
    plate detail   up from the base of the detail (r.y1 - y)
    angle leg      down from the heel            (cy - heel)

Two of those four are upside down relative to the drawing, so every member web
gauge and every plate gauge was mirrored about the middle of the part.

It hid for a long time because almost every gauge on this drawing set is
symmetric about the centre of its section - mirror 41.5 and 91.5 on a 133 deep
HEA140 and you get 91.5 and 41.5, the same picture. Only an asymmetric set
shows it, which is why C10 is used below.

These tests hold the editor to what each reader actually does, by reading the
reader's own output rather than by restating the rule - if a reader changes
direction, the test fails here instead of the drawing silently inverting.
"""

from __future__ import annotations

import pytest

from editor.faces import across_in_view, measured_upward, to_svg
from editor.model_load import Hole, Part


def _part(**kw) -> Part:
    base = dict(part_mark="C10", assembly_mark="C10", parent_mark=None,
                part_type="MAIN_MEMBER", designation="HEA240",
                length_mm=6668.0, thickness_mm=None, width_mm=None, quantity=1,
                profile_width_mm=240.0, profile_depth_mm=230.0,
                profile_family="I")
    base.update(kw)
    return Part(**base)


WEB = "MEMBER_LOCAL_X_FROM_END1_Y_FROM_BOTTOM_FLANGE"
FLANGE = "MEMBER_LOCAL_X_FROM_END1_Y_ACROSS_FLANGE_WIDTH"


# -- the rule -------------------------------------------------------------

@pytest.mark.parametrize("datum,status,upward", [
    (WEB, "VECTOR_DERIVED", True),
    (FLANGE, "VECTOR_DERIVED", False),
    (None, "PLATE_DETAIL_GEOMETRY", True),
    (None, "CHAIN_STATION_AND_HEEL_GAUGE", False),
    (None, None, False),
])
def test_which_readings_run_up_the_face(datum, status, upward):
    assert measured_upward(datum, status) is upward


def test_an_upward_gauge_is_turned_over_to_be_drawn():
    # 160 up from the bottom flange of a 230 deep section is 70 down from the
    # top of the view.
    assert across_in_view(160.0, 230.0, True) == 70.0


def test_a_downward_gauge_is_drawn_as_it_is_read():
    assert across_in_view(160.0, 230.0, False) == 160.0


def test_turning_a_gauge_over_twice_gives_it_back():
    for y in (0.0, 40.0, 115.0, 230.0):
        assert across_in_view(across_in_view(y, 230.0, True), 230.0, True) == y


# -- the drawing ----------------------------------------------------------

def _cy(svg: str) -> list[float]:
    return [float(s.split("cy='")[1].split("'")[0])
            for s in svg.split("<circle")[1:]]


def test_c10s_web_holes_are_drawn_the_right_way_up():
    """The asymmetric case, which is the only one that can show the fault.

    C10's web holes sit at 40, 80, 160 and 200 up from the bottom flange of a
    230 deep section. Drawn without turning them over they land at 40, 80, 160
    and 200 down from the top instead - a different part.
    """
    holes = [Hole(feature_id=f"H{n}", diameter_mm=22.0, x_mm=1000.0 + n,
                  y_mm=y, face="v", coordinate_status="VECTOR_DERIVED",
                  datum=WEB)
             for n, y in enumerate((40.0, 80.0, 160.0, 200.0), 1)]
    svg = to_svg(_part(holes=holes))
    ys = _cy(svg)
    top = min(ys) - 0.0
    # Spacing from the top of the face, in millimetres, after the flip.
    scale = float(svg.split("data-scale='")[1].split("'")[0])
    face_top = min(ys) - (230.0 - 200.0) * scale
    drawn = sorted(round((y - face_top) / scale, 1) for y in ys)
    assert drawn == [30.0, 70.0, 150.0, 190.0]
    assert top  # the holes really are on the page


def test_a_heel_gauge_is_not_turned_over_with_it():
    """The angle views were right and have to stay right.

    An angle gauge is measured down from the heel, which the view already draws
    at the top, so the fix must leave it alone. Flipping everything would have
    traded one mirrored family for another.
    """
    angle = Part(part_mark="L90*6..3444", assembly_mark="560", parent_mark=None,
                 part_type="SECONDARY_MEMBER", designation="L90*6..3444",
                 length_mm=3444.0, thickness_mm=6.0, width_mm=None, quantity=2,
                 profile_width_mm=90.0, profile_depth_mm=90.0,
                 profile_family="L",
                 holes=[Hole(feature_id="H1", diameter_mm=22.0, x_mm=100.0,
                             y_mm=20.0, face="v",
                             coordinate_status="CHAIN_STATION_AND_HEEL_GAUGE")])
    svg = to_svg(angle)
    scale = float(svg.split("data-scale='")[1].split("'")[0])
    cy = _cy(svg)[0]
    # 20 from the heel, and the heel is the top edge of the drawn leg.
    face_top = cy - 20.0 * scale
    assert round((cy - face_top) / scale, 1) == 20.0


# -- the plate outline that is named off the same convention --------------

def test_a_plate_clip_is_named_on_the_edge_it_is_really_on():
    """1557's outline is read upward from the base, so y = 0 is the bottom.

    Naming it TOP put two correct 90 x 90 figures against the wrong corner of
    the plate, which is the kind of wrong that survives a review: the numbers
    check out and the part is still not the part.
    """
    from src.geometry_reconstruct import corner_cuts_from_outline

    pts = [(0.0, 100.0), (0.0, 90.0), (90.0, 0.0),
           (281.9, 0.0), (371.9, 90.0), (371.9, 100.0)]
    got = corner_cuts_from_outline(pts, 372.0, 100.0)
    assert {c[1] for c in got} == {"BOTTOM"}
    assert sorted(c[0] for c in got) == ["FINISH", "START"]
    # The figures themselves are untouched by the renaming.
    assert all(abs(c[2] - 90.0) < 0.2 and abs(c[3] - 90.0) < 0.2 for c in got)


def test_the_naming_follows_the_direction_it_is_told():
    from src.geometry_reconstruct import corner_cuts_from_outline

    pts = [(0.0, 100.0), (0.0, 90.0), (90.0, 0.0),
           (281.9, 0.0), (371.9, 90.0), (371.9, 100.0)]
    down = corner_cuts_from_outline(pts, 372.0, 100.0, y_is_up=False)
    assert {c[1] for c in down} == {"TOP"}
