"""One part, laid out flat as a fabricator reads it.

This is an NC1 view, not a model view: each DSTV face drawn flat and true to
scale, stacked down the page, with the part running left to right from its datum
end. Three faces for an angle, four for an I or a channel, one for a plate.

Nothing here is perspective and nothing is foreshortened. A fabricator checks a
station and a gauge by reading them off the face, so the one thing the drawing
must not do is distort them.

Geometry is emitted as SVG because a hole is then a real element with its
feature id on it - selection is a click, and the coordinate is exact rather than
hit-tested.
"""

from __future__ import annotations

from dataclasses import dataclass

#: What each DSTV face is, for a caption a fabricator recognises.
FACE_NAMES = {"v": "front / web", "o": "top flange", "u": "bottom flange",
              "h": "back"}

#: Gap between stacked face views, in millimetres of part space.
FACE_GAP_MM = 90.0

#: A hole smaller than this reads as a dot at sheet scale, so it is drawn at
#: this size and its true diameter is on the label. Honest because the number
#: is always shown; a circle scaled to nothing is not.
MIN_HOLE_R_PX = 2.0

#: How deep the deepest face must be drawn, in pixels, before a view is worth
#: looking at.
#:
#: Scale has to be uniform on both axes or every gauge read off the drawing is
#: a lie. But taking it from the *length* makes a 9 m angle four pixels deep -
#: its thirty-three holes become invisible dots and a fabricator can check
#: nothing. So the scale is taken from the depth instead and the length is
#: allowed to overflow, which is what a fabricator's own NC viewer does: you
#: scroll along a member, you do not squash it onto a page.
MIN_FACE_PX = 78.0

#: Ceiling on the drawn length, so a 9 m member does not produce a page that
#: takes a minute to scroll end to end.
MAX_LENGTH_PX = 5200.0

#: Ceiling on the stack of faces, so a short deep part does not have to be
#: scrolled vertically as well. Scrolling one way is a viewer; scrolling both
#: is a maze.
MAX_STACK_PX = 560.0

#: Roughly how far apart the station marks along the bottom should sit.
STATION_PX = 150.0


def thickness_of(part, face: str) -> float | None:
    """The material thickness seen on one face view, in millimetres.

    A face view drawn as a bare rectangle is the outline of a part, not the
    steel. A fabricator reads the thickness off the view - it is what is
    being cut - and for a rolled section it is not one number: the web and
    the flange differ, and on an angle each leg has its own.

    Returned as None where the section was not resolved, so the view can say
    nothing rather than draw a line at a thickness nobody read.
    """
    if part.part_type == "PLATE":
        # Nothing to draw. A B profile is one thickness all the way through
        # and the face view *is* the plate, so an inset line across it marks
        # no edge and no cut. The line belongs to the rolled sections - I,
        # U, RO, M - where it shows the web or the flange being cut and the
        # two are different. The plate's thickness is a stated number and is
        # given as one, beside the grade.
        return None
    fam = (part.profile_family or "").upper()
    if fam.startswith("L"):
        # An angle's legs are the same thickness, and it is the one the
        # designation states - L90*6 is 6 mm in both legs.
        return part.thickness_mm or part.web_thickness_mm
    if face in ("v", "h"):
        return part.web_thickness_mm
    return part.flange_thickness_mm


def face_for_cut(part, cut) -> str | None:
    """Which drawn view carries a corner cut.

    The reader names the *view on the sheet* a cut was read from - the drilled
    leg, or the second leg found under the part label - and deliberately not a
    DSTV face, because an angle is detailed once per leg and nothing on the
    sheet says which face of the section the second leg is.

    So this is a drawing decision, not a reading. ``v`` is the leg carrying the
    holes, which is what the drilled leg is, and that one is certain. The
    second leg goes on the next view the part draws, which keeps it visible and
    puts it beside its sibling; the cut's own caption still says "second leg"
    rather than naming a face, so nothing here is presented as read. A cut that
    already names a DSTV face is drawn on it.
    """
    faces = part.faces
    name = (cut.face or "").upper()
    if not name or name == "DRILLED_LEG":
        return "v" if "v" in faces else (faces[0] if faces else None)
    if name == "SECOND_LEG":
        others = [f for f in faces if f != "v"]
        return others[0] if others else (faces[0] if faces else None)
    lower = name.lower()
    return lower if lower in faces else (faces[0] if faces else None)


def corner_polygon(cut, length_mm: float, depth_mm: float):
    """The triangle of steel a clip removes, in millimetres of face space.

    Returned in the face's own coordinates: x along the part from its datum
    end, y across the face from the heel edge. Both are the coordinates the
    holes already use, so a cut and a gauge land in the same place.

    START is the datum end, at the left of the view, and FINISH the far end.
    HEEL is the top edge, because that is the edge the hole gauge is measured
    from - ``CHAIN_STATION_AND_HEEL_GAUGE`` - and the view draws that gauge
    downwards from the top. TOE is the opposite edge. TOP and BOTTOM, which a
    plate or a member uses instead, mean the same two edges.
    """
    along = max(float(cut.along_mm or 0.0), 0.0)
    across = max(float(cut.across_mm or 0.0), 0.0)
    at_start = cut.end == "START"
    at_heel = cut.corner in ("HEEL", "TOP")

    x_corner = 0.0 if at_start else length_mm
    x_inner = along if at_start else length_mm - along
    y_corner = 0.0 if at_heel else depth_mm
    y_inner = across if at_heel else depth_mm - across
    return [(x_corner, y_corner), (x_inner, y_corner), (x_corner, y_inner)]


#: Readings whose across-the-face value is measured *upward* from the datum
#: edge, and which therefore have to be turned over to be drawn downward from
#: the top of the view.
#:
#: The view has one vertical axis and the readers do not all agree on which way
#: it runs, so this is read from what each reader says rather than inferred
#: from the kind of part:
#:
#:   member web (``Y_FROM_BOTTOM_FLANGE``)   up from the bottom flange - flipped
#:   member flange (``Y_ACROSS_FLANGE_WIDTH``) down from the plan view - as drawn
#:   plate detail (``PLATE_DETAIL_GEOMETRY``) up from the base - flipped
#:   angle heel gauge                         down from the heel - as drawn
#:
#: Drawn without this, a member's gauges came out mirrored about the web. It
#: went unseen because almost every gauge on this drawing set is symmetric
#: about the centre of the section, so the mirrored view and the true one are
#: the same picture. C10 is the exception: its web holes sit at 40, 80, 160 and
#: 200 on a 230 deep section, and mirrored they land at 30, 70, 150 and 190.
UPWARD_DATUMS = ("FROM_BOTTOM_FLANGE",)
UPWARD_STATUSES = ("PLATE_DETAIL_GEOMETRY",)


def measured_upward(datum: str | None, status: str | None) -> bool:
    """Whether this reading runs up the face rather than down it."""
    d, s = (datum or "").upper(), (status or "").upper()
    return (any(k in d for k in UPWARD_DATUMS)
            or any(k == s for k in UPWARD_STATUSES))


def across_in_view(y_mm: float, depth_mm: float, upward: bool) -> float:
    """One across-the-face reading, as an offset down from the top of the view.

    The view draws downward from the top because that is how an SVG measures;
    the datum edge is whichever end of that the reader started from.
    """
    return (depth_mm - y_mm) if upward else y_mm


def outline_for(part, face: str):
    """The part's own outline for this face, in millimetres of face space.

    A face drawn as a bare rectangle is the **gross blank**, not the part.
    The reader already has the shape - it reads it off the drawing, arc and
    all, and writes it into the model - so drawing a rectangle instead throws
    away the one thing a reviewer is looking at. SC34 plate 1304 is a tapered
    gusset with a half-round relief cut into its sloping edge, and it was
    being drawn as a 399 x 100 rectangle with a square bite out of the
    bottom: nothing about that picture is the part.

    Points come back in the contour's own datum - x along the part, y up from
    the base - which is what the caller flips into view space.
    """
    for c in getattr(part, "contours", None) or []:
        cid = str(c.get("contour_id") or "")
        pts = [tuple(q) for q in (c.get("points") or [])]
        if len(pts) < 3:
            continue
        if "-AK-" in cid:
            if cid.rsplit("-", 1)[1] == face:
                return pts
        elif part.part_type == "PLATE":
            return pts
    return []


#: The faces a rake shows on.
#:
#: The reader's end-cut plane has no component across the flange width - the
#: normal's ``y`` is zero - so the end tilts across the *depth* and nowhere
#: else. It therefore shows on the web faces and reads square on the flanges,
#: which is what an NC view shows and what a saw operator would see.
RAKED_FACES = ("v", "h")


def end_cut_polygon(cut, length_mm: float, depth_mm: float):
    """The wedge of steel a raked end removes, in millimetres of face space.

    The plane crosses the member axis at ``x_at_centre`` and leans by half the
    rake either side of it, so the end edge runs from one depth edge to the
    other and the wedge is what lies between that edge and the square end.

    Which way it leans is the model's convention, not a reading - see
    ``EndCut.direction_read``. Drawn it must be: an end cut that is in the
    model and nowhere on the page is the state this was in, and it cannot be
    questioned if it cannot be seen.
    """
    run = cut.rake_mm * depth_mm
    half = run / 2.0
    x0 = float(cut.x_at_centre)
    # The edge, at the first-drawn edge of the face and at the far one.
    if cut.long_side_is_first:
        x_first, x_last = x0 + half, x0 - half
    else:
        x_first, x_last = x0 - half, x0 + half
    square = length_mm if cut.end == "FINISH" else 0.0
    return [(x_first, 0.0), (x_last, depth_mm), (square, depth_mm), (square, 0.0)]


def corner_path(cut, length_mm: float, depth_mm: float, pad_px: float,
                top_px: float, scale: float) -> str:
    """The SVG path for the steel one relieved corner removes.

    A chamfer is the triangle between the clip and the square corner. A radius
    is the same region bounded by an arc instead of a straight line - drawn as
    an arc, because drawing it as a triangle would show a fabricator the wrong
    operation and the wrong amount of steel. The difference on SP6 is 48 mm2 a
    corner, which is small; the difference between sawing and profiling it is
    not.
    """
    (xc, yc), (xa, ya), (xb, yb) = corner_polygon(cut, length_mm, depth_mm)

    def px(x, y):
        return f"{pad_px + x * scale:.2f},{top_px + y * scale:.2f}"

    if getattr(cut, "kind", "CHAMFER") != "RADIUS":
        return f"M{px(*((xc, yc)))} L{px(xa, ya)} L{px(xb, yb)} Z"
    # From the corner out along one edge, round the arc, back to the corner.
    r = float(cut.radius_mm or cut.along_mm) * scale
    # Sweep is whichever way turns the short way round the corner; both ends
    # are tangent points, so either sweep flag draws a quarter turn - the one
    # that keeps the arc inside the part is picked by the corner it is on.
    sweep = 1 if ((xa > xc) == (yb > yc)) else 0
    return (f"M{px(xc, yc)} L{px(xa, ya)} "
            f"A{r:.2f},{r:.2f} 0 0,{sweep} {px(xb, yb)} Z")


def notch_polygon(notch, length_mm: float, depth_mm: float):
    """The rectangle of steel a notch removes, in millimetres of face space.

    The bite is measured along the edge it cuts into, so on a top or bottom
    edge it runs along the part and on an end it runs across the face. Drawing
    it the wrong way round puts a beam's end notch in the middle of its web.
    """
    s0 = float(notch.start_mm or 0.0)
    run = float(notch.length_mm or 0.0)
    d = float(notch.depth_mm or 0.0)
    edge = (notch.edge or "TOP").upper()
    if edge in ("START", "FINISH"):
        x0 = 0.0 if edge == "START" else length_mm - d
        return [(x0, s0), (x0 + d, s0), (x0 + d, s0 + run), (x0, s0 + run)]
    y0 = 0.0 if edge in ("TOP", "HEEL") else depth_mm - d
    return [(s0, y0), (s0 + run, y0), (s0 + run, y0 + d), (s0, y0 + d)]


def notch_outline(part, notch, face: str):
    """The bite as the outline actually cuts it, rather than as a rectangle.

    A half round reported 20 wide and 10.65 deep and *drawn* as a 20 x 10.65
    box is the right size in the wrong shape - and on a sloping edge it is
    not even in the right place. 1304's relief sits 11.8 mm up a tapered
    edge, so the box was drawn below the steel entirely, in fresh air under
    the ramp.

    Where the part has its own outline the bite is a slice of it: the run of
    contour between the notch's two feet. The ring offers two ways round
    between them, and the right one is the run that stays inside the bite -
    the other way goes round the whole part, and on 1304 it passes through
    the apex, which sits at the same station as the notch's own centre.
    """
    pts = outline_for(part, face)
    if not pts or (notch.edge or "TOP").upper() in ("START", "FINISH"):
        return None
    s0 = float(notch.start_mm or 0.0)
    s1 = s0 + float(notch.length_mm or 0.0)
    if s1 - s0 <= 0:
        return None
    ring = list(pts)
    if len(ring) > 1 and abs(ring[0][0] - ring[-1][0]) < 1e-6             and abs(ring[0][1] - ring[-1][1]) < 1e-6:
        ring.pop()
    n = len(ring)
    if n < 3:
        return None
    i = min(range(n), key=lambda k: abs(ring[k][0] - s0))
    j = min(range(n), key=lambda k: abs(ring[k][0] - s1))
    if i == j:
        return None
    for a, b in ((i, j), (j, i)):
        run = [ring[(a + m) % n] for m in range((b - a) % n + 1)]
        if all(s0 - 0.05 <= q[0] <= s1 + 0.05 for q in run) and len(run) >= 3:
            return run
    return None


@dataclass
class FaceView:
    """One face, and where it sits in the laid-out drawing."""

    face: str
    depth_mm: float          # across the face
    y0_mm: float             # top of this face in the stacked layout

    @property
    def name(self) -> str:
        return FACE_NAMES.get(self.face, self.face)


def lay_out(part) -> list[FaceView]:
    """The faces of one part, stacked with their true widths.

    An angle's two legs are different widths in general, and drawing them the
    same would put a gauge in the wrong place by eye even though the number is
    right. So each face carries its own depth.
    """
    views: list[FaceView] = []
    y = 0.0
    for f in part.faces:
        depth = _depth_of(part, f)
        views.append(FaceView(face=f, depth_mm=depth, y0_mm=y))
        y += depth + FACE_GAP_MM
    return views


def _depth_of(part, face: str) -> float:
    """How far across one face measures, in millimetres."""
    if part.part_type == "PLATE":
        return float(part.width_mm or part.profile_width_mm or 100.0)
    # An angle's legs. ``v`` is the leg carrying the holes; the others are the
    # section's own dimensions. Where the profile is unresolved a nominal depth
    # keeps the view readable, and the caption says so rather than implying a
    # size that was never read.
    if face == "v":
        return float(part.profile_depth_mm or part.profile_width_mm or 100.0)
    return float(part.profile_width_mm or part.profile_depth_mm or 100.0)


def extent(part, views: list[FaceView]) -> tuple[float, float]:
    length = float(part.length_mm or 1000.0)
    depth = views[-1].y0_mm + views[-1].depth_mm if views else 100.0
    return length, depth


def scale_for(part, views, width_px: float, pad_px: float) -> float:
    """Pixels per millimetre, taken from the depth and capped by total width.

    Uniform on both axes, always. What changes is which dimension decides it.
    """
    if not views:
        return 1.0
    deepest = max(v.depth_mm for v in views) or 100.0
    want = MIN_FACE_PX / deepest
    length = float(part.length_mm or 1000.0)
    fits = (width_px - 2 * pad_px) / max(length, 1.0)
    # Never smaller than fitting the page - a short part should not be drawn
    # scrolling - and never so large that either direction gets unmanageable.
    stacked = views[-1].y0_mm + views[-1].depth_mm
    return min(max(want, fits),
               MAX_LENGTH_PX / max(length, 1.0),
               MAX_STACK_PX / max(stacked, 1.0))


def _stations(length_mm: float, scale: float, pad_px: float, y: float) -> list[str]:
    """A scale along the bottom, so a position can be read off the view.

    Without it a scrolled view tells you a hole is somewhere to the right,
    which is not a measurement.
    """
    step = max(100.0, round(STATION_PX / scale / 100.0) * 100.0)
    out, x = [], 0.0
    while x <= length_mm + 1:
        px = pad_px + x * scale
        out.append(f"<line class='station' x1='{px:.1f}' y1='{y:.1f}' "
                   f"x2='{px:.1f}' y2='{y + 5:.1f}'/>"
                   f"<text class='stationlabel' x='{px:.1f}' "
                   f"y='{y + 15:.1f}'>{x:g}</text>")
        x += step
    return out


def to_svg(part, width_px: int = 1180, pad_px: int = 46) -> str:
    """The part's face views as one SVG, true to scale on both axes.

    The scale comes from the depth rather than the length, so the view is
    legible and a long member simply runs off the side to be scrolled. A
    station scale along the bottom keeps a position readable once it does.
    """
    views = lay_out(part)
    if not views:
        return "<svg xmlns='http://www.w3.org/2000/svg'></svg>"
    length_mm, depth_mm = extent(part, views)
    scale = scale_for(part, views, width_px, pad_px)
    drawn_w = pad_px * 2 + length_mm * scale
    height_px = int(depth_mm * scale) + 2 * pad_px + 26 * len(views) + 22

    # The scale rides on the drawing, so a click on a face is a position in
    # millimetres rather than a guess reconstructed from the page.
    out = [f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 "
           f"{drawn_w:.0f} {height_px}' width='{drawn_w:.0f}' "
           f"height='{height_px}' class='part' data-scale='{scale:.6f}'>"]

    # The marks, on the drawing itself. A view with no identity on it is a
    # picture of a part, not a part: on a shop floor the first thing read is
    # which piece this is and which assembly it belongs to.
    stamp = [f"{getattr(part, 'kind', 'mark')} {part.identity}"]
    owner = getattr(part, "assembly_mark", None)
    if owner and owner != part.identity and not owner.startswith("0000"):
        stamp.append(f"in {owner}")
    if not getattr(part, "has_own_mark", True):
        stamp.append("no mark of its own")
    if part.designation:
        stamp.append(part.designation)
    out.append(f"<text class='stamp' x='{pad_px:.1f}' y='{pad_px - 20:.1f}'>"
               f"{' &#183; '.join(stamp)}</text>")

    for n, v in enumerate(views):
        top = pad_px + v.y0_mm * scale + 26 * n
        h = max(v.depth_mm * scale, 3.0)
        # The part's own outline where the reader has one, and the gross
        # blank only where it has none. A contour is read in the same datum
        # the holes on that face are - up from the base - so both are flipped
        # the same way and the two can never disagree on one view.
        shape_pts = outline_for(part, v.face)
        if shape_pts:
            xy = " ".join(
                f"{pad_px + x * scale:.2f},"
                f"{top + across_in_view(y, v.depth_mm, True) * scale:.2f}"
                for x, y in shape_pts)
            shape = f"<polygon class='outline' points='{xy}'/>"
        else:
            shape = (f"<rect class='outline' x='{pad_px:.1f}' y='{top:.1f}' "
                     f"width='{length_mm * scale:.1f}' height='{h:.1f}'/>")
        out.append(
            f"<g class='face' data-face='{v.face}'>"
            + shape
            + f"<text class='facelabel' x='{pad_px:.1f}' y='{top - 6:.1f}'>"
              f"{v.face} &#183; {v.name}</text>")

        # The thickness line: the material edge, drawn in from the datum edge
        # of the face by the thickness of what is actually being cut there.
        t = thickness_of(part, v.face)
        if t and t * scale >= 0.8 and t < v.depth_mm:
            ty = top + t * scale
            out.append(
                f"<line class='thick' x1='{pad_px:.1f}' y1='{ty:.2f}' "
                f"x2='{pad_px + length_mm * scale:.1f}' y2='{ty:.2f}'>"
                f"<title>{t:g} mm material</title></line>"
                f"<text class='thicklabel' x='{pad_px + 4:.1f}' "
                f"y='{ty - 3:.1f}'>t {t:g}</text>")

        for hole in part.holes:
            if (hole.face or "v") != v.face:
                continue
            if hole.x_mm is None or hole.y_mm is None:
                continue
            cx = pad_px + hole.x_mm * scale
            # Down from the top of the view, which is not always the edge the
            # gauge was measured from.
            across = across_in_view(
                hole.y_mm, v.depth_mm,
                measured_upward(getattr(hole, "datum", None),
                                hole.coordinate_status))
            cy = top + across * scale
            r = max((hole.diameter_mm or 0) / 2.0 * scale, MIN_HOLE_R_PX)
            travel = float(getattr(hole, "slot_length_mm", None) or 0.0)
            if getattr(hole, "kind", "ROUND") == "SLOT" and travel > 0:
                # Drawn as what it is. A slot shown as a circle is a hole
                # the right size in the right place with its travel missing,
                # and a reviewer checking a slot has nothing to check.
                half = travel / 2.0 * scale
                out.append(
                    f"<rect class='hole' data-id='{hole.feature_id}' "
                    f"data-face='{v.face}' x='{cx - half - r:.2f}' "
                    f"y='{cy - r:.2f}' width='{2 * half + 2 * r:.2f}' "
                    f"height='{2 * r:.2f}' rx='{r:.2f}' ry='{r:.2f}'>"
                    f"<title>{hole.feature_id}  slot "
                    f"{hole.diameter_mm:g} across travelling {travel:g} "
                    f"({hole.diameter_mm + travel:g} overall)  "
                    f"at {hole.x_mm:g}, {hole.y_mm:g}</title></rect>")
                continue
            out.append(
                f"<circle class='hole' data-id='{hole.feature_id}' "
                f"data-face='{v.face}' cx='{cx:.2f}' cy='{cy:.2f}' r='{r:.2f}'>"
                f"<title>{hole.feature_id}  D{hole.diameter_mm:g}  "
                f"at {hole.x_mm:g}, {hole.y_mm:g}</title></circle>")

        # The clipped corners. Drawn as the triangle of steel that goes away,
        # filled rather than outlined: a reviewer is checking that the cut is
        # at the right end of the right edge, and an outline at the corner of a
        # rectangle is almost invisible against the outline already there.
        for cut in getattr(part, "corner_cuts", None) or []:
            if face_for_cut(part, cut) != v.face:
                continue
            d = corner_path(cut, length_mm, v.depth_mm, pad_px, top, scale)
            out.append(
                f"<path class='cut' data-kind='{getattr(cut, 'kind', 'CHAMFER')}' "
                f"data-id='{cut.cut_id}' data-face='{v.face}' d='{d}'>"
                f"<title>{cut.label}</title></path>")

        # Notches: material taken out of an edge.
        for nch in getattr(part, "notches", None) or []:
            cut_pts = notch_outline(part, nch, v.face)
            if cut_pts:
                # Already in the contour's datum, so flipped like the outline.
                xy = " ".join(
                    f"{pad_px + x * scale:.2f},"
                    f"{top + across_in_view(y, v.depth_mm, True) * scale:.2f}"
                    for x, y in cut_pts)
            else:
                pts = notch_polygon(nch, length_mm, v.depth_mm)
                xy = " ".join(f"{pad_px + x * scale:.2f},{top + y * scale:.2f}"
                              for x, y in pts)
            out.append(
                f"<polygon class='notch' data-id='{nch.notch_id}' "
                f"data-face='{v.face}' points='{xy}'>"
                f"<title>{nch.label}</title></polygon>")

        # The fold. Drawn as a line across the plate, because that is what
        # it is: nothing is removed here and the blank runs straight through
        # it. Which way it lies depends on which of the plate's two sides the
        # developed length was measured along - square to that, or the fold
        # is drawn at right angles to where it belongs.
        for bend in getattr(part, "bends", None) or []:
            at = float(bend.at_mm or 0.0)
            if (bend.along or "").upper() == "LENGTH":
                x = pad_px + at * scale
                d = (f"M{x:.2f},{top:.2f} L{x:.2f},"
                     f"{top + v.depth_mm * scale:.2f}")
            else:
                y = top + across_in_view(at, v.depth_mm, True) * scale
                d = (f"M{pad_px:.2f},{y:.2f} "
                     f"L{pad_px + length_mm * scale:.2f},{y:.2f}")
            out.append(
                f"<path class='bend' data-id='{bend.bend_id}' "
                f"data-face='{v.face}' d='{d}'>"
                f"<title>{bend.label}</title></path>")

        # A raked end. Drawn on the faces the rake actually shows on, with the
        # cut face itself picked out - the wedge says how much comes off, the
        # line says where the saw goes.
        for cut in getattr(part, "end_cuts", None) or []:
            if v.face not in RAKED_FACES or v.face not in part.faces:
                continue
            pts = end_cut_polygon(cut, length_mm, v.depth_mm)
            px = [(pad_px + x * scale, top + y * scale) for x, y in pts]
            xy = " ".join(f"{x:.2f},{y:.2f}" for x, y in px)
            out.append(
                f"<g class='endcut' data-id='{cut.cut_id}' data-face='{v.face}'>"
                f"<polygon class='endwedge' points='{xy}'/>"
                f"<line class='endplane' x1='{px[0][0]:.2f}' y1='{px[0][1]:.2f}' "
                f"x2='{px[1][0]:.2f}' y2='{px[1][1]:.2f}'/>"
                f"<title>{cut.label}</title></g>")
        out.append("</g>")

    base = pad_px + depth_mm * scale + 26 * len(views)
    out.extend(_stations(length_mm, scale, pad_px, base))
    out.append("</svg>")
    return "".join(out)
