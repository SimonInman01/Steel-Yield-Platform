"""Generate welds from assembly geometry and fabricator rules.

Welds are worked out from how each fitting meets the member, not copied from a
model, so the same rules apply to an assembly reconstructed from a drawing alone.

Rules, as given by the fabricator:

  END_PLATE   weld follows the member's section perimeter where it bears on the
              plate - the full I outline, not just the flanges.
  STIFFENER   weld right around the plate's perimeter.
  COVER_PLATE a plate landing on the flange tips is welded on both sides of each
              contact strip: across the width, twice front and twice back.
  WEB_LAP     a plate lying flat on a web face is welded round the edges that
              actually lie over the web, and no further.
  BOLTED      a fitting whose bolts pass through the member - a clip angle, a
              bolted seat - is not welded to it at all.

Two things make this harder than laying a triangle on a line, and getting either
wrong puts metal in the wrong place:

  * A run is only real where **both** parts are present. B50's end plate sits
    65 mm high, so the member's bottom flange has no plate against it and a weld
    run there would hang in the air. Every run is therefore clipped to the
    overlap of the two parts before it is emitted.
  * Positions are reported as the run's **midpoint**, which is the convention the
    writer sweeps from. Handing it an endpoint instead shifts every weld by half
    its own length.
"""

from __future__ import annotations

import math

from .fabrication_schema import ReleaseState, SourceEvidence, Weld

MIN_RUN_MM = 5.0
# How far off square a fitting may be set and still be joined with a plain
# fillet. Past this the wedge is no longer something a fillet closes and the
# joint wants a preparation, so it is flagged rather than quietly over-welded.
MAX_SKEW_DEG = 20.0
# Excess weld metal a fillet may carry, in the form ISO 5817 states it:
# 1 mm + a fraction of the weld's own size. The fraction is the quality level -
# 0.1 for B, 0.15 for C, 0.25 for D - and C is assumed here until the fabricator
# says which level the job is built to. A fill past this is reported rather than
# laid, because over-welding a skewed joint is how the throat gets faked.
ISO_REINFORCEMENT_BASE_MM = 1.0
ISO_REINFORCEMENT_FRACTION = 0.15
CONTACT_TOL_MM = 0.6
# The fabricator's close-contact limit: touching, or a gap up to this, is a
# joint that takes the specified fillet. Wider than this and the gap has to be
# filled, so the weld grows by what it has to bridge.
CLOSE_CONTACT_MM = 4.0
MAX_WELD_LAND_MM = 20.0


def section_perimeter(depth: float, width: float, tf: float, tw: float,
                      root_r: float = 0.0) -> float:
    """Perimeter of an I outline, with the root radii taken off.

    A weld run follows the section, and the root fillet shortens it: the sharp
    corner (2r of straight) becomes a quarter arc (pi*r/2). Ignoring that
    overstates an IPE300 end-plate weld by about 28 mm, which is exactly the gap
    against the reference export.
    """
    sharp = 4.0 * width + 2.0 * depth - 2.0 * tw
    if root_r <= 0:
        return sharp
    return sharp - 4.0 * (2.0 * root_r - math.pi * root_r / 2.0)


def _section_outline(depth: float, width: float, tf: float, tw: float,
                     z_top: float | None = None, z_bot: float | None = None):
    """I-section outline in (y, z), centred, walked anticlockwise.

    ``z_top`` and ``z_bot`` are where a cope has cut the section back. What bears
    on an end plate at a coped end is not the I at all: with one flange gone it
    is a tee, with both gone it is the bare web. The weld follows the perimeter
    of whatever is left, so a coped flange contributes no run - it is not there
    to be welded to.
    """
    hy, hz = width / 2.0, depth / 2.0
    zi = hz - tf
    wy = tw / 2.0
    top_coped = z_top is not None and z_top < hz - 1e-9
    bot_coped = z_bot is not None and z_bot > -hz + 1e-9
    # A cope that eats past the flange into the web leaves the web that much
    # shorter; one that stops within the flange still takes the whole flange off
    # at this station, since the plate lands on the end face.
    zt = min(z_top, zi) if top_coped else None
    zb = max(z_bot, -zi) if bot_coped else None

    pts: list[tuple[float, float]] = []
    if top_coped:
        pts.append((-wy, zt))
    else:
        pts += [(hy, hz), (-hy, hz), (-hy, zi), (-wy, zi)]
    if bot_coped:
        pts += [(-wy, zb), (wy, zb)]
    else:
        pts += [(-wy, -zi), (-hy, -zi), (-hy, -hz), (hy, -hz), (hy, -zi), (wy, -zi)]
    if top_coped:
        pts.append((wy, zt))
    else:
        pts += [(wy, zi), (hy, zi)]
    return pts


def _web_window(member, x_lo: float, x_hi: float):
    """How much web there is between x_lo and x_hi, as (z_bot, z_top).

    Between the flanges normally; less where a cope has eaten into the web over
    that stretch. A cope shallower than the flange takes no web with it, so the
    window is unchanged - the flange goes, the web stays full height.
    """
    prof = member.profile
    depth = float(prof.depth_mm or 0.0)
    tf = float(prof.flange_thickness_mm or 0.0)
    hz = depth / 2.0
    lo, hi = -(hz - tf), hz - tf
    L = float(member.manufacturing_length_mm or 0.0)
    feats = member.features
    for c in (feats.cope_features if feats else None) or []:
        if not c.length_mm or not c.depth_mm:
            continue
        c_lo, c_hi = (0.0, float(c.length_mm)) if c.end == "START" else (
            L - float(c.length_mm), L)
        if x_hi < c_lo or x_lo > c_hi:
            continue
        if c.flange == "TOP":
            hi = min(hi, hz - float(c.depth_mm))
        else:
            lo = max(lo, -hz + float(c.depth_mm))
    return lo, hi


def _coped_limits(member, end: str, with_radii: bool = False):
    """Where the copes at one end cut the section back, as (z_top, z_bot).

    With ``with_radii`` the route radius of each cope comes back too, because the
    weld follows that radius round rather than turning a square corner.
    """
    feats = member.features
    copes = (feats.cope_features if feats else None) or []
    prof = member.profile
    hz = float(prof.depth_mm or 0.0) / 2.0
    z_top = z_bot = None
    r_top = r_bot = 0.0
    for c in copes:
        if c.end != end or not c.depth_mm:
            continue
        if c.flange == "TOP":
            z = hz - float(c.depth_mm)
            if z_top is None or z < z_top:
                z_top, r_top = z, float(c.radius_mm or 0.0)
        else:
            z = -hz + float(c.depth_mm)
            if z_bot is None or z > z_bot:
                z_bot, r_bot = z, float(c.radius_mm or 0.0)
    if with_radii:
        return z_top, z_bot, r_top, r_bot
    return z_top, z_bot


def _clip_polygon(poly, rect):
    """Sutherland-Hodgman clip of a closed polygon to an axis-aligned rectangle.

    The contact between an end plate and the member is the section outline *and*
    the plate's own edges where the plate is the smaller of the two, and the weld
    follows the whole of that boundary. Clipping the outline edge by edge, as
    this used to, keeps the section's contribution and silently drops the plate's
    - so a plate narrower than the flange came out welded across the flange but
    not up the two edges where it actually crosses it.
    """
    y0, y1, z0, z1 = rect
    tests = (
        (lambda p: p[0] >= y0, 0, y0),
        (lambda p: p[0] <= y1, 0, y1),
        (lambda p: p[1] >= z0, 1, z0),
        (lambda p: p[1] <= z1, 1, z1),
    )
    out = list(poly)
    for keep, axis, bound in tests:
        if not out:
            return []
        clipped: list[tuple[float, float]] = []
        for i, b in enumerate(out):
            a = out[i - 1]
            a_in, b_in = keep(a), keep(b)
            if a_in != b_in:
                span = b[axis] - a[axis]
                s = (bound - a[axis]) / span if abs(span) > 1e-12 else 0.0
                cross = (a[0] + (b[0] - a[0]) * s, a[1] + (b[1] - a[1]) * s)
                clipped.append(cross)
            if b_in:
                clipped.append(b)
        out = clipped
    # Drop the duplicate points a rectangular clip leaves at the corners.
    tidy: list[tuple[float, float]] = []
    for p in out:
        if not tidy or abs(p[0] - tidy[-1][0]) > 1e-9 or abs(p[1] - tidy[-1][1]) > 1e-9:
            tidy.append(p)
    if len(tidy) > 1 and abs(tidy[0][0] - tidy[-1][0]) < 1e-9 and             abs(tidy[0][1] - tidy[-1][1]) < 1e-9:
        tidy.pop()
    return tidy


def _clip_segment(a, b, rect):
    """Clip an axis-aligned 2D segment to a rectangle. Returns None if outside."""
    y0, y1, z0, z1 = rect
    ay, az = a
    by, bz = b
    if abs(ay - by) < 1e-6:                     # vertical in z
        if not (y0 - CONTACT_TOL_MM <= ay <= y1 + CONTACT_TOL_MM):
            return None
        lo, hi = sorted((az, bz))
        lo, hi = max(lo, z0), min(hi, z1)
        return ((ay, lo), (ay, hi)) if hi - lo >= MIN_RUN_MM else None
    if abs(az - bz) < 1e-6:                     # horizontal in y
        if not (z0 - CONTACT_TOL_MM <= az <= z1 + CONTACT_TOL_MM):
            return None
        lo, hi = sorted((ay, by))
        lo, hi = max(lo, y0), min(hi, y1)
        return ((lo, az), (hi, az)) if hi - lo >= MIN_RUN_MM else None
    return None                                 # diagonals do not occur here


def _plate_face_rect(part, i) -> tuple[float, float, float, float] | None:
    """Plate footprint in (y, z) for a plate whose thickness runs along the member."""
    locs = part.instance_placements or []
    if i >= len(locs):
        return None
    loc = locs[i]
    w = float(part.width_mm or 0.0)
    L = float(part.manufacturing_length_mm or 0.0)
    if not (w and L):
        return None
    # Which of the two runs across the member is the instance's own reference
    # direction, not a convention. A schedule prints a plate's face dimensions
    # in whichever order suits it - B19's F6 is 290 wide x 150 where its F4 is
    # 155 x 405 - and taking width to mean across the member either way clipped
    # F6's weld to a 290 x 150 window on a 150 x 300 section: four runs up the
    # web instead of twelve round the profile.
    axes = part.instance_axes or []
    ref = axes[i][1] if i < len(axes) else (0.0, 1.0, 0.0)
    across, up = (w, L) if abs(float(ref[1])) >= abs(float(ref[2])) else (L, w)
    return (loc[1] - across / 2.0, loc[1] + across / 2.0,
            loc[2] - up / 2.0, loc[2] + up / 2.0)


def reinforcement_limit(leg_mm: float) -> float:
    """Most excess weld metal a fillet of this size may carry, per ISO 5817."""
    return ISO_REINFORCEMENT_BASE_MM + ISO_REINFORCEMENT_FRACTION * float(leg_mm)


def lean_deg(part, i) -> float:
    """How far this instance leans off square to the member, in degrees.

    A stiffener set to match an opposing member is not perpendicular to the beam,
    and its thickness normal says so: square to the member it is (1, 0, 0), and
    leaning it rotates that in the x-z plane. Taken from the placement rather
    than assumed, because the placement is the only thing that knows.
    """
    axes = part.instance_axes or []
    if i >= len(axes):
        return 0.0
    nx, _ny, nz = axes[i][0]
    return math.degrees(math.atan2(abs(float(nz)), abs(float(nx))))


def corner_relief(part, root_r: float) -> tuple[str, float]:
    """How far back the plate is cut at the root corner, and by what treatment.

    A stiffener is never run square into the root fillet. It is mitred off at
    45 degrees, notched with a routed radius, or fitted round the root radius
    itself, and the weld stops at whichever of the three it is - which is what
    the fabricator meant by the corner treatment changing the weld. All three
    come to the same arithmetic, a set-back at each relieved corner; what differs
    is where the number comes from, so it is read from the part and only falls
    back to the section's fillet when the sheet has not said.
    """
    kind = part.corner_relief or "ROOT_RADIUS"
    size = part.corner_relief_mm
    if kind == "NONE":
        return "NONE", 0.0
    if size is None or size <= 0.0:
        return "ROOT_RADIUS", max(root_r, 0.0)
    return kind, float(size)


def _stiffener_rect(part, i, tw: float, lean: float = 0.0):
    """Footprint of a stiffener standing against one face of the web.

    A stiffener does not straddle the web - it lands on one face of it and runs
    outward towards the flange tip. Centring its width on the member axis, the
    way a plate that spans the whole section is centred, buries half of it
    inside the web and leaves the other half short of the tip; the weld that
    follows then runs down the middle of the web instead of along the edge of
    the plate, which is what "the geometry is not aligned" looked like.

    Returns (y0, y1, z0, z1, side), side being the web face it stands on.
    """
    locs = part.instance_placements or []
    if i >= len(locs):
        return None
    loc = locs[i]
    w = float(part.width_mm or 0.0)
    h = float(part.manufacturing_length_mm or 0.0)
    if not (w and h):
        return None
    side = -1.0 if (loc[1] or 0.0) < 0.0 else 1.0
    inner = side * tw / 2.0
    y0, y1 = sorted((inner, inner + side * w))
    # A leaning plate spans less of the depth than its own length: it is longer
    # than the gap it fills, not taller.
    reach = h * math.cos(math.radians(lean)) / 2.0
    return (y0, y1, loc[2] - reach, loc[2] + reach, side)


def _weld(idx, mark, rule, mid, direction, length, leg, note,
          leg_axis=None, leg_axis2=None):
    # ``leg`` is the real leg by the time it reaches here: generate_welds
    # converts the sheet's stated size once, at the top, because the geometry
    # below sizes the weld solid by its leg and a throat put in its place
    # draws the weld root-two too small as well as recording it wrong.
    return Weld(
        weld_id=f"{mark}-W{idx:03d}",
        weld_type="FILLET",
        leg_z_mm=round(leg, 2),
        throat_a_mm=round(leg / math.sqrt(2.0), 2),
        length_mm=round(length, 2),
        xyz=tuple(round(v, 3) for v in mid),        # midpoint, as the writer expects
        direction=tuple(round(v, 6) for v in direction),
        # The two faces the fillet's legs lie along. Without these the fillet is
        # free to rotate about the run and lands at an angle across the joint.
        leg_axis=leg_axis,
        leg_axis2=leg_axis2,
        source="DRAWING_NOTE",
        evidence=SourceEvidence(
            extraction_method="DERIVED",
            raw_value=f"{rule}: {length:.1f} mm at leg {leg:g} mm",
            note=note,
        ),
    )


#: Placement statuses that mean the part's own origin is where it belongs,
#: rather than where it was left for want of a reading.
POSITION_IS_ITS_OWN = ("STANDALONE", "LAID_OUT_FOR_VIEWING")


def on_a_member(assembly) -> bool:
    """Whether the assembly is built on a member, so that its fittings are
    placed by a station along it. A weldment drawn in three views (Voortman)
    has no such member: its parts are positioned whole in the weldment's own
    frame, where 0 along x is a position like any other."""
    main = getattr(assembly, "main_part", None) if assembly is not None else None
    return bool(main is not None and main.part_type == "MAIN_MEMBER")


def is_unplaced(part, i, on_member: bool = True) -> bool:
    """True when this instance never got a position along the member.

    A fitting is carried at the origin until its station is solved, and four of
    them left there are four copies of the same plate standing on top of one
    another at the start of the beam. Welding those lays four sets of runs at a
    station no fitting is at - and a weld, like any other feature, has to lie on
    the steel it joins. Counted rather than welded.
    """
    if part.part_type == "MAIN_MEMBER":
        return False                # the member is what the origin *is*
    status = (getattr(part, "placement_status", "") or "")
    if status.startswith(POSITION_IS_ITS_OWN):
        # A part with no member to be displaced from. ``STANDALONE`` is a part
        # drawn on its own sheet; the ELTEL rack is a set of parts laid out
        # side by side for viewing, their erection positions printed on
        # another drawing. Both put their own origin where they mean it.
        #
        # Without this exception the single-part detail sheets came out of the
        # writer with no solid at all: the plate was read, its holes placed,
        # its slot found, and then nothing was built because a rule meant for
        # fittings dumped at a member's origin was applied to a part that has
        # no member.
        return False
    locs = part.instance_placements or []
    if i >= len(locs):
        return True
    if not on_member:
        # No member to be stationed along: a part is unplaced when its reader
        # says so, or when it was left at nothing at all.
        notes = part.instance_notes or []
        if i < len(notes) and "ALONG-MEMBER POSITION UNRESOLVED" in (notes[i] or "").upper():
            return True
        return all(abs(float(v)) < 1e-9 for v in locs[i][:3])
    # Only the station along the member places a fitting. The other two
    # coordinates say where it sits *across* the section, and a plate centred
    # on a web is no more located along the beam than one left at nothing at
    # all - it is the same unknown with a crossways offset written on it.
    #
    # Read as a position, that offset built six copies of K324's P1253 in the
    # same place, which the clash check then reported six-and-twenty times
    # over. It appeared the moment the main member was identified: with the
    # column's own section finally in hand the plates could be located across
    # it, and a transverse reading started arriving for parts whose station
    # was still unknown.
    return abs(float(locs[i][0])) < 1e-9


def i_or_none(i):
    return i


def fits_between_the_flanges(part, i, member, tol_mm: float = 2.0) -> bool:
    """True when the plate lies inside the section, where a stiffener lives.

    Stated by the fabricator: stiffeners sit inside the flanges and the web. So a
    plate standing off the flange tip, or deeper than the clear depth, is not a
    stiffener however it is oriented - C11's F49 sits 125 mm off the axis on a
    240 wide section and was getting a stiffener's three runs laid against a web
    it never touches.
    """
    prof = member.profile
    if not prof or not prof.depth_mm or not prof.width_mm:
        return False
    locs = part.instance_placements or []
    if i is None or i >= len(locs):
        return False
    loc = locs[i]
    tw = float(prof.web_thickness_mm or 0.0)
    tf = float(prof.flange_thickness_mm or 0.0)
    w = float(part.width_mm or 0.0)
    h = float(part.manufacturing_length_mm or 0.0)
    if not (w and h):
        return False
    # Wide enough to reach the tip from the web, and no wider: what is tested is
    # whether the plate *fits* the space, not whether its edge was read to the
    # millimetre, because a plate's position across the member comes off a chain
    # like everything else and carries a chain's tolerance.
    if w > float(prof.width_mm) / 2.0 - tw / 2.0 + tol_mm:
        return False
    # And it must lie within the flange envelope, not stand off outside it.
    if abs(float(loc[1])) + w / 2.0 > float(prof.width_mm) / 2.0 + tol_mm:
        return False
    # Up and down: within the clear depth between the flanges - measured as the
    # plate's vertical reach, not its length. A stiffener set to match an
    # opposing member leans, and leaning makes it longer than the gap it fills.
    reach = h * math.cos(math.radians(lean_deg(part, i))) / 2.0
    clear = float(prof.depth_mm) / 2.0 - tf
    return abs(float(loc[2])) + reach <= clear + tol_mm


def fits_section_extremity(part, member, land_mm: float = MAX_WELD_LAND_MM) -> bool:
    """True when this plate covers the member's cross section end to end.

    Stated by the fabricator: a cap plate, an end plate or a baseplate fits the
    extremity of the cross-sectional area. So a plate as wide as the flange and
    as deep as the section is one of those three - allowing for the set-down that
    leaves a weld land, and for corners radiused inside the flange tips - and by
    the same rule it belongs at an end of the member, wherever it was drawn.

    A plate narrower than that is something else: a fin, a partial end plate, a
    stiffener. It may still sit at an end, and its weld is still the perimeter of
    what it touches, but nothing here says where it has to be.
    """
    prof = member.profile
    if not prof or not prof.depth_mm or not prof.width_mm:
        return False
    w = float(part.width_mm or 0.0)
    h = float(part.manufacturing_length_mm or 0.0)
    if not (w and h):
        return False
    # Either way round. Covering the extremity of the cross section is a fact
    # about the plate's two face dimensions, not about which of them the schedule
    # printed first: B19's F6 is listed PLT10*290 x 150 where F4 is PLT15*155 x
    # 405, and tested one way round only, F6 failed to be an end plate at all -
    # it was laid flat across the beam and 150 mm of it hung past the flange.
    need_w = float(prof.width_mm) - 2.0 * land_mm
    need_h = float(prof.depth_mm) - 2.0 * land_mm
    return ((w >= need_w and h >= need_h) or (h >= need_w and w >= need_h))


def bolted_to_member(part, i, member, tol_mm: float = 2.0) -> bool:
    """True when this fitting is bolted to the member rather than welded to it.

    A clip angle and an end plate both arrive full of holes, so holes alone
    decide nothing. What tells them apart is *whose* holes they are. An end
    plate is drilled for the next member along, and this member carries nothing
    to meet them - its own steel is solid where the plate lands. A clip angle's
    bolts pass through the web it sits against, so the member is drilled inside
    the fitting's own footprint. Where that is so the joint is made with bolts
    and the fabricator lays no weld at all, which is why a weld generated here
    would be metal nobody asked for.
    """
    holes = (part.features.holes if part.features else None) or []
    if not any(h for h in holes):
        return False
    locs = part.instance_placements or []
    if i >= len(locs):
        return False
    x = float(locs[i][0])

    # How much of the member the fitting covers along its length: a plate stood
    # across the member covers only its own thickness, a clip angle lying along
    # the web covers its full length.
    axes = part.instance_axes or []
    axis = axes[i][0] if i < len(axes) else (1.0, 0.0, 0.0)
    if abs(axis[0]) > 0.9:
        span = float(part.thickness_mm or 0.0)
    else:
        span = float(part.manufacturing_length_mm or 0.0)
    lo, hi = min(x, x + span) - tol_mm, max(x, x + span) + tol_mm

    member_holes = (member.features.holes if member.features else None) or []
    for h in member_holes:
        if h.face and h.face != "v":            # a flange hole is not this joint
            continue
        if h.x_mm is None:
            continue
        if lo <= float(h.x_mm) <= hi:
            return True
    return False


def classify_fitting(part, instance_index: int, member) -> str:
    """END_PLATE, STIFFENER, WEB_LAP_PLATE or COVER_PLATE, from geometry alone."""
    axes = part.instance_axes or []
    axis = axes[instance_index][0] if instance_index < len(axes) else (1.0, 0.0, 0.0)
    locs = part.instance_placements or []
    x = locs[instance_index][0] if instance_index < len(locs) else 0.0
    t = part.thickness_mm or 0.0
    L = member.manufacturing_length_mm or 0.0

    # Which way the plate's thickness runs, tested on the across-member component
    # of its own normal rather than on the along-member one. A stiffener set to
    # match an opposing member leans, and at more than about 26 degrees of lean
    # its along-member component drops below the old threshold - so a skewed
    # stiffener was being called a cover plate and welded at the flange tips.
    if abs(axis[1]) > 0.9:                      # thickness across the member
        # Flat on a web face, or out at the flange tips? The two are welded
        # nothing alike, and only the offset across the member tells them apart:
        # a lapped web plate lies a web half-thickness off the axis, a cover
        # plate half the section's width off it.
        y = locs[instance_index][1] if instance_index < len(locs) else 0.0
        tw = float((member.profile.web_thickness_mm if member.profile else 0.0) or 0.0)
        # Straddling the web line, or lying against one face of it? A gusset
        # continues the web - B19's haunch F3 is 20 mm centred on a 7.1 mm web -
        # so its own box contains the member's axis, where a lap plate's never
        # does. Called a lap plate it carried no weld at all: the lap rule looks
        # for an edge landing on a web *face*, and a gusset has none.
        lo_y, hi_y = sorted((y, y + axis[1] * t))
        if lo_y - CONTACT_TOL_MM <= 0.0 <= hi_y + CONTACT_TOL_MM:
            return "GUSSET"
        if abs(y) <= tw / 2.0 + t + CONTACT_TOL_MM:
            return "WEB_LAP_PLATE"
        return "COVER_PLATE"
    if abs(x + t) < 1.0 or abs(x - L) < 1.0:
        return "END_PLATE"
    # A plate that fits the extremity of the cross section is a cap, end or base
    # plate by the fabricator's rule - but only where it is actually at an end.
    # C11's cap plate seats on a raked cut, so it sits 20 mm inboard of the
    # nominal end: far enough to fail a test for the end itself, and it was
    # coming out welded as a stiffener with runs 14 mm outside the section. The
    # reach allows for that rake and the plate's own thickness, and no more -
    # P16 is the same size but sits at 3389 on a 5785 column, and welding it
    # round the whole section in mid-span is not the same mistake corrected, it
    # is a new one.
    if fits_section_extremity(part, member):
        prof = member.profile
        depth = float(prof.depth_mm or 0.0) if prof else 0.0
        rake = 0.0
        for cut in ((member.features.end_cuts if member.features else None) or []):
            rake = max(rake, (depth / 2.0)
                       * math.tan(math.radians(abs(float(cut.angle_deg or 0.0)))))
        reach = rake + t + 5.0
        if min(abs(x + t), abs(x - L)) <= reach:
            return "END_PLATE"
    # A stiffener is an isolated member: it stiffens the section and nothing bolts
    # to it, so it carries no bolt holes. A plate that does is a connection
    # fitting whatever its size, and giving it a stiffener's three contacts welds
    # it to steel it was never meant to touch.
    holed = bool((part.features.holes if part.features else None) or [])
    if not holed and fits_between_the_flanges(part, i_or_none(instance_index), member):
        return "STIFFENER"
    # Inside the section it is a stiffener; outside it is something else bolted
    # or welded to the outside of the member, and the stiffener rule - three
    # contacts, web and both flanges - says nothing true about it.
    return "ATTACHED_PLATE"



def _on_boundary(pt, poly, tol: float = 0.4) -> bool:
    """Is this (y, z) point on the outline's own boundary?"""
    y, z = pt
    for (ay, az), (by, bz) in zip(poly, poly[1:] + [poly[0]]):
        dy, dz = by - ay, bz - az
        span = math.hypot(dy, dz)
        if span <= 0:
            continue
        s = ((y - ay) * dy + (z - az) * dz) / (span * span)
        if not (-tol / span <= s <= 1.0 + tol / span):
            continue
        if abs((y - ay) * dz - (z - az) * dy) / span <= tol:
            return True
    return False


def fittings_on_the_joint(part, i, assembly, face_x, tol: float = CONTACT_TOL_MM):
    """Other fittings whose own face lands on this plate's joint plane.

    The fabricator's rule is about surfaces, not about parts: a weld follows the
    perimeter where two surfaces touch. So an end plate is welded to everything
    that bears on it, not only to the member behind it - B19's haunch F3 butts
    its whole 20 x 100 end onto F4 and was carrying no weld at all, because the
    rule only ever looked at the member.

    Returns each such fitting's footprint in the joint plane as
    ``(mark, y0, y1, z0, z1)``.
    """
    out = []
    main = assembly.main_part if assembly is not None else None
    for other in (assembly.parts if assembly is not None else []):
        if other is part or other is main or other.part_type != "PLATE":
            continue
        for j, loc in enumerate(other.instance_placements or []):
            if is_unplaced(other, j, on_a_member(assembly)):
                continue
            axes = other.instance_axes or []
            axis, ref = (axes[j] if j < len(axes)
                         else ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0)))
            third = (axis[1] * ref[2] - axis[2] * ref[1],
                     axis[2] * ref[0] - axis[0] * ref[2],
                     axis[0] * ref[1] - axis[1] * ref[0])
            t = float(other.thickness_mm or 0.0)
            w = float(other.width_mm or 0.0)
            Lp = float(other.manufacturing_length_mm or 0.0)
            lo, hi = [], []
            for k in range(3):
                a = loc[k] + min(0.0, axis[k] * t) - abs(ref[k]) * w / 2.0                     - abs(third[k]) * Lp / 2.0
                b = loc[k] + max(0.0, axis[k] * t) + abs(ref[k]) * w / 2.0                     + abs(third[k]) * Lp / 2.0
                lo.append(a)
                hi.append(b)
            # It bears on the plane only if one of its own faces is in it.
            if min(abs(lo[0] - face_x), abs(hi[0] - face_x)) > tol:
                continue
            out.append((other.part_mark, lo[1], hi[1], lo[2], hi[2]))
    return out


def _split_run(pa, pb, blocks, tol: float = CONTACT_TOL_MM):
    """The run with the stretches another fitting stands on taken out."""
    span = math.dist(pa, pb)
    if span <= 0:
        return []
    cuts = []
    for _mark, y0, y1, z0, z1 in blocks:
        ts = []
        for k, (a, b) in ((1, (y0, y1)), (2, (z0, z1))):
            da = pb[k] - pa[k]
            if abs(da) < 1e-9:
                if not (a - tol <= pa[k] <= b + tol):
                    ts = None
                    break
                continue
            lo, hi = sorted(((a - tol - pa[k]) / da, (b + tol - pa[k]) / da))
            ts.append((lo, hi))
        if ts is None:
            continue
        lo = max([0.0] + [a for a, _b in ts])
        hi = min([1.0] + [b for _a, b in ts])
        if hi - lo > 1e-6:
            cuts.append((lo, hi))
    if not cuts:
        return [(pa, pb)]
    cuts.sort()
    pieces, at = [], 0.0
    for lo, hi in cuts:
        if lo > at:
            pieces.append((at, lo))
        at = max(at, hi)
    if at < 1.0:
        pieces.append((at, 1.0))
    return [(tuple(pa[k] + (pb[k] - pa[k]) * a for k in range(3)),
             tuple(pa[k] + (pb[k] - pa[k]) * b for k in range(3)))
            for a, b in pieces if (b - a) * span >= MIN_RUN_MM]



def _abuts_a_fitting(point, axis_k, away, part, assembly,
                     tol: float = CONTACT_TOL_MM) -> bool:
    """Does another placed fitting fill the corner this run would sit in?

    A run is laid once. Where two fittings meet, the weld belongs to whichever
    perimeter already carries it, and a duplicate has no free quadrant left to
    occupy - it ships buried in the steel.
    """
    if assembly is None:
        return False
    probe = list(point)
    probe[axis_k] += away * tol * 2.0
    main = assembly.main_part
    for other in assembly.parts:
        if other is part or other is main or other.part_type != "PLATE":
            continue
        for j in range(len(other.instance_placements or [])):
            if is_unplaced(other, j, on_a_member(assembly)):
                continue
            lo, hi = _instance_box(other, j)
            if all(lo[k] - tol <= probe[k] <= hi[k] + tol for k in range(3)):
                return True
    return False


def generate_for_part(part, i, member, leg_mm, start_index,
                      assembly=None) -> list[Weld]:
    prof = member.profile
    if not prof or not prof.depth_mm or not prof.width_mm:
        return []
    depth = float(prof.depth_mm)
    width = float(prof.width_mm)
    tf = float(prof.flange_thickness_mm or 0.0)
    tw = float(prof.web_thickness_mm or 0.0)
    root_r = float(prof.fillet_radius_mm or 0.0)

    if is_unplaced(part, i, member is not None and member.part_type == "MAIN_MEMBER") or bolted_to_member(part, i, member):
        return []

    rule = classify_fitting(part, i, member)
    loc = (part.instance_placements or [(0.0, 0.0, 0.0)])[i]
    t = float(part.thickness_mm or 0.0)
    labels = part.instance_labels or [part.part_mark]
    label = labels[i] if i < len(labels) else part.part_mark

    welds: list[Weld] = []
    n = start_index

    if rule in ("END_PLATE", "STIFFENER"):
        rect = _plate_face_rect(part, i)
        if rect is None:
            return []
        # The joint plane is the plate face that bears on the member.
        face_x = loc[0] + t if loc[0] < 0 else loc[0]
        if rule == "STIFFENER":
            face_x = loc[0]

        if rule == "END_PLATE":
            # The weld follows the member's whole section perimeter - both
            # flange faces across their full width, all four flange tips, all
            # four flange undersides and both web faces. It is not clipped to
            # the plate's footprint.
            #
            # Clipping was wrong twice over. The plate is routinely smaller
            # than the section - set down to leave a weld land, and radiused at
            # the corners so it sits inside the flange tips - and the weld runs
            # the profile regardless: the land is where the weld goes, not where
            # it stops. Clipping also broke one perimeter into short per-edge
            # runs, which is why B35 came out with 24 end-plate welds instead of
            # one perimeter per plate.
            note = ("end plate: fillet around the full section perimeter, "
                    "root radii deducted")
            # Which end the plate is on decides which copes are in its way.
            L = float(member.manufacturing_length_mm or 0.0)
            end = "START" if abs(loc[0] + t) < 1.0 or abs(loc[0]) < 1.0 else "FINISH"
            z_top, z_bot, r_top, r_bot = _coped_limits(member, end, with_radii=True)
            if z_top is not None or z_bot is not None:
                note = ("end plate at a coped end: fillet around the perimeter of "
                        "what is left of the section")
            outline = _section_outline(depth, width, tf, tw, z_top, z_bot)

            # Two different shortfalls, and only one of them stops a weld.
            #
            # A set-down - the land, or a radiused corner tucked inside the
            # flange tip - is deliberate: the plate is a little smaller than the
            # section so the weld has somewhere to run out. The perimeter still
            # runs the profile there, so the footprint is opened up by the land
            # before anything is clipped.
            #
            # A plate that simply is not there is another matter. B50's extended
            # plate stands 65 mm high and leaves the bottom flange bare over
            # 60 mm; running the perimeter across that welds steel to air.
            y0, y1, z0, z1 = rect
            land_top = part.weld_land_top_mm or 0.0
            land_bot = part.weld_land_bottom_mm or 0.0
            # A set-down leaves no steel to weld to above the plate's edge, so
            # the contact stops there and the perimeter closes across the plate's
            # own edge instead. Running it out over the land - as it did - hangs
            # the run in the air above the plate: B19's F4 stops 5 mm down from
            # the top of the section and its top runs were floating at 150.
            #
            # The land is still where the weld runs out. It is the fillet that
            # fills it, not a run laid on steel that is not there.
            if land_top or land_bot:
                note += (f"; set down {land_top:g} top and {land_bot:g} bottom, "
                         "so the perimeter closes on the plate's own edge")
            rect = (y0, y1, z0, z1)

            # A run that dies into a root fillet is short of the sharp corner by
            # half the fillet's own shortening, at each end that meets one. Taken
            # off per run rather than per root end - as it was - it comes off
            # twice over on the web and once on a flange face that never meets a
            # fillet at all.
            corner = (2.0 * root_r - math.pi * root_r / 2.0) / 2.0 if root_r > 0 else 0.0
            zi = depth / 2.0 - tf
            wy = tw / 2.0

            # A cap plate seated on a raked cut lies in the cut plane, not square
            # to the member, and the contact is the section as it appears on that
            # plane - stretched up the rake by 1/cos, and running away from the
            # member as it climbs. Laid square, C11's cap plate put all twelve of
            # its runs through the steel or in the air beside it.
            axes = part.instance_axes or []
            nrm = axes[i][0] if i < len(axes) else (1.0, 0.0, 0.0)
            # The joint follows the *member's* cut, not the plate's thickness
            # axis. At a start end the plate's axis points into the member, so
            # taking the rake from it mirrors the joint plane about the vertical
            # and every run lands inside the steel - B10's F22 was buried that
            # way while its twin at the finish end was fine.
            for _c in ((member.features.end_cuts if member.features else None) or []):
                if _c.end != end or not _c.normal:
                    continue
                cn = tuple(float(v) for v in _c.normal)
                if abs(cn[0]) > 1e-6:
                    nrm = cn
                break
            nx, _ny, nz = (float(v) for v in nrm)
            cos_t = abs(nx) if abs(nx) > 1e-6 else 1.0
            raked = abs(nz) > 1e-6 and abs(nx) > 1e-6
            if raked:
                note += f", seated on a cut raked {math.degrees(math.atan2(abs(nz), abs(nx))):.2f} deg"
                outline = [(y, loc[2] + (z - loc[2]) / cos_t) for y, z in outline]

            def _to3(y, zp):
                """A point in the plate's plane, back on the member in 3-D."""
                z = loc[2] + (zp - loc[2]) * cos_t
                x = face_x - nz * (z - loc[2]) / nx if raked else face_x
                return (x, y, z)

            # The contact itself, section against plate, as one closed boundary.
            contact = _clip_polygon(outline, rect)
            if len(contact) < 3:
                return []
            edges = list(zip(contact, contact[1:] + [contact[0]]))

            # A cope is routed round, not cut square, and the weld follows that
            # radius: each corner where the cut across the web meets the web's own
            # face replaces 2r of straight with a quarter arc. So the straight
            # runs stop at the tangent points and the arc is laid as its own run -
            # the same treatment the root radius gets, and for the same reason.
            cope_corner = {}
            if z_top is not None and r_top > 0:
                cope_corner[round(min(z_top, zi), 4)] = r_top
            if z_bot is not None and r_bot > 0:
                cope_corner[round(max(z_bot, -zi), 4)] = r_bot

            def _at_cope(p):
                z = loc[2] + (p[1] - loc[2]) * cos_t if raked else p[1]
                return (cope_corner.get(round(z, 4), 0.0)
                        if abs(abs(p[0]) - wy) < 1e-6 else 0.0)

            def _at_root(p):
                # Measured on the section, not on the stretched copy of it. The
                # outline is stretched up the rake before clipping, which moves
                # every root corner off the value this test knows - so the whole
                # deduction was silently skipped on a raked end.
                z = loc[2] + (p[1] - loc[2]) * cos_t
                return abs(abs(p[0]) - wy) < 1e-6 and abs(abs(z) - zi) < 1e-4

            # Everything else bearing on this same plane. A weld follows the
            # perimeter where two surfaces touch, so these both interrupt the
            # member's own runs and bring contacts of their own.
            blocks = fittings_on_the_joint(part, i, assembly, face_x)

            for (ay, az), (by, bz) in edges:
                pa, pb = _to3(ay, az), _to3(by, bz)
                span = math.dist(pa, pb)
                if span <= 0:
                    continue
                dx, dy, dz = ((pb[0] - pa[0]) / span, (pb[1] - pa[1]) / span,
                              (pb[2] - pa[2]) / span)
                # Test the clipped ends themselves. Pairing them back to the
                # original endpoints looks safer and is not: _clip_segment
                # returns its ends sorted, so on half the edges the pairing is
                # reversed and the deduction is silently skipped. A clipped end
                # only ever lands on a root corner by being one - the clip
                # boundaries are the plate's edges, which are nowhere near.
                head = _at_root((ay, az))
                tail = _at_root((by, bz))
                # The root fillet is stretched up the rake with everything else,
                # so a run that climbs loses a stretched deduction; one running
                # across the section loses the plain one.
                climbs = abs(az - bz) > abs(ay - by)
                corner_here = corner / cos_t if climbs else corner
                # A cope's radius takes its own bite out of each end that meets
                # one, over and above any root fillet.
                r_head, r_tail = _at_cope((ay, az)), _at_cope((by, bz))
                length = (span - (head + tail) * corner_here
                          - (r_head + r_tail))
                if length < MIN_RUN_MM:
                    continue
                shift = ((head - tail) * corner_here + (r_head - r_tail)) / 2.0
                mid = tuple((pa[k] + pb[k]) / 2.0 + (dx, dy, dz)[k] * shift
                            for k in range(3))
                # The fillet's legs: one along the plate's face, which is the
                # thickness normal, and one across the member's surface, square
                # to the run. On a square end this is the (1,0,0) and (0,-dz,dy)
                # it always was; on a raked one it follows the cut.
                leg2 = (nrm[1] * dz - nrm[2] * dy,
                        nrm[2] * dx - nrm[0] * dz,
                        nrm[0] * dy - nrm[1] * dx)
                # Where another fitting stands on this run, the run stops at
                # it and picks up the far side. Left whole, B19's flange-face
                # run had the haunch sitting on a third of it, and the quadrant
                # sampling - which judges the run as one - then turned the whole
                # leg up into the flange to get clear of it.
                head_pt = tuple(mid[k] - (dx, dy, dz)[k] * length / 2.0
                                for k in range(3))
                tail_pt = tuple(mid[k] + (dx, dy, dz)[k] * length / 2.0
                                for k in range(3))
                for qa, qb in _split_run(head_pt, tail_pt, blocks):
                    seg = math.dist(qa, qb)
                    if seg < MIN_RUN_MM:
                        continue
                    n += 1
                    welds.append(_weld(
                        n, label, rule,
                        tuple((qa[k] + qb[k]) / 2.0 for k in range(3)),
                        (dx, dy, dz), seg, leg_mm,
                        note + ("" if seg >= length - 0.1
                                else "; stopped off at a fitting standing on it"),
                        leg_axis=tuple(float(v) for v in nrm), leg_axis2=leg2,
                    ))

            # And the perimeter of each fitting that bears on the plate. Its
            # own outline is the contact, less any edge that lies on the
            # member's outline - there the member's run has already been laid,
            # and laying a second on top of it is the same weld counted twice.
            for mark, by0, by1, bz0, bz1 in blocks:
                corners = [(by0, bz0), (by1, bz0), (by1, bz1), (by0, bz1)]
                for ca, cb in zip(corners, corners[1:] + [corners[:1][0]]):
                    if _on_boundary(ca, outline) and _on_boundary(cb, outline):
                        continue
                    pa, pb = _to3(*ca), _to3(*cb)
                    seg = math.dist(pa, pb)
                    if seg < MIN_RUN_MM:
                        continue
                    dx2, dy2, dz2 = ((pb[k] - pa[k]) / seg for k in range(3))
                    n += 1
                    welds.append(_weld(
                        n, label, rule,
                        tuple((pa[k] + pb[k]) / 2.0 for k in range(3)),
                        (dx2, dy2, dz2), seg, leg_mm,
                        f"end plate: fillet round where {mark} bears on it",
                        leg_axis=tuple(float(v) for v in nrm),
                        leg_axis2=(nrm[1] * dz2 - nrm[2] * dy2,
                                   nrm[2] * dx2 - nrm[0] * dz2,
                                   nrm[0] * dy2 - nrm[1] * dx2),
                    ))

            # One run per cope corner for the arc itself, so the weld is
            # continuous round the radius instead of stopping either side of it.
            for z_corner, radius in sorted(cope_corner.items()):
                for y_side in (-wy, wy):
                    arc = math.pi * radius / 2.0
                    if arc < MIN_RUN_MM:
                        continue
                    zp = (loc[2] + (z_corner - loc[2]) / cos_t) if raked else z_corner
                    px, py, pz = _to3(y_side, zp)
                    n += 1
                    welds.append(_weld(
                        n, label, rule,
                        (px, py + (radius / 2.0) * (1.0 if y_side > 0 else -1.0),
                         pz - radius / 2.0),
                        (0.0, 1.0 if y_side > 0 else -1.0, -1.0), arc, leg_mm,
                        f"{note}; round the {radius:g} mm cope radius",
                        leg_axis=tuple(float(v) for v in nrm),
                        leg_axis2=(0.0, 0.0, 1.0),
                    ))
            return welds

        # STIFFENER: the weld is the perimeter of the *contact*, and a stiffener
        # touches the member on three edges only - down the web, and out along
        # each flange. The fourth edge stands at the flange tip against nothing,
        # so it carries no run. Each run stops short of the root radius, where
        # the plate is snipped clear of the fillet.
        tilt = lean_deg(part, i)
        srect = _stiffener_rect(part, i, tw, tilt)
        if srect is None:
            return []
        y0, y1, z0, z1, side = srect
        y_web = y0 if side > 0 else y1          # the edge lying on the web face
        y_out = y1 if side > 0 else y0          # the free edge, towards the tip
        flange_inner = depth / 2.0 - tf
        relief, back = corner_relief(part, root_r)
        cut = {"MITRE": "stopping at the mitre",
               "RADIUS": "stopping at the notch radius",
               "NONE": "run into the corner",
               "ROOT_RADIUS": "stopping at the root radius"}[relief]

        # Both faces of the plate, always. A stiffener welded down one side only
        # is half a joint: the fabricator lays each of these runs twice, once
        # either side of the plate.
        faces = (loc[0], loc[0] + t)

        for face_x, z_sign in [(fx, zs) for fx in faces for zs in (1.0, -1.0)]:
            z = z_sign * flange_inner
            # Only where the plate actually reaches that flange. A part-height
            # stiffener has one flange contact, not two, and the missing one is
            # not a short run - it is no run.
            if not (z0 - CONTACT_TOL_MM <= z <= z1 + CONTACT_TOL_MM):
                continue
            start = y_web + side * back
            run = abs(y_out - start)
            if run < MIN_RUN_MM:
                continue
            # A plate set on the skew meets the flange with its square end, so
            # the two are not flush: a wedge opens across the thickness, on the
            # leading side at one flange and the trailing side at the other. Up
            # to the close-contact limit that is still a fillet; past it the gap
            # is filled, and the weld is bigger by what it has to bridge.
            gap = t * math.tan(math.radians(tilt))
            flange_leg = leg_mm
            flange_note = f"stiffener: run along the flange to the outer edge, {cut}"
            blocked = None
            if tilt > MAX_SKEW_DEG:
                # Past the limit the wedge is not something a fillet closes. The
                # run is still reported, so the joint is not lost, but it is
                # marked as wanting a preparation rather than a bigger fillet.
                flange_note = (f"stiffener {tilt:.1f} deg off square, past the "
                               f"{MAX_SKEW_DEG:g} deg a fillet covers: joint needs "
                               f"a preparation, not a larger leg - {cut}")
                blocked = "JOINT_ANGLE_BEYOND_FILLET_LIMIT_PREPARATION_REQUIRED"
            elif gap > CLOSE_CONTACT_MM:
                flange_leg = leg_mm + gap
                flange_note = (f"stiffener on the skew ({tilt:.1f} deg): the square "
                               f"end opens a {gap:.1f} mm wedge against the flange, "
                               f"filled - {cut}")
                if gap > reinforcement_limit(leg_mm):
                    blocked = "FILL_EXCEEDS_ISO_5817_REINFORCEMENT_MAXIMUM"
            n += 1
            welds.append(_weld(
                n, label, rule, (face_x, (start + y_out) / 2.0, z),
                (0.0, 1.0, 0.0), run, flange_leg, flange_note,
                leg_axis=(1.0, 0.0, 0.0), leg_axis2=(0.0, 0.0, -z_sign),
            ))
            if blocked:
                welds[-1].block_reason = blocked
                welds[-1].validation_status = ReleaseState.REVIEW_REQUIRED

        # Down the web, over whatever the plate and the clear depth share. Taking
        # the clear depth alone welds a part-height stiffener to air above it;
        # taking the plate alone runs the weld into the root fillet.
        lo = max(z0, -flange_inner + back)
        hi = min(z1, flange_inner - back)
        if hi - lo >= MIN_RUN_MM:
            for fx in faces:
                n += 1
                welds.append(_weld(
                    n, label, rule, (fx, y_web, (lo + hi) / 2.0),
                    (0.0, 0.0, 1.0), hi - lo, leg_mm,
                    f"stiffener: run down the web, {cut} at each end",
                    leg_axis=(1.0, 0.0, 0.0), leg_axis2=(0.0, side, 0.0),
                ))
        return welds

    elif rule == "WEB_LAP_PLATE":
        # A plate lying flat on the web is welded round the edges that lie over
        # the web - and only those. Where the web has ended, or a cope has cut it
        # back, the plate is over fresh air and that edge carries nothing: the
        # sketched plate laps the coped end of a beam and is welded on three
        # edges, the fourth hanging past the end of the web with the bolts in it.
        note = ("web lap plate: fillet round the edges of the plate that lie "
                "over the web")
        run_len = float(part.width_mm or 0.0)           # along the member
        half = float(part.manufacturing_length_mm or 0.0) / 2.0
        if not (run_len and half):
            return []
        x0, x1 = loc[0], loc[0] + run_len
        z0, z1 = loc[2] - half, loc[2] + half
        side = -1.0 if loc[1] < 0 else 1.0
        y_face = side * tw / 2.0
        L = float(member.manufacturing_length_mm or 0.0)

        z_bot, z_top = _web_window(member, max(x0, 0.0), min(x1, L))
        xa, xb = max(x0, 0.0), min(x1, L)
        za, zb = max(z0, z_bot), min(z1, z_top)

        for x_edge in (x0, x1):                         # the two upright edges
            if not (-CONTACT_TOL_MM <= x_edge <= L + CONTACT_TOL_MM):
                continue                                # past the end of the web
            if zb - za < MIN_RUN_MM:
                continue
            n += 1
            away = -1.0 if x_edge <= (x0 + x1) / 2.0 else 1.0
            welds.append(_weld(
                n, label, rule, (x_edge, y_face, (za + zb) / 2.0),
                (0.0, 0.0, 1.0), zb - za, leg_mm, note,
                leg_axis=(0.0, side, 0.0), leg_axis2=(away, 0.0, 0.0),
            ))
        for z_edge in (z0, z1):                         # the two edges along it
            if not (z_bot - CONTACT_TOL_MM <= z_edge <= z_top + CONTACT_TOL_MM):
                continue                                # over the cope, not the web
            if xb - xa < MIN_RUN_MM:
                continue
            n += 1
            away = -1.0 if z_edge <= (z0 + z1) / 2.0 else 1.0
            welds.append(_weld(
                n, label, rule, ((xa + xb) / 2.0, y_face, z_edge),
                (1.0, 0.0, 0.0), xb - xa, leg_mm, note,
                leg_axis=(0.0, side, 0.0), leg_axis2=(0.0, 0.0, away),
            ))
        return welds

    elif rule == "GUSSET":
        # A gusset stiffener continues the web past a flange. Every surface it
        # touches is welded, at the minimum size - the fabricator's rule stated
        # plainly - so each face of the plate that lands on a face of the section
        # contributes the whole perimeter of the patch the two share.
        note = "gusset stiffener: fillet round every surface it contacts"
        lo, hi = _instance_box(part, i)
        faces = [(1, width / 2.0), (1, -width / 2.0),          # flange tips
                 (1, tw / 2.0), (1, -tw / 2.0),                # web faces
                 (2, depth / 2.0), (2, -depth / 2.0),          # flange outsides
                 (2, depth / 2.0 - tf), (2, -(depth / 2.0 - tf))]
        for k, plane in faces:
            if min(abs(lo[k] - plane), abs(hi[k] - plane)) > CONTACT_TOL_MM:
                continue
            span = [a for a in range(3) if a != k]
            # The patch the two share, and its perimeter.
            for m in span:
                other = [a for a in span if a != m][0]
                length = hi[m] - lo[m]
                if length < MIN_RUN_MM:
                    continue
                for edge in (lo[other], hi[other]):
                    mid = [0.0, 0.0, 0.0]
                    mid[k] = plane
                    mid[m] = (lo[m] + hi[m]) / 2.0
                    mid[other] = edge
                    away = -1.0 if edge <= (lo[other] + hi[other]) / 2.0 else 1.0
                    # Where the gusset butts another fitting, that fitting's own
                    # perimeter already lays this run. Laid twice, the second
                    # copy has nowhere to sit and ends up inside the plate -
                    # B19's F3 met F4 that way.
                    if _abuts_a_fitting(tuple(mid), other, away, part, assembly):
                        continue
                    n += 1
                    welds.append(_weld(
                        n, label, rule, tuple(mid),
                        tuple(1.0 if a == m else 0.0 for a in range(3)),
                        length, leg_mm, note,
                        leg_axis=tuple(1.0 if a == k else 0.0 for a in range(3)),
                        leg_axis2=tuple(away if a == other else 0.0
                                        for a in range(3)),
                    ))
        return welds

    elif rule == "ATTACHED_PLATE":
        # A fitting bolted to the next member along and welded to this one. What
        # holds it is the edge that lands on a face of the section, so that edge
        # is found rather than assumed: a plate standing off the flange tip bears
        # on the tip, one against the web bears on the web. Where no edge lands
        # on a face there is nothing to weld and nothing is emitted.
        note = "attached plate: fillet along the edge that lands on the member"
        rect = _plate_face_rect(part, i)
        axes = part.instance_axes or []
        axis, ref = (axes[i] if i < len(axes) else ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0)))
        third = (axis[1] * ref[2] - axis[2] * ref[1],
                 axis[2] * ref[0] - axis[0] * ref[2],
                 axis[0] * ref[1] - axis[1] * ref[0])
        t = float(part.thickness_mm or 0.0)
        w = float(part.width_mm or 0.0)
        Lp = float(part.manufacturing_length_mm or 0.0)
        lo = [loc[k] + min(0.0, axis[k] * t) - abs(ref[k]) * w / 2.0
              - abs(third[k]) * Lp / 2.0 for k in range(3)]
        hi = [loc[k] + max(0.0, axis[k] * t) + abs(ref[k]) * w / 2.0
              + abs(third[k]) * Lp / 2.0 for k in range(3)]

        # The faces of the section a fitting can land on, each with how far the
        # member's own steel reaches across that face. A weld needs two surfaces:
        # where the plate runs on past the member - C11's P16 reaches 216 mm out
        # of a section whose flange stops at 120 - the run terminates at the
        # member's edge rather than carrying on into free air.
        zi = depth / 2.0 - tf
        L_m = float(member.manufacturing_length_mm or 0.0)
        faces = [
            # flange tips: only where the flange metal actually is
            (1, width / 2.0, {0: (0.0, L_m), 2: (zi, depth / 2.0)}),
            (1, -width / 2.0, {0: (0.0, L_m), 2: (zi, depth / 2.0)}),
            # web faces: between the flanges
            (1, tw / 2.0, {0: (0.0, L_m), 2: (-zi, zi)}),
            (1, -tw / 2.0, {0: (0.0, L_m), 2: (-zi, zi)}),
            # flange outsides
            (2, depth / 2.0, {0: (0.0, L_m), 1: (-width / 2.0, width / 2.0)}),
            (2, -depth / 2.0, {0: (0.0, L_m), 1: (-width / 2.0, width / 2.0)}),
            # flange insides - the face a plate between the flanges bears on.
            # Missing from this list, C11's P16 was welded along the web and to
            # neither flange: two runs where the joint has six.
            (2, zi, {0: (0.0, L_m), 1: (-width / 2.0, width / 2.0)}),
            (2, -zi, {0: (0.0, L_m), 1: (-width / 2.0, width / 2.0)}),
        ]
        for k, plane, reach in faces:
            for edge in (lo[k], hi[k]):
                if abs(edge - plane) > CONTACT_TOL_MM:
                    continue
                span_axes = [a for a in range(3) if a != k]
                # The contact is the plate's footprint clipped to the member's
                # own reach across this face. A flange tip is only a surface
                # where the flange metal is, so |z| is banded, not open.
                seg = {}
                for a in span_axes:
                    a_lo, a_hi = lo[a], hi[a]
                    if a in reach:
                        r_lo, r_hi = reach[a]
                        a_lo, a_hi = max(a_lo, r_lo), min(a_hi, r_hi)
                    seg[a] = (a_lo, a_hi)
                if any(seg[a][1] - seg[a][0] <= 0.0 for a in span_axes):
                    continue                       # nothing in contact at all
                run_axis = max(span_axes, key=lambda a: seg[a][1] - seg[a][0])
                other = [a for a in span_axes if a != run_axis][0]
                length = seg[run_axis][1] - seg[run_axis][0]
                if length < MIN_RUN_MM:
                    continue
                direction = tuple(1.0 if a == run_axis else 0.0 for a in range(3))
                # One run either side of the plate across its thickness.
                for face in (lo[other], hi[other]):
                    mid = [0.0, 0.0, 0.0]
                    mid[k] = plane
                    mid[run_axis] = (seg[run_axis][0] + seg[run_axis][1]) / 2.0
                    mid[other] = face
                    n += 1
                    welds.append(_weld(
                        n, label, rule, tuple(mid), direction, length, leg_mm, note,
                        leg_axis=tuple(1.0 if a == k else 0.0 for a in range(3)),
                        leg_axis2=tuple(1.0 if a == other else 0.0 for a in range(3)),
                    ))
        return welds

    else:  # COVER_PLATE
        # The plate lands on the flange tips, outboard of them, so the joint is a
        # T: the flange butts into the plate's face. The weld is the perimeter of
        # what the two actually touch - the flange tip is a narrow strip, not a
        # face, and the plate laps across it. Each strip is intersected with the
        # plate's own footprint and every edge of that patch with steel standing
        # on both sides of it carries a run: the corner under the flange, the
        # plate's own edge where the tip runs on past it, and the plate's two
        # ends where the flange runs on past them. An edge where one body simply
        # stops flush with the other is no corner and carries nothing.
        note = "cover plate: fillet round the contact between the flange tip and the plate"
        run_len = float(part.width_mm or 0.0)          # along the member
        plate_half = float(part.manufacturing_length_mm or 0.0) / 2.0
        y_face = loc[1]                                 # the face against the tip
        side = 1.0 if y_face >= 0.0 else -1.0           # outboard is +side
        xa, xb = loc[0] - run_len / 2.0, loc[0] + run_len / 2.0
        za_p, zb_p = loc[2] - plate_half, loc[2] + plate_half
        L = float(member.manufacturing_length_mm or 0.0)
        for z_sign in (1.0, -1.0):
            # The flange tip strip, and the part of it the plate covers.
            s_lo, s_hi = sorted((z_sign * (depth / 2.0 - tf), z_sign * depth / 2.0))
            za, zb = max(za_p, s_lo), min(zb_p, s_hi)
            if zb - za < CONTACT_TOL_MM:
                continue                                # plate does not reach it
            # Along the flange: the corner under it, and the plate's own edge
            # where the tip carries on past that edge.
            for z_edge in (za, zb):
                inner = abs(z_edge) <= (depth / 2.0 - tf) + CONTACT_TOL_MM
                if not inner and z_edge >= s_hi - CONTACT_TOL_MM and z_sign > 0:
                    continue                            # plate flush with the tip
                if not inner and z_edge <= s_lo + CONTACT_TOL_MM and z_sign < 0:
                    continue
                if xb - xa < MIN_RUN_MM:
                    continue
                # Which way the steel stands off this edge, for the leg.
                away = 1.0 if z_edge <= (za + zb) / 2.0 else -1.0
                away *= 1.0 if inner else -1.0
                n += 1
                welds.append(_weld(
                    n, label, rule, ((xa + xb) / 2.0, y_face, z_edge),
                    (1.0, 0.0, 0.0), xb - xa, leg_mm, note,
                    leg_axis=(0.0, side, 0.0),
                    leg_axis2=(0.0, 0.0, z_sign * away),
                ))
            # Across the member: the plate's two ends, where the flange runs on.
            for x_edge in (xa, xb):
                if min(abs(x_edge), abs(L - x_edge)) <= CONTACT_TOL_MM:
                    continue                            # flush with the member end
                if zb - za < MIN_RUN_MM:
                    continue
                away = 1.0 if x_edge >= (xa + xb) / 2.0 else -1.0
                n += 1
                welds.append(_weld(
                    n, label, rule, (x_edge, y_face, (za + zb) / 2.0),
                    (0.0, 0.0, 1.0), zb - za, leg_mm, note,
                    leg_axis=(0.0, side, 0.0), leg_axis2=(away, 0.0, 0.0),
                ))

    return welds



def _instance_box(part, j):
    """This instance's box in member coordinates."""
    loc = (part.instance_placements or [(0.0, 0.0, 0.0)])[j]
    axes = part.instance_axes or []
    axis, ref = (axes[j] if j < len(axes) else ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0)))
    third = (axis[1] * ref[2] - axis[2] * ref[1],
             axis[2] * ref[0] - axis[0] * ref[2],
             axis[0] * ref[1] - axis[1] * ref[0])
    t = float(part.thickness_mm or 0.0)
    w = float(part.width_mm or 0.0)
    Lp = float(part.manufacturing_length_mm or 0.0)
    lo = [loc[k] + min(0.0, axis[k] * t) - abs(ref[k]) * w / 2.0
          - abs(third[k]) * Lp / 2.0 for k in range(3)]
    hi = [loc[k] + max(0.0, axis[k] * t) + abs(ref[k]) * w / 2.0
          + abs(third[k]) * Lp / 2.0 for k in range(3)]
    return lo, hi


def close_proximity_welds(assembly, member, leg_mm, start_index) -> list[Weld]:
    """Weld a fitting that comes up close against a stiffener.

    The fabricator's rule: where an object comes within 0 to 4 mm of a
    stiffener, the contact surface is welded, at the same size as that
    stiffener's own weld to the web. A gap of a millimetre or two is a fit-up
    allowance, not a decision to leave the joint free - B19's cantilever plate
    F11 lands 2.4 mm off the stiffener F20 that carries it, and taken as "not
    touching" it was carrying nothing across that joint.

    The run is the perimeter of the surface the two actually face across, and
    only the two axes they overlap in provide it.
    """
    welds: list[Weld] = []
    n = start_index
    main = assembly.main_part
    placed = []
    for part in assembly.parts:
        if part is main or part.part_type != "PLATE":
            continue
        for j in range(len(part.instance_placements or [])):
            if is_unplaced(part, j, on_a_member(assembly)):
                continue
            placed.append((part, j, classify_fitting(part, j, member)))

    for a, (pa, ja, rule_a) in enumerate(placed):
        if rule_a != "STIFFENER":
            continue
        for b, (pb, jb, _rule_b) in enumerate(placed):
            if b == a or pb is pa:
                continue
            lo_a, hi_a = _instance_box(pa, ja)
            lo_b, hi_b = _instance_box(pb, jb)
            gaps = [max(lo_a[k] - hi_b[k], lo_b[k] - hi_a[k]) for k in range(3)]
            facing = [k for k in range(3) if gaps[k] > CONTACT_TOL_MM]
            if len(facing) != 1:
                continue                      # apart in two axes, or overlapping
            k = facing[0]
            if not (0.0 <= gaps[k] <= CLOSE_CONTACT_MM):
                continue
            plane = (max(lo_a[k], lo_b[k]) + min(hi_a[k], hi_b[k])) / 2.0
            span = [(max(lo_a[m], lo_b[m]), min(hi_a[m], hi_b[m]))
                    for m in range(3)]
            others = [m for m in range(3) if m != k]
            if any(span[m][1] - span[m][0] < MIN_RUN_MM for m in others):
                continue
            label_a = (pa.instance_labels or [pa.part_mark])[ja]
            label_b = (pb.instance_labels or [pb.part_mark])[jb]
            note = (f"{label_b} stands {gaps[k]:.1f} mm off the stiffener "
                    f"{label_a}: welded to the contact surface at the "
                    "stiffener's own leg")
            m0, m1 = others
            for m, fixed in ((m0, m1), (m1, m0)):
                for edge in span[fixed]:
                    mid = [0.0, 0.0, 0.0]
                    mid[k] = plane
                    mid[m] = (span[m][0] + span[m][1]) / 2.0
                    mid[fixed] = edge
                    length = span[m][1] - span[m][0]
                    if length < MIN_RUN_MM:
                        continue
                    n += 1
                    welds.append(_weld(
                        n, label_b, "CLOSE_PROXIMITY_TO_A_STIFFENER",
                        tuple(mid),
                        tuple(1.0 if q == m else 0.0 for q in range(3)),
                        length, leg_mm, note,
                        leg_axis=tuple(1.0 if q == k else 0.0 for q in range(3)),
                        leg_axis2=tuple(1.0 if q == fixed else 0.0 for q in range(3)),
                    ))
    return welds


def generate_welds(assembly, size_mm: float = 4.0,
                   size_kind: str = "a") -> dict:
    """Build every weld in the assembly from the rules above.

    ``size_kind`` is the ISO 2553 letter the drawing used: ``a`` for the
    design throat, ``z`` for the leg. It is not a detail - they differ by
    root two, the throat is the dimension that carries the load, and reading
    "a=4" as a leg specified every weld here about thirty per cent under.

    Converted once, here, into the leg the geometry below works in.
    """
    from .weld_symbols import fillet_sizes

    _throat, leg_mm = fillet_sizes(size_kind, size_mm)
    member = assembly.main_part
    if not member:
        # The same shape as a run that found welds. A caller reading a
        # short dict for "no main member" and a long one for every other
        # outcome has to know which it got, and the CLI did not: fifteen
        # of nineteen BEAM sheets wrote their IFC and then died printing
        # the weld line, which reads as a conversion that failed.
        return {"welds": 0, "by_rule": {}, "bolted_fittings": 0,
                "unplaced_fittings": [], "total_length_mm": 0.0,
                "leg_mm": leg_mm}

    out: list[Weld] = []
    by_rule: dict[str, int] = {}
    bolted = 0
    unplaced = 0
    for part in assembly.parts:
        if part is member or part.part_type != "PLATE":
            continue
        for i in range(len(part.instance_placements or [])):
            if is_unplaced(part, i, on_a_member(assembly)):
                unplaced += 1
                continue
            if bolted_to_member(part, i, member):
                bolted += 1
                continue
            rule = classify_fitting(part, i, member)
            made = generate_for_part(part, i, member, leg_mm, len(out),
                                     assembly=assembly)
            out.extend(made)
            by_rule[rule] = by_rule.get(rule, 0) + len(made)

    # Fittings that come up close against a stiffener without quite touching.
    near = close_proximity_welds(assembly, member, leg_mm, len(out))
    if near:
        out.extend(near)
        by_rule["CLOSE_PROXIMITY_TO_A_STIFFENER"] = len(near)

    assembly.welds = out
    return {
        "welds": len(out),
        "by_rule": by_rule,
        # Counted, not dropped: a fitting that carries no weld should be seen to
        # carry none on purpose.
        "bolted_fittings": bolted,
        # Fittings whose station along the member was never solved. They exist on
        # the sheet, so they are reported, not dropped - but nothing is welded at
        # a position nobody has proven.
        "unplaced_fittings": unplaced,
        "total_length_mm": round(sum(w.length_mm or 0.0 for w in out), 1),
        "leg_mm": leg_mm,
    }
