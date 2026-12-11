"""DSTV NC1 out of the fabrication model: the file a beam line is given.

Until now the repo only *read* NC1 - to audit a reconstruction against one a
detailer exported. This writes one, from the same model the IFC is written
from, so the two can never describe different steel.

What goes in is only what the model proves:

* the ST header from the section the catalogue resolved and the length the
  bill of material states;
* a BO line per hole whose position is known, on the face the reader put it;
* an AK outline for every face a cope changes, with the re-entrant corner
  rounded to the radius the sheet draws (written as short chords, which every
  controller reads the same way, rather than relying on a radius convention
  that controllers interpret differently).

The release state is not hidden in a register somewhere else. It is written
into the file as comment lines ahead of the ST block, so a file that has not
been approved for NC says so to anybody who opens it - and the shop software
skips ``**`` lines, so the comments change nothing it reads.
"""

from __future__ import annotations

import math
from pathlib import Path

from .fabrication_schema import Part, ReleaseState

#: Chord count for a quarter-circle corner. Six chords on a 12.7 mm radius
#: stay within 0.04 mm of the true arc.
ARC_CHORDS = 6


def _n(v: float) -> str:
    return f"{v:10.2f}"


def _corner(cx: float, cy: float, r: float, a0: float, a1: float) -> list[tuple[float, float]]:
    pts = []
    for i in range(ARC_CHORDS + 1):
        a = math.radians(a0 + (a1 - a0) * i / ARC_CHORDS)
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def _cut_x(part: Part, end: str, y: float, z: float) -> float:
    """Where the steel starts (or stops) at member (y, z), with every cut
    plane at that end applied - a V end is two planes, and the steel left is
    on the inner side of both."""
    L = float(part.manufacturing_length_mm)
    xs = []
    for c in part.features.end_cuts:
        if c.end != end:
            continue
        nx, ny, nz = c.normal
        xs.append(c.x_at_centre - (ny * y + nz * z) / nx)
    if not xs:
        return 0.0 if end == "START" else L
    return max(xs) if end == "START" else min(xs)


def _cut_web(part: Part) -> list[tuple[float, float]]:
    d = float(part.profile.depth_mm)
    ys = [0.0, d]
    s0, s1 = (_cut_x(part, "START", 0.0, y - d / 2) for y in ys)
    f0, f1 = (_cut_x(part, "FINISH", 0.0, y - d / 2) for y in ys)
    return [(s0, 0.0), (f0, 0.0), (f1, d), (s1, d), (s0, 0.0)]


def _cut_flange(part: Part, flange: str) -> list[tuple[float, float]]:
    """A flange's outline with the ends cut: y across from its -Y edge."""
    d = float(part.profile.depth_mm)
    b = float(part.profile.width_mm)
    z = d / 2 if flange == "TOP" else -d / 2
    # Corners of the outline: the flange edges, the web (where a V turns) and
    # wherever two cut planes at one end meet (a clipped corner).
    ys = {0.0, b / 2, b}
    for end in ("START", "FINISH"):
        cs = [c for c in part.features.end_cuts if c.end == end]
        for i, c1 in enumerate(cs):
            for c2 in cs[i + 1:]:
                # x = x0 - (ny*Y + nz*z)/nx for each; equal where Y = ...
                a1, b1 = c1.x_at_centre - c1.normal[2] * z / c1.normal[0], -c1.normal[1] / c1.normal[0]
                a2, b2 = c2.x_at_centre - c2.normal[2] * z / c2.normal[0], -c2.normal[1] / c2.normal[0]
                if abs(b1 - b2) > 1e-9:
                    Y = (a2 - a1) / (b1 - b2)
                    if -b / 2 < Y < b / 2:
                        ys.add(round(Y + b / 2, 4))
    ys = sorted(ys)
    start = [(_cut_x(part, "START", y - b / 2, z), y) for y in ys]
    finish = [(_cut_x(part, "FINISH", y - b / 2, z), y) for y in ys]
    pts = [start[0]] + finish + start[::-1]
    out = []
    for p in pts:
        if not out or (abs(p[0] - out[-1][0]) > 1e-6 or abs(p[1] - out[-1][1]) > 1e-6):
            out.append((round(p[0], 3), round(p[1], 3)))
    # drop points in the middle of a straight edge
    keep = [out[0]]
    for i in range(1, len(out) - 1):
        (x0, y0), (x1, y1), (x2, y2) = keep[-1], out[i], out[i + 1]
        if abs((x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0)) > 1e-3:
            keep.append(out[i])
    keep.append(out[-1])
    return keep


def web_outline(part: Part) -> list[tuple[float, float]] | None:
    """Face v, x along the member, y up from the underside. None if uncut."""
    pr = part.profile
    L = float(part.manufacturing_length_mm)
    d = float(pr.depth_mm)
    copes = {(c.end, c.flange): c for c in part.features.cope_features}
    if part.features.end_cuts:
        if copes:
            raise NotImplementedError("a cope on a member with a cut end is not written yet")
        return _cut_web(part)
    if not copes:
        return None
    if any(f == "BOTTOM" for _, f in copes):
        raise NotImplementedError("bottom-flange copes are not written yet")
    pts = [(0.0, 0.0), (L, 0.0)]
    fin = copes.get(("FINISH", "TOP"))
    if fin:
        a, c, r = fin.length_mm, fin.depth_mm, fin.radius_mm or 0.0
        pts.append((L, d - c))
        if r:
            # Floor runs in to the arc, the arc turns up into the back wall.
            pts += _corner(L - a + r, d - c + r, r, 270, 180)
        else:
            pts.append((L - a, d - c))
        pts.append((L - a, d))
    else:
        pts.append((L, d))
    start = copes.get(("START", "TOP"))
    if start:
        a, c, r = start.length_mm, start.depth_mm, start.radius_mm or 0.0
        pts.append((a, d))
        if r:
            pts += _corner(a - r, d - c + r, r, 0, -90)
        else:
            pts.append((a, d - c))
        pts.append((0.0, d - c))
    else:
        pts.append((0.0, d))
    pts.append((0.0, 0.0))
    return pts


def flange_outline(part: Part, flange: str) -> list[tuple[float, float]] | None:
    """Face o (top) or u (bottom): x along, y across the flange width."""
    L = float(part.manufacturing_length_mm)
    b = float(part.profile.width_mm)
    tf = float(part.profile.flange_thickness_mm or 0.0)
    if part.features.end_cuts:
        return _cut_flange(part, flange)
    x0, x1 = 0.0, L
    cut = False
    for c in part.features.cope_features:
        if c.flange != flange or c.depth_mm < tf:
            continue                     # a cope shallower than the flange only notches it
        cut = True
        if c.end == "START":
            x0 = max(x0, c.length_mm)
        else:
            x1 = min(x1, L - c.length_mm)
    if not cut:
        return None
    return [(x0, 0.0), (x1, 0.0), (x1, b), (x0, b), (x0, 0.0)]


def _header_cuts(part: Part) -> tuple[float, float, float, float]:
    """ST's web start, web end, flange start, flange end cut angles: degrees off
    square. A V end has no single flange angle; it is 0 here and the outer
    contours carry the shape."""
    out = []
    for which in ("web", "flange"):
        for end in ("START", "FINISH"):
            cs = [c for c in part.features.end_cuts if c.end == end]
            if not cs or (which == "flange" and len(cs) > 1):
                out.append(0.0)
                continue
            nx, ny, nz = cs[0].normal
            comp = nz if which == "web" else ny
            out.append(round(math.degrees(math.atan2(abs(comp), abs(nx))), 3))
    return out[0], out[1], out[2], out[3]


def _paint_area_m2_per_m(part: Part) -> float:
    pr = part.profile
    d, b, tw = pr.depth_mm, pr.width_mm, pr.web_thickness_mm
    return round((2 * d + 4 * b - 2 * tw) / 1000.0, 3)


def _obround(h, per_end: int = 8) -> list[tuple[float, float]]:
    """A slot as a closed outline, centred where the sheet dimensions it.

    Written as an inner contour rather than a BO line with an elongation:
    controllers disagree on whether a slotted BO entry is referenced from the
    slot's centre or from its first end, and an inner contour says only one
    thing.
    """
    w = float(h.diameter_mm)
    L = w + float(h.slot_length_mm or 0.0)   # slot_length_mm is travel
    r, straight = w / 2.0, max(L - w, 0.0) / 2.0
    pts = []
    for sign in (1.0, -1.0):
        c = sign * straight
        for i in range(per_end + 1):
            a = math.pi * i / per_end - math.pi / 2.0
            u, v = c + sign * r * math.cos(a), sign * r * math.sin(a)
            pts.append((u, v) if h.slot_axis == "LENGTH" else (v, u))
    pts.append(pts[0])
    return [(h.x_mm + u, h.y_mm + v) for u, v in pts]


def write_nc1(part: Part, path: str | Path, *, order: str, drawing: str, phase: str = "1",
              status_lines: list[str] | None = None) -> Path:
    """One part, one file. Refuses rather than writing a guess."""
    if part.profile and part.profile.dstv_code == "B":
        return _write_plate(part, path, order=order, drawing=drawing, phase=phase,
                            status_lines=status_lines)
    pr = part.profile
    if not (pr and pr.resolved and pr.dstv_code and part.manufacturing_length_mm):
        raise ValueError(f"{part.part_mark}: section or length not resolved; no NC1 written")
    if pr.dstv_code not in ("I", "U"):
        raise ValueError(f"{part.part_mark}: NC1 for {pr.dstv_code} sections ({pr.designation}) "
                         "is not written yet")
    located = [h for h in part.features.holes
               if h.x_mm is not None and h.y_mm is not None and h.diameter_mm]
    if len(located) != len(part.features.holes):
        raise ValueError(f"{part.part_mark}: a hole has no position; no NC1 written")

    out: list[str] = []
    out += [f"** {s}" for s in (status_lines or [])]
    out.append("ST")
    out.append(f"** {part.part_mark} {pr.designation} {part.material.grade if part.material else ''}")
    out += [f"  {order}", f"  {drawing}", f"  {phase}", f"  {part.part_mark}",
            f"  {part.material.grade if part.material else ''}",
            f"  {part.quantity_in_project or 1}", f"  {pr.designation}", f"  {pr.dstv_code}"]
    for v in (part.manufacturing_length_mm, pr.depth_mm, pr.width_mm,
              pr.flange_thickness_mm, pr.web_thickness_mm, pr.fillet_radius_mm or 0.0,
              pr.mass_per_m or 0.0, _paint_area_m2_per_m(part), *_header_cuts(part)):
        out.append(f"  {v:.3f}")
    out += ["  -", "  -", "  -", "  -"]       # text info lines

    web = web_outline(part)
    top = flange_outline(part, "TOP")
    bot = flange_outline(part, "BOTTOM")
    for face, pts in (("v", web), ("o", top), ("u", bot)):
        if not pts:
            continue
        out.append("AK")
        for i, (x, y) in enumerate(pts):
            lead = f"  {face}" if i == 0 else "   "
            out.append(f"{lead}{_n(x)}{_n(y)}{_n(0.0)}")

    if located:
        out.append("BO")
        for h in sorted(located, key=lambda h: (h.face or "v", h.x_mm, h.y_mm)):
            out.append(f"  {(h.face or 'v')}{_n(h.x_mm)}{_n(h.y_mm)}{_n(h.diameter_mm)}{_n(0.0)}")
    out.append("EN")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(out) + "\n", encoding="ascii")
    return path


def status_lines(part: Part, source: str, revision: str | None, status: str) -> list[str]:
    approved = part.release_state == ReleaseState.APPROVED_FOR_NC
    lines = [f"source {source}, revision {revision or 'none stated'}, sheet status {status}",
             f"release {part.release_state.value}"
             + ("" if approved else " - NOT APPROVED FOR NC, do not cut from this file")]
    for r in part.nc_block_reasons:
        lines.append(f"  blocked: {r}")
    return lines


def _write_plate(part: Part, path, *, order, drawing, phase, status_lines) -> Path:
    pr = part.profile
    outer = next((c for c in part.features.contours if c.is_outer), None)
    if outer is None or not part.manufacturing_length_mm or not part.width_mm or not part.thickness_mm:
        raise ValueError(f"{part.part_mark}: plate outline or size not resolved; no NC1 written")
    if outer.status.endswith("DRAWN_ONLY"):
        raise ValueError(f"{part.part_mark}: its outline and cut-outs are traced off the drawing, not "
                         "dimensioned; no NC1 written")
    if outer.status.endswith("FEATURES_NOT_READ"):
        raise ValueError(f"{part.part_mark}: only the bill's size is known - its holes, chamfers and "
                         "cuts are not read; no NC1 written")
    holes = part.features.holes
    if any(h.x_mm is None or h.y_mm is None or not h.diameter_mm for h in holes):
        raise ValueError(f"{part.part_mark}: a hole has no position; no NC1 written")
    L, W, t = part.manufacturing_length_mm, part.width_mm, part.thickness_mm
    grade = part.material.grade if part.material else ""
    out = [f"** {s}" for s in (status_lines or [])]
    out.append("ST")
    out.append(f"** {part.part_mark} {pr.designation} {grade}")
    out += [f"  {order}", f"  {drawing}", f"  {phase}", f"  {part.part_mark}", f"  {grade}",
            f"  {part.quantity_in_project or part.quantity_per_assembly or 1}",
            f"  {pr.designation}", "  B"]
    mass = round(t * W * 7850e-9 * 1000, 3)
    for v in (L, W, t, t, t, 0.0, mass, round(2 * W / 1000, 3), 0.0, 0.0, 0.0, 0.0):
        out.append(f"  {v:.3f}")
    out += ["  -", "  -", "  -", "  -"]
    out.append("AK")
    pts = list(outer.points) + [outer.points[0]]
    for i, (x, y) in enumerate(pts):
        out.append(("  v" if i == 0 else "   ") + f"{_n(x)}{_n(y)}{_n(0.0)}")
    rounds = [h for h in holes if h.kind != "SLOT"]
    slots = [h for h in holes if h.kind == "SLOT"]
    if rounds:
        out.append("BO")
        for h in sorted(rounds, key=lambda h: (h.x_mm, h.y_mm)):
            out.append(f"  v{_n(h.x_mm)}{_n(h.y_mm)}{_n(h.diameter_mm)}{_n(0.0)}")
    for h in sorted(slots, key=lambda h: (h.x_mm, h.y_mm)):
        out.append("IK")
        for i, (x, y) in enumerate(_obround(h)):
            out.append(("  v" if i == 0 else "   ") + f"{_n(x)}{_n(y)}{_n(0.0)}")
    out.append("EN")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(out) + "\n", encoding="ascii")
    return path
