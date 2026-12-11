"""Voortman plate weldments drawn as build steps (012-6325).

A plate weldment is a base plate with strips, gussets and pads welded to it,
issued as several sheets of one PDF: "Step 1", "Step 2", ... each adding parts
and each drawing the base plate face-on, sometimes from the back (mirrored).
Only the first sheet carries the bill. Each step has one orthographic view, so:

* the base plate's outline is traced from the views, and its cut-outs are what
  the front and the back views both show (a cut-out goes through the plate);
* every other part is found as a rectangle of its bill size seen from the
  plate's face - on edge (thickness x length, standing its width), flat
  (width x length, standing its thickness) or on end;
* a step drawn from the back puts its new parts on the back face;
* parts of the same size are told apart by the balloon whose leader ends on
  them.

Positions are measured off the drawing, not printed, so everything placed here
is DRAWN_ONLY and no NC is released from it. The view scale is solved from the
views themselves: 6325's title block says 1:10, but its views are drawn 1:5.
"""
from __future__ import annotations

import bisect
import math
from collections import Counter, defaultdict

import pymupdf

#: Scales a view may be drawn at relative to the title block's.
SCALE_FACTORS = (1.0, 2.0, 0.5, 2.5, 0.4, 4.0, 0.25, 5.0, 0.2)


# --------------------------------------------------------------------------
# Lines
# --------------------------------------------------------------------------

def drawings(page):
    """A page's drawing, read once: a sheet is searched many times over."""
    got = getattr(page, "_vt_drawings", None)
    if got is None:
        got = page.get_drawings()
        try:
            page._vt_drawings = got
        except AttributeError:
            pass
    return got


def _solid(d) -> bool:
    return not (d.get("dashes") or "").strip("[] 0").strip()


def _merge(d: dict, gap: float = 0.3) -> dict:
    out = {}
    for k, iv in d.items():
        m = []
        for a, b in sorted(iv):
            if m and a <= m[-1][1] + gap:
                m[-1] = (m[-1][0], max(m[-1][1], b))
            else:
                m.append((a, b))
        out[k] = m
    return out


def axis_lines(page, pen: float, clip=None):
    """Horizontal and vertical lines of one pen, merged: {y: [(x0, x1)]}, {x: [(y0, y1)]}."""
    H, V = defaultdict(list), defaultdict(list)
    for d in drawings(page):
        if round(d.get("width") or 0, 2) != pen or not _solid(d):
            continue
        for it in d["items"]:
            if it[0] != "l":
                continue
            a, b = it[1], it[2]
            if clip and not (clip[0] - 1 <= min(a.x, b.x) and max(a.x, b.x) <= clip[2] + 1
                             and clip[1] - 1 <= min(a.y, b.y) and max(a.y, b.y) <= clip[3] + 1):
                continue
            if abs(a.y - b.y) < 0.05:
                H[round(a.y, 1)].append(tuple(sorted((a.x, b.x))))
            elif abs(a.x - b.x) < 0.05:
                V[round(a.x, 1)].append(tuple(sorted((a.y, b.y))))
    return _merge(H), _merge(V)


def _cover(ivs, a, b) -> float:
    if b - a <= 0:
        return 0.0
    return sum(max(0.0, min(b, y) - max(a, x)) for x, y in ivs) / (b - a)


def _inter(A, B):
    return [(max(a0, b0), min(a1, b1)) for a0, a1 in A for b0, b1 in B if min(a1, b1) > max(a0, b0)]


def _rects(H, V, s, A_mm, B_mm, tol_mm=0.8):
    """Rectangles A wide across two drawn long sides (x) and B along them (y)."""
    A, B, tol = A_mm * s, B_mm * s, tol_mm * s
    xs, hy = sorted(V), sorted(H)
    bridged = {k: _merge({0: iv}, 2.0)[0] for k, iv in V.items()}
    out = []
    for x0 in xs:
        i = bisect.bisect_left(xs, x0 + A - tol)
        while i < len(xs) and xs[i] <= x0 + A + tol:
            x1 = xs[i]
            i += 1
            for r0, r1 in _merge({0: _inter(bridged[x0], bridged[x1])}, 0.3)[0]:
                if r1 - r0 < 0.9 * B - tol:
                    continue
                ends = [r0, r1] + [y for y in hy[bisect.bisect_left(hy, r0 - 1):bisect.bisect_right(hy, r1 + 1)]
                                   if _cover(H[y], x0, x1) >= 0.6]
                ends = sorted({round(e, 1) for e in ends})
                for y0 in ends:
                    for y1 in ends:
                        if abs(y1 - y0 - B) > tol:
                            continue
                        if min(_cover(V[x0], y0, y1), _cover(V[x1], y0, y1)) < 0.9:
                            continue
                        # a real end: a long side stops there instead of running on
                        if all(any(any(abs(e - y) < 0.8 for iv in V[x] for e in iv)
                                   and not any(a < y - 1.5 and b > y + 1.5 for a, b in V[x])
                                   for x in (x0, x1)) for y in (y0, y1)):
                            out.append((x0, y0, x1, y1))
    return out


def rectangles(H, V, s, a_mm, b_mm):
    """a x b rectangles drawn either way round, as page boxes."""
    r = _rects(H, V, s, a_mm, b_mm)
    r += [(y0, x0, y1, x1) for (x0, y0, x1, y1) in _rects(V, H, s, a_mm, b_mm)]
    out = []
    for q in sorted(r):
        if not any(all(abs(q[i] - o[i]) < 0.6 for i in range(4)) for o in out):
            out.append(q)
    return out


def _bezier(p0, p1, p2, p3, n=8):
    return [((1 - t) ** 3 * p0.x + 3 * (1 - t) ** 2 * t * p1.x + 3 * (1 - t) * t * t * p2.x + t ** 3 * p3.x,
             (1 - t) ** 3 * p0.y + 3 * (1 - t) ** 2 * t * p1.y + 3 * (1 - t) * t * t * p2.y + t ** 3 * p3.y)
            for t in (i / n for i in range(n + 1))]


def segments(page, pen: float, clip=None):
    """Every solid stroke of one pen as polylines (curves sampled)."""
    out = []
    for d in drawings(page):
        if round(d.get("width") or 0, 2) != pen or not _solid(d):
            continue
        for it in d["items"]:
            if it[0] == "l":
                pts = [(it[1].x, it[1].y), (it[2].x, it[2].y)]
            elif it[0] == "c":
                pts = _bezier(*it[1:5])
            else:
                continue
            if clip and not all(clip[0] - 1 <= x <= clip[2] + 1 and clip[1] - 1 <= y <= clip[3] + 1
                                for x, y in pts):
                continue
            if math.dist(pts[0], pts[-1]) > 1e-3 or len(pts) > 2:
                out.append(pts)
    return out


def components(page, pen: float):
    """Bounding boxes of the pen's drawn shapes, joined where they touch."""
    cache = getattr(page, "_vt_components", None)
    if cache is None:
        cache = {}
        try:
            page._vt_components = cache
        except AttributeError:
            pass
    if pen not in cache:
        cache[pen] = _components(page, pen)
    return list(cache[pen])


def _components(page, pen: float):
    from shapely.geometry import LineString
    from shapely.ops import unary_union
    geoms = [LineString(p).buffer(0.8) for p in segments(page, pen) if len(p) >= 2]
    if not geoms:
        return []
    u = unary_union(geoms)
    parts = list(u.geoms) if hasattr(u, "geoms") else [u]
    return [tuple(b + 0.8 if i < 2 else b - 0.8 for i, b in enumerate(p.bounds)) for p in parts]


# --------------------------------------------------------------------------
# Balloons
# --------------------------------------------------------------------------

def balloons(page, numbers: set[int]) -> dict[int, list[tuple[float, float]]]:
    """Where each ballooned item number's leader ends."""
    thin = []
    for d in drawings(page):
        if not _solid(d):
            continue
        for it in d["items"]:
            if it[0] == "l":
                thin.append(((it[1].x, it[1].y), (it[2].x, it[2].y)))
    out = defaultdict(list)
    for w in page.get_text("words"):
        if not w[4].isdigit() or int(w[4]) not in numbers:
            continue
        c = ((w[0] + w[2]) / 2, (w[1] + w[3]) / 2)
        ring = [s for s in thin if all(4.5 < math.dist(p, c) < 9.5 for p in s)]
        if len(ring) < 8:
            continue
        r = sum(math.dist(p, c) for s in ring for p in s) / (2 * len(ring))
        starts = [(s, p) for s in thin if s not in ring for p in s
                  if abs(math.dist(p, c) - r) < 1.2 and math.dist(s[0], s[1]) > 3
                  and math.dist(s[1] if p == s[0] else s[0], c) > r + 2]
        for s, p in starts:
            tip = s[1] if p == s[0] else s[0]
            seen = {s}
            for _ in range(6):                        # follow a bent leader
                nxt = [t for t in thin if t not in seen and math.dist(t[0], t[1]) > 2
                       and (math.dist(t[0], tip) < 0.4 or math.dist(t[1], tip) < 0.4)]
                if len(nxt) != 1:
                    break
                t = nxt[0]
                seen.add(t)
                tip = t[1] if math.dist(t[0], tip) < 0.4 else t[0]
            out[int(w[4])].append(tip)
    return out


# --------------------------------------------------------------------------
# Printed ordinates
# --------------------------------------------------------------------------

def ordinates(page, view, s) -> list[dict]:
    """Running ordinates printed beside a step view, with the page position
    each one's extension line marks. Values on the far side of the 0 count
    back from it.
    """
    from .voortman_sheet import figures
    thin = []
    for d in drawings(page):
        if not _solid(d) or round(d.get("width") or 0, 2) >= 0.7:
            continue
        for it in d["items"]:
            if it[0] == "l":
                thin.append((it[1].x, it[1].y, it[2].x, it[2].y))
    def follow(g, start):
        """Along a jogged extension line to the stretch that reaches the view."""
        tip = (g[2], g[3]) if math.dist(start, (g[0], g[1])) < math.dist(start, (g[2], g[3])) else (g[0], g[1])
        last, seen = g, {g}
        for _ in range(4):
            nxt = [h for h in thin if h not in seen and (math.dist((h[0], h[1]), tip) < 0.4
                                                         or math.dist((h[2], h[3]), tip) < 0.4)]
            if len(nxt) != 1:
                break
            h = nxt[0]
            seen.add(h)
            tip = (h[2], h[3]) if math.dist((h[0], h[1]), tip) < 0.4 else (h[0], h[1])
            if math.dist((h[0], h[1]), (h[2], h[3])) > 10:
                last = h
        return last

    out = []
    for f in figures(page, (page.rect.width * 0.62, page.rect.height * 0.78)):
        if f.reference:
            continue
        x0, y0, x1, y1 = f.bbox
        if f.vertical:            # under or over the view: marks a page x
            if x1 < view[0] - 5 or x0 > view[2] + 5:
                continue
            ext = [g for g in thin if abs(g[0] - g[2]) < 0.1 and x0 - 1 <= g[0] <= x1 + 1
                   and min(abs(max(g[1], g[3]) - y0), abs(min(g[1], g[3]) - y1)) < 8
                   and abs(g[1] - g[3]) > 10]
            if ext:
                g = min(ext, key=lambda g: abs(g[0] - (x0 + x1) / 2))
                g = follow(g, ((x0 + x1) / 2, (y0 + y1) / 2))
                if abs(g[0] - g[2]) < 0.1:
                    out.append({"axis": "x", "at": g[0], "value": f.value, "text": f.text,
                                "band": (y0 + y1) / 2})
        else:                     # beside the view: marks a page y
            if y1 < view[1] - 5 or y0 > view[3] + 5:
                continue
            ext = [g for g in thin if abs(g[1] - g[3]) < 0.1 and y0 - 1 <= g[1] <= y1 + 1
                   and min(abs(min(g[0], g[2]) - x1), abs(max(g[0], g[2]) - x0)) < 8
                   and abs(g[0] - g[2]) > 10]
            if ext:
                g = min(ext, key=lambda g: abs(g[1] - (y0 + y1) / 2))
                g = follow(g, ((x0 + x1) / 2, (y0 + y1) / 2))
                if abs(g[1] - g[3]) < 0.1:
                    out.append({"axis": "y", "at": g[1], "value": f.value, "text": f.text,
                                "band": (x0 + x1) / 2})
    for ax in ("x", "y"):
        zero = [o for o in out if o["axis"] == ax and o["value"] == 0]
        if not zero:
            out = [o for o in out if o["axis"] != ax]
            continue
        z, band = zero[0]["at"], zero[0]["band"]
        # an ordinate stands in line with its 0; anything else is a weld size or a note
        out = [o for o in out if o["axis"] != ax or abs(o["band"] - band) < 12]
        for o in out:
            if o["axis"] == ax:
                o["zero"] = z
    return out


# --------------------------------------------------------------------------
# The solve
# --------------------------------------------------------------------------

def _dims(p):
    return sorted(p["dims"]) if p.get("dims") else None


def solve(pdf, parts: list[dict], title_scale: float, bill_box) -> dict | None:
    """Place a step-built plate weldment, or None if the sheet is not one."""
    plates = [p for p in parts if p["kind"] == "PLATE" and p.get("dims")]
    if len(plates) != len(parts) or not plates:
        return None
    base = max(plates, key=lambda p: _dims(p)[1] * _dims(p)[2])
    if base["qty"] != 1:
        return None
    bt, bw, bL = _dims(base)
    doc = pymupdf.open(pdf)

    # The base plate's view on each sheet: a drawn shape exactly its size.
    views, scale, pen_of = {}, None, {}
    for k in SCALE_FACTORS:
        s = title_scale * k
        found = {}
        for i, page in enumerate(doc):
            pens = Counter(round(d.get("width") or 0, 2) for d in drawings(page) if _solid(d))
            for pen, n in pens.most_common():
                if n < 20:
                    continue
                for b in components(page, pen):
                    w_, h_ = (b[2] - b[0]) / s, (b[3] - b[1]) / s
                    if (abs(w_ - bw) < 1.5 and abs(h_ - bL) < 1.5) or (abs(w_ - bL) < 1.5 and abs(h_ - bw) < 1.5):
                        found[i] = b
                        pen_of[i] = pen
                        break
                if i in found:
                    break
        if found:
            views, scale = found, s
            break
    if not views:
        return None
    s = scale
    report = {"notes": [], "refused": [], "placed": [], "unplaced": [], "checks": [],
              "scale": {"pt_per_mm": s, "ratio": f"1:{round(1 / (s / 72 * 25.4)):g}",
                        "from": "the base plate's drawn size" if abs(s - title_scale) > 1e-6
                        else "the title block, agreeing with the base plate's drawn size"},
              "steps": len(doc), "contours": {}}
    if abs(s - title_scale) > 1e-6:
        report["notes"].append(
            f"views drawn at {report['scale']['ratio']}, not the title block's "
            f"1:{round(1 / (title_scale / 72 * 25.4)):g}: the base plate's view is "
            f"{bw:g} x {bL:g} only at {report['scale']['ratio']}")

    first = min(views)
    upright = None

    def frame(i, mirror):
        b = views[i]
        tall = (b[3] - b[1]) >= (b[2] - b[0])

        def f(x, y):
            X = ((b[2] - x) if mirror else (x - b[0])) / s
            Y = (b[3] - y) / s
            return (X, Y) if tall else (Y, X)
        return f

    # Which way round each view is: the outline matches the first one's, or
    # its mirror. A view from the back puts its new parts on the back face.
    from shapely.geometry import LineString, Polygon
    from shapely.ops import polygonize, unary_union

    def reach(p, e=0.35):
        # drawn strokes stop a hair short of the line they meet; reach them
        if len(p) != 2:
            return p
        (x0, y0), (x1, y1) = p
        L = math.dist(p[0], p[1]) or 1.0
        ux, uy = (x1 - x0) / L, (y1 - y0) / L
        return [(x0 - ux * e, y0 - uy * e), (x1 + ux * e, y1 + uy * e)]

    def faces(i, f):
        segs = [reach(p) for p in segments(doc[i], pen_of[i], views[i])]
        lines = [LineString([f(x, y) for x, y in p]) for p in segs]
        return list(polygonize(unary_union(lines)))

    def outline(fs):
        u = unary_union(fs).buffer(0.3).buffer(-0.3)
        if u.geom_type == "MultiPolygon":
            u = max(u.geoms, key=lambda g: g.area)
        return Polygon(u.exterior)

    ref_faces = faces(first, frame(first, False))
    ref = outline(ref_faces)
    side = {first: "front"}
    face_sets = {first: ref_faces}
    for i in views:
        if i == first:
            continue
        best = None
        for mirror in (False, True):
            fs = faces(i, frame(i, mirror))
            iou = outline(fs).intersection(ref).area / outline(fs).union(ref).area
            if best is None or iou > best[0]:
                best = (iou, mirror, fs)
        if best[0] < 0.95:
            report["refused"].append(f"STEP_NOT_REGISTERED: step {i + 1}'s base plate does not match step "
                                     f"{first + 1}'s, drawn or mirrored (overlap {best[0]:.2f})")
            return report
        side[i] = "back" if best[1] else "front"
        face_sets[i] = best[2]
    report["notes"].append("steps " + ", ".join(f"{i + 1} {'from the back' if side[i] == 'back' else 'from the front'}"
                                                for i in sorted(views)))

    # The base plate: its outline, and what both faces show cut through it.
    outer = ref
    cut = []
    backs = [i for i in views if side[i] == "back"]
    if backs:
        for fpoly in ref_faces:
            if fpoly.area < 4.0 or fpoly.area > 0.25 * outer.area:
                continue
            if any(any(g.area > 0 and fpoly.symmetric_difference(g).area < 0.08 * fpoly.area
                       for g in face_sets[b]) for b in backs):
                if not any(c.contains(fpoly.representative_point()) and c.area > fpoly.area for c in cut):
                    cut = [c for c in cut if not fpoly.contains(c.representative_point())] + [fpoly]
    else:
        report["notes"].append("no step is drawn from the back, so the base plate's cut-outs are not read")
    ox, oy = outer.bounds[0], outer.bounds[1]

    def pts(poly):
        c = list(poly.simplify(0.2).exterior.coords)[:-1]
        # part frame: x along the length (Y here), y across the width (X here)
        return [(round(y - oy, 2), round(x - ox, 2)) for x, y in c]
    report["contours"][base["no"]] = {"outer": pts(outer), "inner": [pts(c) for c in cut]}
    report["notes"].append(f"base plate outline traced from step {first + 1}; {len(cut)} cut-outs seen from "
                           "both faces")
    report["placed"].append({"no": base["no"], "role": "base plate", "x": (0.0, bw), "y": (0.0, bL),
                             "loc": (round(bw / 2, 2), round(bL / 2, 2), -bt),
                             "axis": (0.0, 0.0, 1.0), "ref": (1.0, 0.0, 0.0),
                             "match": "outline", "proved_by": []})

    # Every other part, step by step.
    cands = []
    for i in sorted(views):
        b = views[i]
        H, V = axis_lines(doc[i], pen_of[i], b)
        f = frame(i, side[i] == "back")
        tips = balloons(doc[i], {p["no"] for p in parts})
        # a flat part with rounded corners or notches is no rectangle of lines,
        # but it is a drawn shape of its bill size lying on the plate
        shapes = [c for c in components(doc[i], pen_of[i])
                  if c != b and b[0] - 1 <= c[0] and c[2] <= b[2] + 1 and b[1] - 1 <= c[1] and c[3] <= b[3] + 1]
        for p in plates:
            if p is base:
                continue
            t, w, L = _dims(p)
            for kind, (a, c, h) in (("edge", (t, L, w)), ("flat", (w, L, t)), ("end", (t, w, L))):
                found = rectangles(H, V, s, a, c)
                if kind == "flat":
                    found += [q for q in shapes
                              if sorted((round((q[2] - q[0]) / s, 1), round((q[3] - q[1]) / s, 1))) and
                              all(abs(x - y) < 1.5 for x, y in zip(sorted(((q[2] - q[0]) / s, (q[3] - q[1]) / s)), (a, c)))
                              and not any(all(abs(q[k] - r[k]) < 1.0 for k in range(4)) for r in found)]
                for r in found:
                    (X0, Y0), (X1, Y1) = f(r[0], r[1]), f(r[2], r[3])
                    box = (min(X0, X1), min(Y0, Y1), max(X0, X1), max(Y0, Y1))
                    ballooned = any(r[0] - 3 <= x <= r[2] + 3 and r[1] - 3 <= y <= r[3] + 3 for x, y in tips.get(p["no"], []))
                    cands.append({"p": p, "kind": kind, "box": box, "height": h, "side": side[i],
                                  "step": i + 1, "ballooned": ballooned})

    def same(a, b):
        return a["side"] == b["side"] and all(abs(a["box"][k] - b["box"][k]) < 1.0 for k in range(4))

    taken = []
    order = sorted((p for p in plates if p is not base),
                   key=lambda p: (-max((c["ballooned"] for c in cands if c["p"] is p), default=False),
                                  -_dims(p)[2] * _dims(p)[1]))
    chosen = {}
    for p in order:
        for kind in ("edge", "flat", "end"):
            pool = []
            for c in cands:
                if c["p"] is not p or c["kind"] != kind or any(same(c, u) for u in taken):
                    continue
                hit = next((q for q in pool if same(q, c)), None)
                if hit:
                    hit["ballooned"] = hit["ballooned"] or c["ballooned"]
                else:
                    pool.append(dict(c))
            if len(pool) < p["qty"]:
                continue
            # parts the same size as this one compete for the same rectangles
            twins = [q for q in plates if q is not p and _dims(q)[:3] == _dims(p)[:3]]
            if len(pool) > p["qty"]:
                pool.sort(key=lambda c: (not c["ballooned"], c["step"], c["box"][1], c["box"][0]))
                if twins and not any(c["ballooned"] for c in pool[:p["qty"]]):
                    continue
            # a twin's ballooned rectangle is not this part's
            pool = [c for c in pool if not any(c2["p"] in twins and c2["ballooned"] and same(c2, c)
                                               for c2 in cands)] or pool
            if len(pool) < p["qty"]:
                continue
            pick = pool[:p["qty"]]
            chosen[p["no"]] = pick
            taken += pick
            break

    # Round holes: a circle on the plate's own surface - not inside a part
    # lying on that face - is drilled through the plate. Pads on the back hide
    # some of them there, so either face showing one is enough.
    on_face = defaultdict(list)
    for picks in chosen.values():
        for c in picks:
            on_face[c["side"]].append(c["box"])
    holes = []
    for i, fs in face_sets.items():
        for fpoly in fs:
            a = fpoly.area
            if not (10.0 < a < 3000.0):
                continue
            rnd = 4 * math.pi * a / (fpoly.length ** 2)
            if rnd < 0.85:
                continue
            q = fpoly.centroid
            if any(b0 - 0.5 <= q.x <= b2 + 0.5 and b1 - 0.5 <= q.y <= b3 + 0.5 for b0, b1, b2, b3 in on_face[side[i]]):
                continue
            if not outer.contains(q) or any(c.contains(q) for c in cut):
                continue
            bx = fpoly.bounds
            d = ((bx[2] - bx[0]) + (bx[3] - bx[1])) / 2
            if not any(math.dist((q.x, q.y), h[:2]) < 1.0 for h in holes):
                holes.append((q.x, q.y, d))
    report["holes"] = [{"x": round(y - oy, 2), "y": round(x - ox, 2), "d": round(d, 1)} for x, y, d in holes]
    if holes:
        report["notes"].append(f"{len(holes)} round holes in the base plate, drawn, not dimensioned")

    missing = [p for p in plates if p is not base and p["no"] not in chosen]
    if missing:
        report["notes"].append("not found in any step: " + ", ".join(
            f"item {p['no']} ({p['description']}, {p['qty']} off)" for p in missing))
        report["refused"].append("ASSEMBLY_GEOMETRY_NOT_READ: the step views account for "
                                 f"{len(plates) - len(missing)} of {len(plates)} bill items; parts are listed, not placed")
        report["partial"] = report["placed"]
        report["placed"] = []
        report["unplaced"] = [p["no"] for p in parts]
        return report

    for no, picks in chosen.items():
        p = next(q for q in plates if q["no"] == no)
        t, w, L = _dims(p)
        for c in picks:
            X0, Y0, X1, Y1 = c["box"]
            along_y = (Y1 - Y0) >= (X1 - X0)
            long_ = (0.0, 1.0, 0.0) if along_y else (1.0, 0.0, 0.0)
            short = (1.0, 0.0, 0.0) if along_y else (0.0, 1.0, 0.0)
            up = (0.0, 0.0, 1.0)
            h = c["height"]
            z0 = 0.0 if c["side"] == "front" else -bt - h
            centre = ((X0 + X1) / 2, (Y0 + Y1) / 2, z0 + h / 2)
            Tv, Wv = {"edge": (short, up), "flat": (up, short), "end": (short, long_)}[c["kind"]]
            loc = tuple(round(centre[k] - Tv[k] * t / 2, 2) for k in range(3))
            report["placed"].append({"no": no, "role": f"plate {c['kind']} on the {c['side']}",
                                     "x": (round(X0, 1), round(X1, 1)), "y": (round(Y0, 1), round(Y1, 1)),
                                     "loc": loc, "axis": Tv, "ref": Wv, "match": f"step {c['step']}",
                                     "proved_by": []})
    # The printed ordinates on each step: each must be where it was drawn, and
    # each part edge it lands on is proved by it.
    edges = defaultdict(list)            # (side, axis) -> [(value, placed index)]
    for k, pl in enumerate(report["placed"]):
        sd = "front" if "front" in pl["role"] else "back" if "back" in pl["role"] else "both"
        for ax, (a, b) in (("x", pl["x"]), ("y", pl["y"])):
            for v in (a, b):
                for side_ in (("front", "back") if sd == "both" else (sd,)):
                    edges[(side_, ax)].append((v, k))
    for i in sorted(views):
        f = frame(i, side[i] == "back")
        b = views[i]
        tall = (b[3] - b[1]) >= (b[2] - b[0])
        for o in ordinates(doc[i], b, s):
            if "zero" not in o:
                continue
            drawn = abs(o["at"] - o["zero"]) / s
            ok = abs(drawn - o["value"]) <= 1.0
            # the plate coordinate the line marks
            P = f(o["at"], b[1]) if o["axis"] == "x" else f(b[0], o["at"])
            ax = ("x" if o["axis"] == "x" else "y") if tall else ("y" if o["axis"] == "x" else "x")
            coord = P[0] if ax == "x" else P[1]
            hit = [k for v, k in edges[(side[i], ax)] if abs(v - coord) <= 1.0]
            for k in set(hit):
                if ok:
                    report["placed"][k]["proved_by"].append(f"{o['text']} on step {i + 1}")
            report["checks"].append({"what": f"step {i + 1} ordinate {o['text']}", "printed": o["value"],
                                     "found": f"drawn {drawn:.1f}" + (f", edge of item " + ", ".join(
                                         sorted({str(report['placed'][k]['no']) for k in hit})) if hit else ""),
                                     "ok": ok})
            if not ok:
                report["refused"].append(f"ORDINATE_DISAGREES: step {i + 1}'s {o['text']} is drawn {drawn:.1f}")
    report["notes"].append("placed from the step views; positions are measured off the drawing, "
                           "proved where a printed ordinate lands on them; nothing is released")
    return report
