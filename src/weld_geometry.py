"""Fillet weld geometry that lies on a joint instead of inside it.

A model export typically stores a weld as deposited metal that interpenetrates
the parts it joins - Tekla's B50 welds sit 57-68 % inside the member. That is
faithful to the source but wrong for an assembly view, where the weld should read
as a fillet sitting in the re-entrant corner, touching both parts and entering
neither.

The hard part is not the triangle, it is knowing which of the four quadrants
around the joint line is the free one. Guessing a perpendicular buries the weld
in a part. Here the assembly's own solids are sampled and the quadrant with no
penetration is chosen, so the answer is measured rather than assumed.
"""

from __future__ import annotations

import math

from .weld_rules import is_unplaced, on_a_member

SAMPLES_PER_EDGE = 5
SURFACE_TOL_MM = 0.35


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _mul(a, k):
    return (a[0] * k, a[1] * k, a[2] * k)


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])


def _norm(a):
    n = math.sqrt(a[0] ** 2 + a[1] ** 2 + a[2] ** 2)
    return (a[0] / n, a[1] / n, a[2] / n) if n > 1e-9 else (1.0, 0.0, 0.0)


def build_material_tester(assembly, tol: float = SURFACE_TOL_MM):
    """Predicate: is this assembly-local point inside any part's material?

    The member is tested against its real I outline rather than its bounding box,
    so the space between the flanges counts as free - which is exactly where most
    fillets live.
    """
    main = assembly.main_part
    # Each plate as a slab in its own frame, not an axis-aligned box. A cap plate
    # seated on a raked cut is not square to anything, and its bounding box
    # swallows the whole cut region - every weld sitting correctly on that cut
    # then reads as buried inside the plate.
    slabs: list[tuple[tuple, tuple, tuple, tuple, float, float, float]] = []
    for part in assembly.parts:
        if part is main or part.part_type != "PLATE":
            continue
        t = part.thickness_mm or 0.0
        w = part.width_mm or 0.0
        L = part.manufacturing_length_mm or 0.0
        if not (t and w and L):
            continue
        frames = part.instance_axes or []
        for i, loc in enumerate(part.instance_placements or []):
            # A fitting whose station was never solved is carried at the origin.
            # Believing that puts a phantom plate across the start of the member,
            # and every weld on the base plate then reads as buried in steel that
            # is not there - which is how six good runs on C11 were condemned.
            if is_unplaced(part, i, on_a_member(assembly)):
                continue
            axis, ref = frames[i] if i < len(frames) else ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0))
            axis, ref = _norm(axis), _norm(ref)
            third = _norm(_cross(axis, ref))
            # The solid is swept from the placement along its thickness, but its
            # profile is *centred* on that point - so it runs 0..t through the
            # thickness and half its width and length either side.
            slabs.append((tuple(loc), axis, ref, third, t, w, L))

    prof = main.profile if main else None
    depth = float(prof.depth_mm) if prof and prof.depth_mm else None
    width = float(prof.width_mm) if prof and prof.width_mm else None
    tf = float(prof.flange_thickness_mm) if prof and prof.flange_thickness_mm else 0.0
    tw = float(prof.web_thickness_mm) if prof and prof.web_thickness_mm else 0.0
    length = float(main.manufacturing_length_mm) if main and main.manufacturing_length_mm else None

    # The member is not a plain prism: a raked end takes steel off one corner and
    # a cope takes it off a flange. Treating it as a box makes the free air
    # beyond a rake read as steel, and every weld on a cap plate seated there is
    # then condemned as buried - which is what happened to all twelve of C11's.
    feats = main.features if main else None
    cuts = [(c.normal, float(c.x_at_centre or 0.0))
            for c in ((feats.end_cuts if feats else None) or []) if c.normal]
    copes = list((feats.cope_features if feats else None) or [])

    def _cut_away(x, y, z) -> bool:
        for nrm, x0 in cuts:
            if (x - x0) * float(nrm[0]) + y * float(nrm[1]) + z * float(nrm[2]) > tol:
                return True
        for c in copes:
            if not (c.length_mm and c.depth_mm and length is not None):
                continue
            lo, hi = ((0.0, float(c.length_mm)) if c.end == "START"
                      else (length - float(c.length_mm), length))
            if not (lo - tol <= x <= hi + tol):
                continue
            if c.flange == "TOP" and z > depth / 2 - float(c.depth_mm) + tol:
                return True
            if c.flange == "BOTTOM" and z < -depth / 2 + float(c.depth_mm) - tol:
                return True
        return False

    def inside(p) -> bool:
        x, y, z = p
        if depth and width and length is not None and not _cut_away(x, y, z):
            if -tol < x < length + tol and abs(y) < width / 2 - tol and abs(z) < depth / 2 - tol:
                in_flange = abs(z) > depth / 2 - tf + tol
                in_web = abs(y) < tw / 2 - tol
                if in_flange or in_web:
                    return True
        for loc, axis, ref, third, t, w, L in slabs:
            d = _sub(p, loc)
            a = d[0] * axis[0] + d[1] * axis[1] + d[2] * axis[2]
            b = d[0] * ref[0] + d[1] * ref[1] + d[2] * ref[2]
            c = d[0] * third[0] + d[1] * third[1] + d[2] * third[2]
            if (tol < a < t - tol and abs(b) < w / 2 - tol
                    and abs(c) < L / 2 - tol):
                return True
        return False

    return inside


def contact_check(position, run, leg_a, leg_b, leg_mm: float, inside,
                  probe: float = 0.8) -> bool:
    """Does a fillet here actually touch steel on both of its legs?

    Zero penetration alone proves nothing - a weld hanging in mid air scores zero
    too. A real fillet sits in a corner, so just outside each leg there must be
    material, and the two must be different faces.
    """
    run = _norm(run)
    a = _norm(leg_a)
    b = _norm(leg_b) if leg_b else _norm(_cross(run, a))
    touch_a = touch_b = False
    # A fillet bridges a gap: an end plate set down to leave a weld land sits
    # several millimetres back from the run, so probing only just past the leg
    # would call a perfectly good weld untouched. Probe out to about a leg.
    probes = (probe, leg_mm * 0.5, leg_mm, leg_mm * 2.0)
    for f in (0.25, 0.5, 0.75):
        for d in probes:
            pa = _add(_add(position, _mul(a, leg_mm * f)), _mul(b, -d))
            pb = _add(_add(position, _mul(b, leg_mm * f)), _mul(a, -d))
            touch_a = touch_a or inside(pa)
            touch_b = touch_b or inside(pb)
    return touch_a and touch_b


def orient_fillet(position, run, leg_a, leg_b, leg_mm: float, inside,
                  tol: float = SURFACE_TOL_MM) -> tuple:
    """Pick the free quadrant for a fillet at a joint.

    ``leg_a``/``leg_b`` are the two joint-face directions from the source model.
    Only their signs are unknown, so all four combinations are sampled and the one
    that puts no weld metal inside a part wins. Returns
    ``(axis, ref, penetration_fraction)``.
    """
    run = _norm(run)
    a = _norm(leg_a)
    b = _norm(leg_b) if leg_b else _norm(_cross(run, a))

    best = None
    scored = []
    for sa in (1.0, -1.0):
        for sb in (1.0, -1.0):
            ua = _mul(a, sa)
            ub = _mul(b, sb)
            hits = total = 0
            for i in range(SAMPLES_PER_EDGE):
                for j in range(SAMPLES_PER_EDGE - i):
                    # Barycentric sample of the leg x leg right triangle.
                    fa = (i + 0.5) / SAMPLES_PER_EDGE
                    fb = (j + 0.5) / SAMPLES_PER_EDGE
                    # Stand the sample off the joint line by the same skin the
                    # material test uses. A fillet lies *on* both faces, so a
                    # sample taken right in the corner reads as material in the
                    # very face the weld is sitting on - which scored a
                    # perfectly good 5.6 mm run across a web as a third buried.
                    pt = _add(position, _add(_mul(ua, tol + leg_mm * fa),
                                             _mul(ub, tol + leg_mm * fb)))
                    total += 1
                    if inside(pt):
                        hits += 1
            frac = hits / total if total else 1.0
            scored.append((sa, sb, frac))
            # Prefer a quadrant that is both empty *and* in contact with steel.
            touching = contact_check(position, run, ua, ub, leg_mm, inside)
            score = (frac, 0.0 if touching else 1.0)
            if best is None or score < best[2:4]:
                best = (ua, ub, frac, score[1], touching)
    # A flush joint has no corner to sit in. Where two parts meet edge to edge
    # in one surface - B32's F62 closes the section with its top edge in the
    # very plane of the beam's top flange - the steel fills two adjacent
    # quadrants and the other two are open on the same side. There is no
    # re-entrant angle, so the weld is not a fillet: it is laid over the joint
    # line as an even, radiused bead, the way any flush surface is welded.
    free = [(sa, sb) for sa, sb, f in scored if f <= 0.02]
    flush = None
    if len(free) == 2:
        (a1, b1), (a2, b2) = free
        if a1 == a2 and b1 != b2:
            flush = _mul(a, a1)            # the legs differ: open along b
        elif b1 == b2 and a1 != a2:
            flush = _mul(b, b1)            # open along a

    ua, ub, frac = best[0], best[1], best[2]
    # Both leg signs are returned. Handing back only the first and letting the
    # caller rebuild the second as run x leg throws away half of what the
    # sampling just decided: for a plate on the far flange tip that rebuilt sign
    # points into the flange, and the run ships buried in the steel it was meant
    # to sit against.
    return run, ua, ub, frac, bool(best[4]), flush
