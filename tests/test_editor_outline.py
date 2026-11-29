"""The face view draws the part, not the blank it was cut from.

Every face used to be a bare rectangle with the features hung on it. The
reader had the real shape all along - it traces the outline off the drawing,
arc and all, and writes it into the evidence sidecar - and the drawing code
used none of it. `Part.contours` was loaded and read by nothing.

So SC34 plate 1304, a tapered gusset with a half-round relief cut into its
sloping edge, was drawn as a 399 x 100 rectangle with a square bite out of
the bottom. Every number beside it was right. The picture was of a different
part, and the picture is what a reviewer checks.

Two things are pinned here:

**The outline is the contour.** Not approximately - the view is only useful
if what is drawn is what was read.

**A notch is the steel that comes out.** Built from start/length/depth it is
a rectangle, which on a sloping edge is not even in the right place: 1304's
relief sits 11.8 mm up a ramp, so the box was drawn below the plate, in fresh
air. The bite is the run of contour between its own two feet.
"""

from __future__ import annotations

import re
from pathlib import Path

from editor.faces import lay_out, notch_outline, outline_for, scale_for, to_svg
from editor.model_load import Notch, Part

#: 1304 exactly as the sheet draws it: ramp, half round, ramp, apex.
C1304 = [(0.0, 0.0), (189.59, 11.80), (190.73, 17.10), (194.40, 21.00),
         (199.59, 22.45), (204.78, 21.00), (208.44, 17.10), (209.59, 11.80),
         (399.18, 0.0), (399.18, 10.0), (199.59, 99.99), (0.0, 10.0)]


def _plate(contours=None, notches=None) -> Part:
    return Part(part_mark="1304", assembly_mark="10008149", parent_mark=None,
                part_type="PLATE", designation="BL8*100-399",
                length_mm=399.18, thickness_mm=8.0, width_mm=100.0,
                quantity=4,
                contours=contours if contours is not None else
                [{"contour_id": "C001", "status": "OUTLINE_FROM_THE_PLATE_DETAIL",
                  "area_mm2": 19316.0, "points": [list(p) for p in C1304]}],
                notches=notches or [])


def _notch() -> Notch:
    return Notch(notch_id="1304-NOTCH-BOTTOM-1", edge="BOTTOM",
                 start_mm=189.59, length_mm=20.0, depth_mm=10.65,
                 radius_mm=10.0, face="PLATE")


def test_a_plate_with_an_outline_is_drawn_from_it():
    svg = to_svg(_plate())
    assert "<polygon class='outline'" in svg
    assert "<rect class='outline'" not in svg, "the blank was drawn instead"


def test_a_part_with_no_outline_still_gets_its_blank():
    """A rectangle is honest where nothing was traced - it is the blank, and
    the part is somewhere inside it. Drawing nothing at all would be worse."""
    svg = to_svg(_plate(contours=[]))
    assert "<rect class='outline'" in svg
    assert "<polygon class='outline'" not in svg


def test_what_is_drawn_is_what_was_read():
    """Inverted back to millimetres, against the contour, point for point."""
    part = _plate()
    views = lay_out(part)
    pad = 46
    scale = scale_for(part, views, 1180, pad)
    v = views[0]
    top = pad + v.y0_mm * scale
    poly = re.findall(r"<polygon class='outline' points='([^']+)'",
                      to_svg(part))[0]
    drawn = []
    for pair in poly.split():
        px, py = (float(t) for t in pair.split(","))
        drawn.append(((px - pad) / scale, v.depth_mm - (py - top) / scale))
    assert len(drawn) == len(C1304)
    for got, want in zip(drawn, C1304):
        assert abs(got[0] - want[0]) < 0.1 and abs(got[1] - want[1]) < 0.1, \
            f"drawn {got} against read {want}"


def test_the_apex_is_drawn_at_the_top_of_the_view():
    """y is read up from the base and drawn down from the top, so a flip here
    turns a gusset upside down while leaving every number beside it right."""
    part = _plate()
    views = lay_out(part)
    pad = 46
    scale = scale_for(part, views, 1180, pad)
    v = views[0]
    top = pad + v.y0_mm * scale
    poly = re.findall(r"<polygon class='outline' points='([^']+)'",
                      to_svg(part))[0]
    pts = [tuple(float(t) for t in pair.split(",")) for pair in poly.split()]
    apex = min(pts, key=lambda p: p[1])           # smallest y = highest up
    assert abs((apex[0] - pad) / scale - 199.59) < 0.2
    assert abs(apex[1] - top) < 1.0, "the apex is not at the top of the view"


def test_a_notch_is_drawn_as_the_steel_that_comes_out():
    part = _plate(notches=[_notch()])
    run = notch_outline(part, part.notches[0], "v")
    assert run is not None and len(run) == 7
    assert run[0] == (189.59, 11.80) and run[-1] == (209.59, 11.80)
    assert max(p[1] for p in run) == 22.45, "the arc's peak is missing"


def test_the_long_way_round_is_not_the_notch():
    """Between the two feet the ring offers two runs, and on 1304 the one
    going the other way passes through the apex - which sits at the same
    station as the notch's own centre, so a slice taken by station alone
    swallows the whole part."""
    part = _plate(notches=[_notch()])
    run = notch_outline(part, part.notches[0], "v")
    assert all(p[1] < 30.0 for p in run), f"the apex got into the bite: {run}"


def test_a_notch_on_a_part_with_no_outline_falls_back_to_the_box():
    part = _plate(contours=[], notches=[_notch()])
    assert notch_outline(part, part.notches[0], "v") is None
    assert "class='notch'" in to_svg(part), "the notch vanished entirely"


def test_the_outline_is_matched_to_its_own_face():
    """A member states one contour per face, and drawing the web's on the
    flange is a part that looks nothing like itself."""
    part = Part(part_mark="M4037", assembly_mark="M4037", parent_mark=None,
                part_type="MEMBER", designation="UB305*165*40",
                length_mm=6119.4, thickness_mm=None, width_mm=165.0,
                quantity=1, profile_family="I",
                profile_depth_mm=303.4, profile_width_mm=165.0,
                contours=[
                    {"contour_id": "M4037-AK-v", "status": "READ", "area_mm2": 1.0,
                     "points": [[0, 0], [100, 0], [100, 50], [0, 50]]},
                    {"contour_id": "M4037-AK-o", "status": "READ", "area_mm2": 1.0,
                     "points": [[0, 0], [200, 0], [200, 80], [0, 80]]}])
    assert outline_for(part, "v") == [(0, 0), (100, 0), (100, 50), (0, 50)]
    assert outline_for(part, "o") == [(0, 0), (200, 0), (200, 80), (0, 80)]
    assert outline_for(part, "u") == []


def test_a_traced_face_still_accepts_a_click_to_place_a_hole():
    """The click target is the outline's class, not its tag.

    Drawing a traced face as a polygon took it out of a selector that said
    `rect.outline`, so the instant a plate got its real shape it stopped
    accepting a click - and a shaped plate is exactly the kind a reviewer
    wants to place a hole on.
    """
    from editor import viewer

    src = Path(viewer.__file__).read_text(encoding="utf-8")
    assert "g.face rect.outline" not in src, \
        "the hole-placing click only fires on faces drawn as a bare rectangle"
    assert "g.face .outline" in src
