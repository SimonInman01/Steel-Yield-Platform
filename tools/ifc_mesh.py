"""Triangles for the viewer, made without a geometry kernel.

The viewer normally asks IfcOpenShell to tessellate each element. On some
installations its geometry engine returns an empty shape for every element and
raises nothing, so the page has a model to show and nothing to draw. The IFC
files this converter writes use only a few kinds of geometry, and those are
simple enough to triangulate here:

* IfcExtrudedAreaSolid of an IfcArbitraryClosedProfileDef (polyline outline),
  an IfcArbitraryProfileDefWithVoids (outline with holes and slots), an
  IfcIShapeProfileDef, IfcLShapeProfileDef, IfcUShapeProfileDef, a rectangle or circle,
  solid or hollow;
* placed through IfcLocalPlacement chains of IfcAxis2Placement3D.

What this cannot do is subtract: an IfcOpeningElement (a hole or cope in a
single member) is returned as its own solid so the viewer can draw it dark,
where it is, rather than cut out. The IFC file itself is unaffected.

Coordinates come out in millimetres, in world axes - the same as the
IfcOpenShell route after its metres are scaled.
"""

from __future__ import annotations

import math

import numpy as np


# --------------------------------------------------------------------------
# Placement
# --------------------------------------------------------------------------

def _unit(v):
    v = np.asarray(v, float)
    n = np.linalg.norm(v)
    return v / n if n else v


def _axis3(a) -> np.ndarray:
    """IfcAxis2Placement3D as a 4x4 matrix."""
    m = np.eye(4)
    if a is None:
        return m
    loc = np.array((list(a.Location.Coordinates) + [0, 0, 0])[:3], float)
    z = _unit(a.Axis.DirectionRatios) if a.Axis else np.array([0, 0, 1.0])
    x = _unit(a.RefDirection.DirectionRatios) if a.RefDirection else np.array([1.0, 0, 0])
    x = _unit(x - np.dot(x, z) * z)
    if not np.any(x):
        x = _unit(np.cross([0, 1.0, 0], z)) if abs(z[1]) < 0.9 else _unit(np.cross(z, [1.0, 0, 0]))
    y = np.cross(z, x)
    m[:3, 0], m[:3, 1], m[:3, 2], m[:3, 3] = x, y, z, loc
    return m


def _axis2(a) -> np.ndarray:
    """IfcAxis2Placement2D as a 3x3 matrix in the profile plane."""
    m = np.eye(3)
    if a is None:
        return m
    loc = np.array(list(a.Location.Coordinates)[:2], float)
    x = _unit(list(a.RefDirection.DirectionRatios)[:2]) if a.RefDirection else np.array([1.0, 0])
    m[:2, 0], m[:2, 1], m[:2, 2] = x, (-x[1], x[0]), loc
    return m


def placement(lp) -> np.ndarray:
    m = np.eye(4)
    while lp is not None and lp.is_a("IfcLocalPlacement"):
        m = _axis3(lp.RelativePlacement) @ m
        lp = lp.PlacementRelTo
    return m


# --------------------------------------------------------------------------
# Profiles -> 2D rings
# --------------------------------------------------------------------------

def _poly(curve) -> list[tuple[float, float]]:
    if curve.is_a("IfcPolyline"):
        pts = [tuple(p.Coordinates[:2]) for p in curve.Points]
    elif curve.is_a("IfcIndexedPolyCurve"):
        pts = [tuple(p[:2]) for p in curve.Points.CoordList]
    elif curve.is_a("IfcCircle"):
        m = _axis2(curve.Position)
        pts = [tuple((m @ (x, y, 1.0))[:2]) for x, y in _circle(curve.Radius)]
    elif curve.is_a("IfcCompositeCurve"):
        pts = []
        for seg in curve.Segments:
            part = _poly(seg.ParentCurve)
            if not seg.SameSense:
                part = part[::-1]
            pts += [p for p in part if not pts or math.dist(p, pts[-1]) > 1e-6]
    elif curve.is_a("IfcTrimmedCurve"):
        base = curve.BasisCurve
        if base.is_a("IfcCircle"):
            m = _axis2(base.Position)
            t = [next((v.wrappedValue for v in tr if hasattr(v, "wrappedValue")), None)
                 for tr in (curve.Trim1, curve.Trim2)]
            if None in t:
                raise ValueError("trimmed circle without parameter trims")
            a0, a1 = (math.radians(x) if abs(x) > 2 * math.pi + 1e-6 else x for x in t)
            if not curve.SenseAgreement:
                a0, a1 = a1, a0
            if a1 <= a0:
                a1 += 2 * math.pi
            n = max(4, int(12 * (a1 - a0) / math.pi))
            pts = [tuple((m @ (base.Radius * math.cos(a0 + (a1 - a0) * i / n),
                                base.Radius * math.sin(a0 + (a1 - a0) * i / n), 1.0))[:2])
                   for i in range(n + 1)]
            if not curve.SenseAgreement:
                pts = pts[::-1]
        else:
            pts = _poly(base)
        return pts
    else:
        raise ValueError(f"curve {curve.is_a()} not handled")
    if len(pts) > 1 and math.dist(pts[0], pts[-1]) < 1e-6:
        pts = pts[:-1]
    return pts


def _circle(r: float, n: int = 24):
    return [(r * math.cos(2 * math.pi * i / n), r * math.sin(2 * math.pi * i / n)) for i in range(n)]


def _ishape(p):
    b, d, tw, tf = p.OverallWidth / 2, p.OverallDepth / 2, p.WebThickness / 2, p.FlangeThickness
    return [(-b, -d), (b, -d), (b, -d + tf), (tw, -d + tf), (tw, d - tf), (b, d - tf),
            (b, d), (-b, d), (-b, d - tf), (-tw, d - tf), (-tw, -d + tf), (-b, -d + tf)]


def profile(p) -> tuple[list, list[list]]:
    """(outer ring, [hole rings]) in the profile's own plane."""
    holes: list[list] = []
    if p.is_a("IfcArbitraryProfileDefWithVoids"):
        outer = _poly(p.OuterCurve)
        holes = [_poly(c) for c in p.InnerCurves]
    elif p.is_a("IfcArbitraryClosedProfileDef"):
        outer = _poly(p.OuterCurve)
    elif p.is_a("IfcIShapeProfileDef"):
        outer = _ishape(p)
    elif p.is_a("IfcRectangleProfileDef"):
        x, y = p.XDim / 2, p.YDim / 2
        outer = [(-x, -y), (x, -y), (x, y), (-x, y)]
    elif p.is_a("IfcCircleHollowProfileDef"):
        outer = _circle(p.Radius)
        holes = [_circle(p.Radius - p.WallThickness)[::-1]]
    elif p.is_a("IfcCircleProfileDef"):
        outer = _circle(p.Radius)
    elif p.is_a("IfcRectangleHollowProfileDef"):
        x, y, t = p.XDim / 2, p.YDim / 2, p.WallThickness
        outer = [(-x, -y), (x, -y), (x, y), (-x, y)]
        holes = [[(-x + t, -y + t), (-x + t, y - t), (x - t, y - t), (x - t, -y + t)]]
    elif p.is_a("IfcLShapeProfileDef"):
        # heel at the bounding box's lower left, legs along +x (Width) and +y (Depth)
        w = (p.Width if p.Width else p.Depth) / 2
        d, t = p.Depth / 2, p.Thickness
        outer = [(-w, -d), (w, -d), (w, -d + t), (-w + t, -d + t), (-w + t, d), (-w, d)]
    elif p.is_a("IfcUShapeProfileDef"):
        b, d, tw, tf = p.FlangeWidth / 2, p.Depth / 2, p.WebThickness, p.FlangeThickness
        outer = [(-b, -d), (b, -d), (b, -d + tf), (-b + tw, -d + tf), (-b + tw, d - tf),
                 (b, d - tf), (b, d), (-b, d)]
    else:
        raise ValueError(f"profile {p.is_a()} not handled")
    pos = getattr(p, "Position", None)
    if pos is not None:
        m = _axis2(pos)
        tr = lambda ring: [tuple((m @ (x, y, 1.0))[:2]) for x, y in ring]
        outer, holes = tr(outer), [tr(h) for h in holes]
    return outer, holes


# --------------------------------------------------------------------------
# Triangulation: holes bridged into the outline, then ear clipping
# --------------------------------------------------------------------------

def _area(r):
    return 0.5 * sum(r[i][0] * r[i - 1][1] - r[i - 1][0] * r[i][1] for i in range(len(r))) * -1


def _ccw(r):
    return r if _area(r) > 0 else r[::-1]


def _cw(r):
    return r if _area(r) < 0 else r[::-1]


def _cross(o, a, b):
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _seg_x(p, q, a, b) -> bool:
    """Do segments pq and ab properly cross?"""
    d1, d2 = _cross(a, b, p), _cross(a, b, q)
    d3, d4 = _cross(p, q, a), _cross(p, q, b)
    return (d1 * d2 < -1e-12) and (d3 * d4 < -1e-12)


def _bridge(outer: list[int], hole: list[int], P) -> list[int]:
    """Join a hole to the outline through its rightmost vertex and the nearest
    outline vertex the joining line can reach without crossing an edge."""
    hi = max(range(len(hole)), key=lambda i: (P[hole[i]][0], -P[hole[i]][1]))
    h = P[hole[hi]]
    edges = [(outer[i], outer[(i + 1) % len(outer)]) for i in range(len(outer))] + \
            [(hole[i], hole[(i + 1) % len(hole)]) for i in range(len(hole))]
    best = None
    for oi, o in enumerate(outer):
        q = P[o]
        dist = math.dist(h, q)
        if best is not None and dist >= best[0]:
            continue
        if any(_seg_x(h, q, P[a], P[b]) for a, b in edges if hole[hi] not in (a, b) and o not in (a, b)):
            continue
        best = (dist, oi)
    if best is None:
        best = (0, min(range(len(outer)), key=lambda i: math.dist(h, P[outer[i]])))
    oi = best[1]
    ring = hole[hi:] + hole[:hi]
    return outer[:oi + 1] + ring + [ring[0], outer[oi]] + outer[oi + 1:]


def _in_tri(p, a, b, c):
    d1, d2, d3 = _cross(a, b, p), _cross(b, c, p), _cross(c, a, p)
    return d1 >= -1e-12 and d2 >= -1e-12 and d3 >= -1e-12


def triangulate(outer, holes) -> tuple[list, list]:
    """Points and CCW triangles (index triples) covering outer minus holes."""
    P = list(_ccw(outer))
    ring = list(range(len(P)))
    for h in sorted(holes, key=lambda r: -max(x for x, _ in r)):
        start = len(P)
        P += _cw(h)
        ring = _bridge(ring, list(range(start, len(P))), P)
    tris = []
    idx = ring[:]
    guard = 0
    while len(idx) > 3 and guard < 20000:
        guard += 1
        n = len(idx)
        for i in range(n):
            a, b, c = idx[i - 1], idx[i], idx[(i + 1) % n]
            if _cross(P[a], P[b], P[c]) <= 1e-12:
                continue                       # reflex or flat
            if any(_in_tri(P[j], P[a], P[b], P[c]) for j in idx
                   if j not in (a, b, c) and P[j] not in (P[a], P[b], P[c])):
                continue
            tris.append((a, b, c))
            del idx[i]
            break
        else:
            # Nothing clips cleanly (rounding on a bridge): drop the flattest
            # corner and carry on rather than lose the whole face.
            i = min(range(n), key=lambda k: abs(_cross(P[idx[k - 1]], P[idx[k]], P[idx[(k + 1) % n]])))
            del idx[i]
    if len(idx) == 3:
        tris.append(tuple(idx))
    return P, tris


# --------------------------------------------------------------------------
# Solids
# --------------------------------------------------------------------------

def extrusion(solid, world: np.ndarray) -> tuple[list[float], list[int]]:
    outer, holes = profile(solid.SweptArea)
    P, tris = triangulate(outer, holes)
    pos = world @ _axis3(solid.Position)
    d = np.array(solid.ExtrudedDirection.DirectionRatios, float) * solid.Depth
    n = len(P)

    def to3(x, y, off):
        v = pos @ np.array([x + off[0], y + off[1], off[2], 1.0])
        return v[:3]

    verts = [to3(x, y, (0, 0, 0)) for x, y in P] + [to3(x, y, d) for x, y in P]
    faces: list[int] = []
    for a, b, c in tris:
        faces += [a, c, b]                     # bottom, facing down
        faces += [a + n, b + n, c + n]         # top
    rings = [list(range(len(_ccw(outer))))]
    k = len(rings[0])
    for h in holes:
        rings.append(list(range(k, k + len(h))))
        k += len(h)
    for r in rings:
        for i in range(len(r)):
            a, b = r[i], r[(i + 1) % len(r)]
            faces += [a, b, b + n, a, b + n, a + n]
    return [round(float(c), 1) for v in verts for c in v], faces


def _items(rep_item):
    if rep_item.is_a("IfcExtrudedAreaSolid"):
        yield rep_item, np.eye(4)
    elif rep_item.is_a("IfcBooleanResult"):
        yield from _items(rep_item.FirstOperand)
    elif rep_item.is_a("IfcMappedItem"):
        src = rep_item.MappingSource
        m = _axis3(src.MappingOrigin) if src.MappingOrigin.is_a("IfcAxis2Placement3D") else np.eye(4)
        for it in src.MappedRepresentation.Items:
            for s, mm in _items(it):
                yield s, m @ mm
    else:
        raise ValueError(f"item {rep_item.is_a()} not handled")


def mesh(element) -> tuple[list[float], list[int]]:
    """Vertices (mm, flat) and faces (flat triangle indices) of one element."""
    world = placement(element.ObjectPlacement)
    verts: list[float] = []
    faces: list[int] = []
    for rep in element.Representation.Representations:
        if rep.RepresentationIdentifier not in (None, "Body"):
            continue
        for item in rep.Items:
            for solid, m in _items(item):
                v, f = extrusion(solid, world @ m)
                base = len(verts) // 3
                verts += v
                faces += [i + base for i in f]
    return verts, faces


def openings(element) -> list[tuple[list[float], list[int]]]:
    """The holes and copes cut from an element, as their own solids."""
    out = []
    for rel in getattr(element, "HasOpenings", None) or []:
        op = rel.RelatedOpeningElement
        if op.Representation:
            try:
                out.append(mesh(op))
            except ValueError:
                pass
    return out
