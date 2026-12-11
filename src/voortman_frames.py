"""Voortman frames of profiled plates (012-6873, 012-6741).

A frame welded from plates of one thickness, each cut to a profile with tabs
and notches, drawn in plan, front, end view and a view from below. A profiled
plate is seldom a rectangle in any view, but seen edge-on it is always a band:
two steel lines its thickness apart. Every view is reduced to its bands; a band
broken by crossing plates may run over several pieces. A plate is placed where
two views see it edge-on at the same thickness position, or where one view does
and another shows the plate's missing size as drawn edges at the band's ends:

    normal Y: horizontal band in plan/below (Y, X extent) + upright band in
              the end view (Y, Z extent)
    normal X: upright band in plan/below (X, Y extent) + in the front (X, Z)
    normal Z: horizontal band in the front (Z, X extent) + in the end view (Z, Y)

The box must be the bill's size. Depth (Y) is registered between plan, view
from below and end view by the bands themselves, not by the views' outlines.
Positions are measured off the drawing; nothing is released.
"""
from __future__ import annotations

import itertools
import math
from collections import Counter, defaultdict

from .voortman_plates import _merge, axis_lines


def bands(H, V, s, t_mm, tol=0.35):
    """Pairs of parallel lines a thickness apart, as pieces along each pair."""
    out = defaultdict(list)            # (orient, k0, k1) -> [(a, b)]
    T = t_mm * s
    for orient, lines in (("h", H), ("v", V)):
        keys = sorted(lines)
        for i, k0 in enumerate(keys):
            for k1 in keys[i + 1:]:
                if k1 - k0 > T + tol:
                    break
                if abs(k1 - k0 - T) > tol:
                    continue
                common = []
                for a0, a1 in lines[k0]:
                    for b0, b1 in lines[k1]:
                        lo, hi = max(a0, b0), min(a1, b1)
                        if hi - lo > 1.5 * T:
                            common.append((lo, hi))
                if common:
                    out[(orient, k0, k1)] = _merge({0: common}, 0.5)[0]
    return out


def spans(pieces, gap_pt):
    """Every run of consecutive pieces whose gaps are bridgeable."""
    out = []
    for i in range(len(pieces)):
        for j in range(i, len(pieces)):
            if j > i and pieces[j][0] - pieces[j - 1][1] > gap_pt:
                break
            out.append((pieces[i][0], pieces[j][1]))
    return out


def solve(sheet: dict, pen: float, s: float, views: dict) -> dict | None:
    page = sheet["page"]
    parts = [p for p in sheet["parts"] if p["kind"] != "NUT"]
    nuts = [p for p in sheet["parts"] if p["kind"] == "NUT"]
    if not parts or any(p["kind"] != "PLATE" for p in parts) or "front" not in views:
        return None
    ts = {sorted(p["dims"])[0] for p in parts}
    if len(ts) != 1 or not ({"plan", "under"} & set(views)) or "side" not in views:
        return None
    t = ts.pop()
    f, sd = views["front"], views["side"]
    right = sd[0] > f[2]
    report = {"notes": [], "refused": [], "placed": [], "unplaced": [], "checks": [],
              "scale": {"pt_per_mm": s, "ratio": sheet["title"]["fields"].get("scale"), "from": "the title block"}}

    lines, bnd = {}, {}
    for name, b in views.items():
        HV = axis_lines(page, pen, (b[0] - 2, b[1] - 2, b[2] + 2, b[3] + 2))
        lines[name] = HV
        bnd[name] = bands(*HV, s, t)

    # Page -> model. X from the front's left, Z from its bottom; Y from the
    # end view, the plan and the view from below registered to it by bands.
    X0, Z0 = f[0], f[3]

    def ys_side(x):
        return ((x - sd[0]) if right else (sd[2] - x)) / s

    side_y = [ys_side(k0 if right else k1) for (o, k0, k1) in bnd["side"] if o == "v"]
    offs = {}
    for name in ("plan", "under"):
        if name not in views:
            continue
        b = views[name]

        def raw(y, name=name, b=b):
            return (b[3] - y) / s if name == "plan" else (y - b[1]) / s
        mine = [min(raw(k0), raw(k1)) for (o, k0, k1) in bnd[name] if o == "h"]
        votes = Counter(round(sy - my, 0) for sy in side_y for my in mine)
        if not votes:
            continue
        d, n = votes.most_common(1)[0]
        if n < 2:
            continue
        # refine to the mean of the agreeing pairs
        agree = [sy - my for sy in side_y for my in mine if abs(sy - my - d) <= 1.0]
        offs[name] = sum(agree) / len(agree)
    if not offs:
        return None
    report["notes"].append("depth registered to the end view: " + ", ".join(
        f"{n} {d:+.1f} mm" for n, d in offs.items()))

    def to3(view, x, y):
        if view == "front":
            return {"X": (x - X0) / s, "Z": (Z0 - y) / s}
        if view == "side":
            return {"Y": ys_side(x), "Z": (sd[3] - y) / s}
        b = views[view]
        Y = ((b[3] - y) / s if view == "plan" else (y - b[1]) / s) + offs[view]
        return {"X": (x - X0) / s, "Y": Y}

    def closed(name, o, k0, k1, at):
        """Is the band's end at page coordinate `at` capped by a drawn edge?"""
        H, V = lines[name]
        pool = V if o == "h" else H          # a cap runs across the band
        for key, ivs in pool.items():
            if abs(key - at) > 0.4:
                continue
            if any(a <= k0 + 0.3 and b >= k1 - 0.3 for a, b in ivs):
                return True
        return False

    # Each band as the model ranges it gives: thickness axis + extent axis.
    seen = []           # (view, normal axis, (lo, hi) across, extent axis, [(a, b) spans])
    open_ends = []      # (view, normal, (lo, hi), along, fixed end, direction)
    band_pieces = {}    # (view, normal, (lo, hi), along) -> model pieces

    def cover(name, across, rng, along, ext):
        mp = band_pieces.get((name, across, rng, along), [])
        lo, hi = ext
        return sum(max(0.0, min(hi, b) - max(lo, a)) for a, b in mp) / max(hi - lo, 1e-6)
    for name in views:
        if name in ("plan", "under") and name not in offs:
            continue
        for (o, k0, k1), pieces in bnd[name].items():
            # a horizontal band lies along page x
            if o == "h":
                c0, c1 = to3(name, 0, k0), to3(name, 0, k1)
                across = [k for k in c0 if abs(c0[k] - c1[k]) > 1e-6][0]
                along = [k for k in c0 if k != across][0]
                sp = [tuple(sorted((to3(name, a, k0)[along], to3(name, b_, k0)[along])))
                      for a, b_ in spans(pieces, 1e9)]
            else:
                c0, c1 = to3(name, k0, 0), to3(name, k1, 0)
                across = [k for k in c0 if abs(c0[k] - c1[k]) > 1e-6][0]
                along = [k for k in c0 if k != across][0]
                sp = [tuple(sorted((to3(name, k0, a)[along], to3(name, k0, b_)[along])))
                      for a, b_ in spans(pieces, 1e9)]
            rng = tuple(sorted((c0[across], c1[across])))
            seen.append((name, across, rng, along, sp))
            if o == "h":
                mp = [tuple(sorted((to3(name, a, k0)[along], to3(name, b_, k0)[along]))) for a, b_ in pieces]
            else:
                mp = [tuple(sorted((to3(name, k0, a)[along], to3(name, k0, b_)[along]))) for a, b_ in pieces]
            band_pieces[(name, across, rng, along)] = mp
            # a band that stops with no edge across it runs on out of sight
            for a, b_ in spans(pieces, 1e9):
                ca, cb = closed(name, o, k0, k1, a), closed(name, o, k0, k1, b_)
                if ca == cb:
                    continue
                fixed, free = (a, b_) if ca else (b_, a)
                P = (lambda u: to3(name, u, k0)[along]) if o == "h" else (lambda u: to3(name, k0, u)[along])
                f_, g_ = P(fixed), P(free)
                open_ends.append((name, across, rng, along, f_, 1.0 if g_ > f_ else -1.0, abs(g_ - f_)))

    # A plate passing through another (a tab through a slot, or the plate
    # running on past one it crosses) shows its band stopping at the other's
    # band: an end may run on through it by one thickness.
    perp = defaultdict(list)          # (view, axis) -> [(lo, hi)] of bands across that axis
    for name, across, rng, along, sp in seen:
        perp[(name, across)].append(rng)
    grown = []
    for name, across, rng, along, sp in seen:
        out = set(sp)
        for a, b in sp:
            starts = [a] + [lo for lo, hi in perp[(name, along)] if abs(hi - a) < 0.6]
            ends = [b] + [hi for lo, hi in perp[(name, along)] if abs(lo - b) < 0.6]
            for a2 in starts:
                for b2 in ends:
                    out.add((a2, b2))
        grown.append((name, across, rng, along, sorted(out)))
    seen = grown

    dims_of = {p["no"]: sorted(p["dims"]) for p in parts}

    near_miss = []      # (part no, box): one size drawn short of the bill

    def fits(box, dims, no=None):
        sizes = sorted(box[k][1] - box[k][0] for k in "XYZ")
        if all(abs(a - b) <= 1.5 for a, b in zip(sizes, dims)):
            return True
        if no is not None:
            for perm in itertools.permutations("XYZ"):
                d = [dims[i] - (box[k][1] - box[k][0]) for i, k in enumerate(perm)]
                short = [i for i in range(3) if abs(d[i]) > 1.5]
                if len(short) == 1 and 1.5 < d[short[0]] <= 2 * t + 1.5:
                    near_miss.append((no, dict(box), perm[short[0]], d[short[0]]))
                    break
        return False

    boxes = []
    for (n1, ax1, r1, al1, sp1), (n2, ax2, r2, al2, sp2) in itertools.combinations(seen, 2):
        if n1 == n2 or ax1 != ax2 or al1 == al2:
            continue
        if abs(r1[0] - r2[0]) > 1.2 or abs(r1[1] - r2[1]) > 1.2:
            continue
        for a in sp1:
            for b in sp2:
                box = {ax1: ((r1[0] + r2[0]) / 2, (r1[1] + r2[1]) / 2), al1: a, al2: b}
                for no, dims in dims_of.items():
                    if fits(box, dims, no):
                        q = cover(n1, ax1, r1, al1, a) + cover(n2, ax2, r2, al2, b)
                        boxes.append({"no": no, "box": box, "views": {n1, n2}, "q": q})

    # An open band: from its capped end, the bill's size in that direction,
    # with the other size from a band or the face-on edges as before.
    for name, across, rng, along, fixed, sign, seen_len in open_ends:
        for no, dims in dims_of.items():
            for L_ in set(dims[1:]):
                if L_ < seen_len - 1.0:
                    continue
                ext = tuple(sorted((fixed, fixed + sign * L_)))
                for name2, across2, rng2, along2, sp2 in seen:
                    if name2 == name or across2 != across or along2 == along:
                        continue
                    if abs(rng2[0] - rng[0]) > 1.2 or abs(rng2[1] - rng[1]) > 1.2:
                        continue
                    for b2 in sp2:
                        box = {across: rng, along: ext, along2: b2}
                        if fits(box, dims):
                            boxes.append({"no": no, "box": box, "views": {name, name2}, "edge": True})

    # One band, completed by the face-on view's edges of the missing size at
    # the band's own ends.
    for name, across, rng, along, sp in seen:
        missing_axis = ({"X", "Y", "Z"} - {across, along}).pop()
        for vw in views:
            if vw == name or (vw in ("plan", "under") and vw not in offs):
                continue
            shows = set(to3(vw, 0, 0))
            if shows != {along, missing_axis}:
                continue
            H, V = lines[vw]
            along_is_x = to3(vw, 1, 0)[along] != to3(vw, 0, 0)[along]
            pool = V if along_is_x else H          # lines running along the missing axis
            runs = []
            for key, ivs in pool.items():
                for a_, b_ in _merge({0: ivs}, 1.0)[0]:
                    q0 = to3(vw, *((key, a_) if along_is_x else (a_, key)))
                    q1 = to3(vw, *((key, b_) if along_is_x else (b_, key)))
                    runs.append((q0[along], tuple(sorted((q0[missing_axis], q1[missing_axis])))))
            for a, b in sp:
                for at, mr in runs:
                    if min(abs(at - a), abs(at - b)) > 0.6:
                        continue
                    box = {across: rng, along: (a, b), missing_axis: mr}
                    for no, dims in dims_of.items():
                        if fits(box, dims):
                            boxes.append({"no": no, "box": box, "views": {name, vw}, "edge": True})

    # A plate square to a view is a closed shape there, of two of its sizes;
    # the band of it in another view gives where it stands across.
    from shapely.geometry import LineString
    from shapely.ops import polygonize, unary_union
    from .voortman_plates import segments as _segments

    def reach(p_, e=0.35):
        if len(p_) != 2:
            return p_
        (x0, y0), (x1, y1) = p_
        L_ = math.dist(p_[0], p_[1]) or 1.0
        ux, uy = (x1 - x0) / L_, (y1 - y0) / L_
        return [(x0 - ux * e, y0 - uy * e), (x1 + ux * e, y1 + uy * e)]

    shapes = []
    for vw, b in views.items():
        if vw in ("plan", "under") and vw not in offs:
            continue
        segs = [reach(q) for q in _segments(page, pen, (b[0] - 2, b[1] - 2, b[2] + 2, b[3] + 2))]
        lines_ = [LineString(q) for q in segs if len(q) >= 2]
        faces = list(polygonize(unary_union(lines_)))
        # a face, or two faces split by a line of something in front
        polys = faces + [a.union(c) for a, c in itertools.combinations(faces, 2)
                         if a.distance(c) < 0.5 and a.area > 100 and c.area > 100]
        for poly in polys:
            if poly.geom_type != "Polygon":
                continue
            x0_, y0_, x1_, y1_ = poly.bounds
            q0, q1 = to3(vw, x0_, y1_), to3(vw, x1_, y0_)
            rng2 = {k: tuple(sorted((q0[k], q1[k]))) for k in q0}
            shapes.append((vw, rng2, poly))
    def grow(vw, rng2):
        """The shape's sides that stop against a plate seen edge-on in the same
        view may run on through it (tabs through slots): every such variant."""
        opts = {}
        for k, (lo, hi) in rng2.items():
            los, his = {lo}, {hi}
            for name, across, rng, along, sp in seen:
                if name != vw or across != k:
                    continue
                if abs(rng[1] - lo) < 0.8:
                    los.add(rng[0])
                if abs(rng[0] - hi) < 0.8:
                    his.add(rng[1])
            opts[k] = [(a, b) for a in los for b in his]
        keys = list(opts)
        for combo in itertools.product(*(opts[k] for k in keys)):
            yield dict(zip(keys, combo))

    for vw, rng0, poly in shapes:
        normal = ({"X", "Y", "Z"} - set(rng0)).pop()
        for rng2 in grow(vw, rng0):
            for name, across, rng, along, sp in seen:
                if across != normal or along not in rng2:
                    continue
                # the band lies along the shape on the axis they share: all of
                # it, or a tab of it poking through a plate in front
                lo, hi = rng2[along]
                if not any(a >= lo - 1.0 and b <= hi + 1.0 or (a <= lo + 1.0 and b >= hi - 1.0) for a, b in sp):
                    continue
                box = {normal: rng, **rng2}
                for no, dims in dims_of.items():
                    if fits(box, dims, no):
                        q = 1.0 + cover(name, across, rng, along, rng2[along])
                        boxes.append({"no": no, "box": box, "views": {vw, name}, "shape": (vw, poly),
                                      "edge": rng2 != rng0, "q": q})

    def overlap(b1, b2):
        v = 1.0
        for k in "XYZ":
            lo, hi = max(b1[k][0], b2[k][0]), min(b1[k][1], b2[k][1])
            if hi - lo <= 0.5:
                return 0.0
            v *= hi - lo
        return v

    def vol(b):
        return math.prod(b[k][1] - b[k][0] for k in "XYZ")

    # Drawn steel edges of every view, in model coordinates, and which way
    # each view looks: a plate square to a view shows its outline there unless
    # something nearer hides it.
    drawn = {}
    for vw in views:
        if vw in ("plan", "under") and vw not in offs:
            continue
        H, V = lines[vw]
        segs_m = []
        for key, ivs in H.items():
            for a_, b_ in ivs:
                q0, q1 = to3(vw, a_, key), to3(vw, b_, key)
                kc = [k for k in q0 if abs(q0[k] - q1[k]) < 1e-6][0]
                ka = [k for k in q0 if k != kc][0]
                segs_m.append((kc, q0[kc], ka, min(q0[ka], q1[ka]), max(q0[ka], q1[ka])))
        for key, ivs in V.items():
            for a_, b_ in ivs:
                q0, q1 = to3(vw, key, a_), to3(vw, key, b_)
                kc = [k for k in q0 if abs(q0[k] - q1[k]) < 1e-6][0]
                ka = [k for k in q0 if k != kc][0]
                segs_m.append((kc, q0[kc], ka, min(q0[ka], q1[ka]), max(q0[ka], q1[ka])))
        idx = defaultdict(list)
        for kc, cv, sa, s0, s1 in segs_m:
            idx[(kc, sa, round(cv))].append((cv, s0, s1))
        drawn[vw] = idx
    looks = {"plan": ("Z", +1), "under": ("Z", -1), "front": ("Y", -1), "side": ("X", +1 if right else -1)}

    undrawn_cache = {}

    def _undrawn_parts(b, others):
        """This box's outline samples that are in no drawn line, each with the
        candidate boxes that could hide it: (length, {ids of hiders})."""
        out = []
        box = b["box"]
        for vw, segs_m in drawn.items():
            d, sgn = looks[vw]
            if min(box, key=lambda k: box[k][1] - box[k][0]) != d:
                continue
            a1, a2 = sorted({"X", "Y", "Z"} - {d})
            for ke, kv, kalong in ((a1, box[a1][0], a2), (a1, box[a1][1], a2), (a2, box[a2][0], a1), (a2, box[a2][1], a1)):
                lo, hi = box[kalong]
                n_ = max(2, int((hi - lo) / 10))
                for j in range(n_):
                    u = lo + (hi - lo) * (j + 0.5) / n_
                    r_ = round(kv)
                    if any(abs(cv - kv) < 0.8 and s0 - 0.5 <= u <= s1 + 0.5
                           for rr in (r_ - 1, r_, r_ + 1) for cv, s0, s1 in segs_m.get((ke, kalong, rr), ())):
                        continue
                    pt = {ke: kv, kalong: u}
                    hiders = set()
                    for o in others:
                        if o is b:
                            continue
                        ob = o["box"]
                        nearer = ob[d][0] >= box[d][1] - 0.5 if sgn > 0 else ob[d][1] <= box[d][0] + 0.5
                        if nearer and all(ob[k][0] + 0.5 < pt[k] < ob[k][1] - 0.5 for k in pt):
                            hiders.add(id(o))
                    out.append(((hi - lo) / n_, hiders))
        return out

    def undrawn(pick):
        """Length of outline that would be in plain sight and is not drawn."""
        allb = [b for bs in pick.values() for b in bs]
        ids = {id(b) for b in allb}
        miss = 0.0
        for b in allb:
            parts_ = undrawn_cache.get(id(b))
            if parts_ is None:
                continue
            for w_, hiders in parts_:
                if not (hiders & ids):
                    miss += w_
        return miss

    def choose(boxes, fixed=None):
        # Nothing lies outside the frame the views draw.
        extent = {}
        for vw in view_axes if False else views:
            if vw in ("plan", "under") and vw not in offs:
                continue
            b = views[vw]
            q0, q1 = to3(vw, b[0], b[3]), to3(vw, b[2], b[1])
            for k in q0:
                lo, hi = sorted((q0[k], q1[k]))
                e = extent.get(k, (lo, hi))
                extent[k] = (min(e[0], lo), max(e[1], hi))
        boxes = [b for b in boxes if all(extent[k][0] - 2 <= b["box"][k][0] and b["box"][k][1] <= extent[k][1] + 2
                                         for k in "XYZ" if k in extent)]

        # Unique boxes per part, most-seen first; parts with fewest candidates first.
        uniq = defaultdict(list)
        for b in boxes:
            hit = next((u for u in uniq[b["no"]] if all(abs(u["box"][k][i] - b["box"][k][i]) < 1.0
                                                        for k in "XYZ" for i in (0, 1))), None)
            if hit:
                hit["views"] |= b["views"]
                hit["q"] = max(hit.get("q", 0.5), b.get("q", 0.5))
            else:
                uniq[b["no"]].append(dict(b))
        # How well the drawing bears a box out: in every view that should see the
        # plate edge-on, the share of its extent drawn there as a band.
        view_axes = {vw: set(to3(vw, 0, 0)) for vw in views if not (vw in ("plan", "under") and vw not in offs)}
        for lst in uniq.values():
            for b in lst:
                box = b["box"]
                normal = min(box, key=lambda k: box[k][1] - box[k][0])
                q = 0.5 if b.get("shape") else 0.0
                for vw, axes in view_axes.items():
                    if normal not in axes:
                        continue
                    along = (axes - {normal}).pop()
                    best_c = 0.0
                    for (name, across, rng, al), mp in band_pieces.items():
                        if name != vw or across != normal or al != along:
                            continue
                        if abs(rng[0] - box[normal][0]) > 1.2 or abs(rng[1] - box[normal][1]) > 1.2:
                            continue
                        best_c = max(best_c, cover(name, across, rng, al, box[along]))
                    q += best_c
                b["q"] = q
                # the band pieces this box would account for
                ex = {}
                for vw, axes in view_axes.items():
                    for normal_ in axes:
                        if box[normal_][1] - box[normal_][0] > 1.5 * t:
                            continue
                        along = (axes - {normal_}).pop()
                        for key, mp in band_pieces.items():
                            name, across, rng, al = key
                            if name != vw or across != normal_ or al != along:
                                continue
                            if abs(rng[0] - box[normal_][0]) > 1.2 or abs(rng[1] - box[normal_][1]) > 1.2:
                                continue
                            lo, hi = box[along]
                            for i, (a, c) in enumerate(mp):
                                ov = max(0.0, min(hi, c) - max(lo, a))
                                if ov > 0:
                                    ex[(key, i)] = max(ex.get((key, i), 0.0), ov)
                b["explains"] = ex

        # One box per piece, all at once: the most-seen boxes that fit together,
        # no two plates in the same steel.
        fixed = fixed or {}
        order = sorted((q for q in parts if q["no"] not in fixed), key=lambda q: len(uniq.get(q["no"], [])))
        cand = {p["no"]: sorted(uniq.get(p["no"], []), key=lambda b: -(b.get("q", 0.5) + 0.5 * len(b["views"])))[:12]
                for p in parts}

        pool_all = [b for c in cand.values() for b in c] + [b for bs in (fixed or {}).values() for b in bs]
        for b in pool_all:
            if id(b) not in undrawn_cache:
                undrawn_cache[id(b)] = _undrawn_parts(b, pool_all)

        def clash(b, taken):
            return any(overlap(b["box"], o["box"]) > 0.3 * min(vol(b["box"]), vol(o["box"])) for o in taken)

        best = {"n": -1, "score": -1, "pick": {}}
        budget = [20000]

        def explained(pick):
            got = {}
            for bs in pick.values():
                for b in bs:
                    for k_, v_ in b.get("explains", {}).items():
                        got[k_] = max(got.get(k_, 0.0), v_)
            return sum(got.values())

        def search(i, taken, pick, n, score):
            budget[0] -= 1
            if budget[0] < 0:
                return
            if n >= best["n"]:
                sc = explained(pick)
                # what would show and is not drawn counts against it; only
                # worth working out when the drawing explained could still win
                if n > best["n"] or sc > best["score"]:
                    sc -= 0.5 * undrawn(pick)
                    if n > best["n"] or sc > best["score"]:
                        best.update(n=n, score=sc, pick={k: list(v) for k, v in pick.items()})
            if i == len(order):
                return
            p = order[i]
            # bound: even placing every remaining piece cannot beat the best
            if n + sum(q["qty"] for q in order[i:]) < best["n"]:
                return
            combos = itertools.combinations(cand[p["no"]], p["qty"]) if len(cand[p["no"]]) >= p["qty"] else []
            for combo in combos:
                ok, added = True, []
                for b in combo:
                    if clash(b, taken + added):
                        ok = False
                        break
                    added.append(b)
                if not ok:
                    continue
                pick[p["no"]] = list(combo)
                search(i + 1, taken + added, pick, n + p["qty"], score + sum(b.get("q", 0.5) + 0.5 * len(b["views"]) for b in combo))
                del pick[p["no"]]
            search(i + 1, taken, pick, n, score)        # this part left unplaced

        base_taken = [b for bs in fixed.values() for b in bs]
        search(0, base_taken, {k: list(v) for k, v in fixed.items()},
               sum(len(v) for v in fixed.values()), 0)
        chosen = defaultdict(list, best["pick"])
        return chosen, extent

    chosen, extent = choose(boxes)

    # Second round: plates hung from a tab, and plates drawn short of the bill,
    # proposed against what the first round placed.
    placed_boxes = [b for bs in chosen.values() for b in bs]
    accounted = set()
    for b in placed_boxes:
        accounted |= set((b.get("explains") or {}).keys())
    extra = []
    tab_lines = {}
    for (o, k0, k1), pieces in [(k_, v_) for vw_ in ("plan", "under", "front") if vw_ in bnd
                                for k_, v_ in bnd[vw_].items()]:
        pass
    for name, across, rng, along, sp in seen:
        if name not in ("plan", "under", "front"):
            continue
        for i_, (a, c) in enumerate(band_pieces.get((name, across, rng, along), [])):
            if c - a > 3 * t or ((name, across, rng, along), i_) in accounted:
                continue
            # a tab is short on both its sides: neither line runs on as
            # another plate's edge
            H_, V_ = lines[name]
            pool_ = None
            for (o_, k0_, k1_), pcs in bnd[name].items():
                c0_, c1_ = (to3(name, 0, k0_), to3(name, 0, k1_)) if o_ == "h" else (to3(name, k0_, 0), to3(name, k1_, 0))
                ac_ = [k for k in c0_ if abs(c0_[k] - c1_[k]) > 1e-6][0]
                if ac_ == across and abs(min(c0_[ac_], c1_[ac_]) - rng[0]) < 0.3:
                    pool_ = ((H_ if o_ == "h" else V_), k0_, k1_, o_)
                    break
            if pool_ is not None:
                ln, k0_, k1_, o_ = pool_
                walls_ = sorted({v_ for o in placed_boxes for v_ in o["box"][along]
                                 if min(o["box"], key=lambda k: o["box"][k][1] - o["box"][k][0]) == along})
                ext_ = []
                for kk in (k0_, k1_):
                    got_ = None
                    for x0_, x1_ in ln.get(kk, []):
                        q0_ = to3(name, *((x0_, kk) if o_ == "h" else (kk, x0_)))[along]
                        q1_ = to3(name, *((x1_, kk) if o_ == "h" else (kk, x1_)))[along]
                        lo_, hi_ = sorted((q0_, q1_))
                        if lo_ <= (a + c) / 2 <= hi_:
                            got_ = (lo_, hi_)
                    ext_.append(got_)
                if None in ext_:
                    continue

                def is_tab(e):
                    return abs((e[1] - e[0]) - (c - a)) <= 1.0

                def wall_to_wall(e):
                    return any(abs(e[0] - w) < 0.8 for w in walls_) and any(abs(e[1] - w) < 0.8 for w in walls_)
                # one side is the tab itself; the other the tab too, or the
                # hidden plate's own edge showing between two walls
                if not any(is_tab(e1) and (is_tab(e2) or wall_to_wall(e2))
                           for e1, e2 in ((ext_[0], ext_[1]), (ext_[1], ext_[0]))):
                    continue
            depth = ({"X", "Y", "Z"} - {across, along}).pop()
            hosts = []
            for host in placed_boxes:
                hb = host["box"]
                hn = min(hb, key=lambda k: hb[k][1] - hb[k][0])
                if hn != depth:
                    continue
                # the tab comes up through the host (a slot at its very end too)
                if not (hb[across][0] - t <= rng[0] and rng[1] <= hb[across][1] + t
                        and hb[along][0] - 1 <= a and c <= hb[along][1] + 1):
                    continue
                hosts.append(host)
            # what the view sees a tab through is the plate nearest to it
            if hosts:
                if name == "plan":
                    hosts = [max(hosts, key=lambda h: h["box"][depth][1])]
                else:
                    hosts = [min(hosts, key=lambda h: h["box"][depth][0])]
            for host in hosts:
                hb = host["box"]
                # flush with the host's face toward the viewer, hanging away
                toward_high = name == "plan" or (name == "front" and False)
                face = hb[depth][1] if name == "plan" else hb[depth][0]
                sign = -1.0 if name == "plan" else 1.0
                walls = sorted({v_ for o in placed_boxes for v_ in o["box"][along]
                                if min(o["box"], key=lambda k: o["box"][k][1] - o["box"][k][0]) == along})
                for no, dims in dims_of.items():
                    if len(chosen.get(no, [])) >= next(p["qty"] for p in parts if p["no"] == no):
                        continue
                    for w_, L_ in ((dims[1], dims[2]), (dims[2], dims[1])):
                        for g0 in walls:
                            for lo in (g0, g0 - w_):
                                hi = lo + w_
                                if not (lo - 0.6 <= a and c <= hi + 0.6):
                                    continue
                                if not any(abs(hi - g) < 0.6 for g in walls):
                                    continue
                                dz = tuple(sorted((face, face + sign * L_)))
                                box = {across: rng, along: (lo, hi), depth: dz}
                                extra.append({"no": no, "box": box, "views": {name}, "q": 0.3,
                                              "hung": f"tab through the plate in the {name} view"})
    lo_ext = {k: extent[k][0] for k in extent}
    hi_ext = {k: extent[k][1] for k in extent}
    for no, box, k, d in near_miss:
        if len(chosen.get(no, [])) >= next(p["qty"] for p in parts if p["no"] == no):
            continue
        b2 = dict(box)
        if abs(box[k][0] - lo_ext[k]) < 1.0:
            b2[k] = (box[k][0], box[k][1] + d)
        elif abs(box[k][1] - hi_ext[k]) < 1.0:
            b2[k] = (box[k][0] - d, box[k][1])
        else:
            continue
        extra.append({"no": no, "box": b2, "views": {"drawn short"}, "q": 0.2,
                      "short": f"drawn {d:.1f} mm short of the bill: the rest runs hidden"})
    if extra:
        boxes = boxes + extra
    chosen, extent = choose(boxes, fixed=dict(chosen))

    missing = [p for p in parts if len(chosen.get(p["no"], [])) != p["qty"]]
    if missing:
        report["notes"].append("not accounted for: " + ", ".join(
            f"item {p['no']} ({p['description']}) {len(chosen.get(p['no'], []))} of {p['qty']}" for p in missing))
        report["refused"].append("ASSEMBLY_GEOMETRY_NOT_READ: the views' edge-on plates account for "
                                 f"{len(parts) - len(missing)} of {len(parts)} bill items; parts are listed, not placed")
        report["partial"] = [{"no": no, "box": b["box"], "views": sorted(b["views"]), "shape": bool(b.get("shape"))}
                             for no, bs in chosen.items() for b in bs]
        report["unplaced"] = [p["no"] for p in sheet["parts"]]
        return report

    unit = {"X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}
    for no, picks in chosen.items():
        tt, w, L = dims_of[no]
        for b in picks:
            box = b["box"]
            size = {k: box[k][1] - box[k][0] for k in "XYZ"}
            kt = min(size, key=lambda k: abs(size[k] - tt))
            rest = {k: v for k, v in size.items() if k != kt}
            kw = min(rest, key=lambda k: abs(rest[k] - w))
            Tv, Wv = unit[kt], unit[kw]
            centre = tuple((box[k][0] + box[k][1]) / 2 for k in "XYZ")
            loc = tuple(round(centre[i] - Tv[i] * tt / 2, 2) for i in range(3))
            how = b.get("hung") or b.get("short")
            if how:
                report["notes"].append(f"item {no}: {how}")
            report["placed"].append({"no": no, "role": f"plate, normal {kt}" + (" (inferred)" if how else ""),
                                     "x": tuple(round(v, 1) for v in box["X"]),
                                     "y": tuple(round(v, 1) for v in box["Y"]),
                                     "z": tuple(round(v, 1) for v in box["Z"]),
                                     "loc": loc, "axis": Tv, "ref": Wv,
                                     "match": " and ".join(sorted(b["views"])), "proved_by": []})
    # Each plate's profile, from the view that sees it square on: what is drawn
    # inside its box and not claimed by a nearer plate, plus whatever of it a
    # nearer plate hides (taken as solid). Nearest first, so a farther plate
    # does not take a nearer one's outline.
    from shapely.geometry import Polygon, box as sbox
    face_cache = {}

    def faces_in(vw):
        if vw not in face_cache:
            b = views[vw]
            segs = [reach(q) for q in _segments(page, pen, (b[0] - 2, b[1] - 2, b[2] + 2, b[3] + 2))]
            a1, a2 = sorted(set(to3(vw, 0, 0)))
            ls = []
            for q in segs:
                if len(q) < 2:
                    continue
                pts = [to3(vw, x, y) for x, y in q]
                ls.append(LineString([(pp[a1], pp[a2]) for pp in pts]))
            face_cache[vw] = (a1, a2, list(polygonize(unary_union(ls))))
        return face_cache[vw]

    report["contours"] = {}
    regions = defaultdict(list)        # view -> [(nearness, region)]
    order_ = []
    for i_, pl in enumerate(report["placed"]):
        bx = {"X": pl["x"], "Y": pl["y"], "Z": pl["z"]}
        normal = min(bx, key=lambda k: bx[k][1] - bx[k][0])
        vws = [vw for vw in views if looks.get(vw, (None,))[0] == normal and vw in drawn]
        if not vws:
            continue

        def in_front(vw_):
            d_, sg_ = looks[vw_]
            o_axes = [k for k in "XYZ" if k != d_]
            n_ = 0
            for pl2 in report["placed"]:
                b2 = {"X": pl2["x"], "Y": pl2["y"], "Z": pl2["z"]}
                if b2 == bx:
                    continue
                nearer_ = b2[d_][0] >= bx[d_][1] - 0.5 if sg_ > 0 else b2[d_][1] <= bx[d_][0] + 0.5
                if nearer_ and all(min(b2[k][1], bx[k][1]) - max(b2[k][0], bx[k][0]) > 1 for k in o_axes):
                    n_ += 1
            return n_
        vw = min(vws, key=in_front)
        d, sgn = looks[vw]
        near = bx[d][1] if sgn > 0 else -bx[d][0]
        order_.append((vw, -near, i_, bx))
    for vw, _neg, i_, bx in sorted(order_):
        a1, a2, fcs = faces_in(vw)
        rect = sbox(bx[a1][0], bx[a2][0], bx[a1][1], bx[a2][1])
        nearer = unary_union([r for _, r in regions[vw]]) if regions[vw] else None
        mine = [f for f in fcs if rect.buffer(0.5).contains(f.representative_point())
                and not (nearer is not None and nearer.contains(f.representative_point()))]
        vis = unary_union(mine) if mine else None
        hid = rect.intersection(nearer) if nearer is not None else None
        parts_ = [g for g in (vis, hid) if g is not None and not g.is_empty]
        if not parts_:
            continue
        reg = unary_union(parts_).buffer(0.3).buffer(-0.3).intersection(rect)
        if reg.geom_type == "MultiPolygon":
            reg = max(reg.geoms, key=lambda g: g.area)
        if reg.is_empty or reg.geom_type != "Polygon":
            continue
        reg = Polygon(reg.exterior).simplify(0.3)
        regions[vw].append((_neg, reg))
        if reg.area > 0.97 * rect.area or reg.area < 0.3 * rect.area:
            continue                       # a plain rectangle, or not traced well enough
        pl = report["placed"][i_]
        # into the part's own frame: x along its length, y across its width
        Tv, Wv = pl["axis"], pl["ref"]
        kw = "XYZ"[[abs(c) for c in Wv].index(1.0)]
        kl = ({a1, a2} - {kw}).pop()
        cross = [Tv[1] * Wv[2] - Tv[2] * Wv[1], Tv[2] * Wv[0] - Tv[0] * Wv[2], Tv[0] * Wv[1] - Tv[1] * Wv[0]]
        lsign = cross["XYZ".index(kl)]
        L0, L1 = bx[kl]
        W0 = bx[kw][0]
        pts = []
        for xg, yg in list(reg.exterior.coords)[:-1]:
            g = {a1: xg, a2: yg}
            xl = (g[kl] - L0) if lsign > 0 else (L1 - g[kl])
            pts.append((round(xl, 2), round(g[kw] - W0, 2)))
        report["contours"].setdefault(pl["no"], {"outer": pts, "inner": [], "view": vw})
    if report["contours"]:
        report["notes"].append("profiles traced from the face-on views for items "
                               + ", ".join(str(n) for n in sorted(report["contours"])))

    if nuts:
        report["notes"].append("not placed: " + ", ".join(p["description"] for p in nuts)
                               + " (a fastener spot-welded in place; listed with the parts)")
    report["notes"].append("placed from the edge-on plates in the " + ", ".join(sorted(views))
                           + " views; positions measured off the drawing, nothing released")
    return report
