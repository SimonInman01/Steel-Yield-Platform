"""Voortman weldments drawn in three views: plan, front and an end view (012-6730).

The front view lies under the plan (same page x: the member's X) and beside the
end view (same page y: height Z); plan and end view share the depth Y. Every
plate, bar and block of the bill is a box of its bill sizes, and in a view where
it is square to the page it is drawn as a rectangle of two of them. A box is
placed where two views agree on it: plan and front on X, front and end view on
Z, plan and end view on Y. A part only partly seen in its second view (behind
another, or hidden and drawn dashed) is completed by one drawn edge there of
the missing size, at the box's own boundary.

Angles are read from the plan's long edges: the leg's 65 mm footprint, and the
thickness-wide band of the upright leg inside it; the front view gives the
height and which way up the lying leg is.

Positions are measured off the drawing. Printed dimensions in each view are
checked against the edges of what was placed; nothing is released from here.
"""
from __future__ import annotations

import itertools
import math
from collections import defaultdict

from .voortman_plates import _merge, _solid, axis_lines, components, rectangles
from .voortman_plates import drawings as _drawings

HIDDEN_PEN = 0.48


def _hidden_lines(page, clip):
    H, V = defaultdict(list), defaultdict(list)
    for d in _drawings(page):
        if round(d.get("width") or 0, 2) != HIDDEN_PEN or not _solid(d):
            continue
        for it in d["items"]:
            if it[0] != "l":
                continue
            a, b = it[1], it[2]
            if not (clip[0] - 1 <= min(a.x, b.x) and max(a.x, b.x) <= clip[2] + 1
                    and clip[1] - 1 <= min(a.y, b.y) and max(a.y, b.y) <= clip[3] + 1):
                continue
            if abs(a.y - b.y) < 0.05 and abs(a.x - b.x) > 0.3:
                H[round(a.y, 1)].append(tuple(sorted((a.x, b.x))))
            elif abs(a.x - b.x) < 0.05 and abs(a.y - b.y) > 0.3:
                V[round(a.x, 1)].append(tuple(sorted((a.y, b.y))))
    return _merge(H, 4.0), _merge(V, 4.0)


def _ringed(page, bbox) -> bool:
    """Is this figure drawn inside a balloon's ring?"""
    c = ((bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2)
    n = 0
    for d in _drawings(page):
        r = d["rect"]
        if r.x1 < c[0] - 10 or r.x0 > c[0] + 10 or r.y1 < c[1] - 10 or r.y0 > c[1] + 10:
            continue
        for it in d["items"]:
            pts = [it[1], it[2]] if it[0] == "l" else ([it[1], it[4]] if it[0] == "c" else [])
            if pts and all(4.5 < math.dist((q.x, q.y), c) < 9.5 for q in pts):
                n += 1
    return n >= 4


def _diagonal_share(page, pen, box) -> float:
    tot = diag = 0.0
    for d in _drawings(page):
        if round(d.get("width") or 0, 2) != pen or not _solid(d):
            continue
        for it in d["items"]:
            if it[0] != "l":
                continue
            a, b = it[1], it[2]
            if not (box[0] - 1 <= a.x <= box[2] + 1 and box[1] - 1 <= a.y <= box[3] + 1):
                continue
            L = math.dist((a.x, a.y), (b.x, b.y))
            tot += L
            if abs(a.x - b.x) > 0.1 and abs(a.y - b.y) > 0.1:
                diag += L
    return diag / tot if tot else 1.0


def find_views(page, pen, bill_box):
    comps = [c for c in components(page, pen)
             if (c[2] - c[0]) < 0.8 * page.rect.width and not (c[0] > bill_box[0] and c[1] > bill_box[1])
             and max(c[2] - c[0], c[3] - c[1]) > 30]
    comps = [c for c in comps if not any(o != c and o[0] <= c[0] + 0.5 and o[1] <= c[1] + 0.5
                                         and c[2] <= o[2] + 0.5 and c[3] <= o[3] + 0.5 for o in comps)]
    comps = [c for c in comps if _diagonal_share(page, pen, c) < 0.4]
    best = None
    for f in comps:
        fw = f[2] - f[0]
        plan = [c for c in comps if c != f and c[3] < f[1] and
                min(c[2], f[2]) - max(c[0], f[0]) > 0.9 * max(fw, c[2] - c[0])]
        side = [c for c in comps if c != f and (c[0] > f[2] or c[2] < f[0]) and
                min(c[3], f[3]) - max(c[1], f[1]) > 0.9 * max(f[3] - f[1], c[3] - c[1])]
        under = [c for c in comps if c != f and c[1] > f[1] + 0.5 * (f[3] - f[1]) and c[3] > f[3] and
                 min(c[2], f[2]) - max(c[0], f[0]) > 0.9 * max(fw, c[2] - c[0])]
        v = {"front": f}
        if under:
            v["under"] = min(under, key=lambda c: c[1] - f[3])
        if plan:
            v["plan"] = min(plan, key=lambda c: f[1] - c[3])
        if side:
            v["side"] = min(side, key=lambda c: min(abs(c[0] - f[2]), abs(f[0] - c[2])))
        if "under" in v and "plan" not in v:
            pass
        if len(v) >= 2 and (best is None or len(v) > len(best)
                            or (len(v) == len(best) and fw > best["front"][2] - best["front"][0])):
            best = v
    return best


SCALE_FACTORS = (1.0, 0.5, 2.0, 0.25, 4.0, 0.4, 2.5, 0.2, 5.0)


def solve(sheet: dict, pen: float) -> dict | None:
    """Try the title block's scale first, then the scales views are commonly
    drawn at instead (6873's title block says 2:1, its views are 1:2): the
    scale is the one at which the front view is a bill part's own size."""
    title = sheet.get("scale")
    if not title:
        return None
    from .voortman_sheet import outline_segments
    first = None
    for k in SCALE_FACTORS:
        s = title * k
        heavy, _ = outline_segments(sheet["page"], sheet["box"], sheet["parts"], s)
        pen_k = heavy[0][0] if heavy else pen
        views = find_views(sheet["page"], pen_k, sheet["box"])
        if not views:
            continue
        f = views["front"]
        # the front view spans the longest part in the bill, at the right scale
        longest = max(x for p in sheet["parts"] for x in (p.get("dims") or [p.get("L") or 0]))
        if not (abs((f[2] - f[0]) / s - longest) < 1.5 or abs((f[3] - f[1]) / s - longest) < 1.5):
            continue
        r = _solve(sheet, pen_k, s, views)
        if r is not None and not r["placed"]:
            # a frame of profiled plates: read by its edge-on plates instead
            from . import voortman_frames
            fr = voortman_frames.solve(sheet, pen_k, s, dict(views))
            if fr and fr["placed"]:
                fr["scale"] = dict(r["scale"])
                fr["layout"] = "frame of profiled plates"
                r = fr
        if r is None:
            continue
        if k != 1.0:
            r["scale"]["ratio"] = f"1:{round(1 / (s / 72 * 25.4)):g}" if s / 72 * 25.4 < 1 else f"{s / 72 * 25.4:g}:1"
            r["scale"]["from"] = "the views' drawn sizes (the title block's differs)"
            r["notes"].insert(0, f"views drawn at {r['scale']['ratio']}, not the title block's "
                                 f"{sheet['title']['fields'].get('scale')}")
        if r["placed"]:
            return r
        score = len(r.get("partial") or [])
        if first is None or score > first[0]:
            first = (score, r)
    return first[1] if first else None


def _solve(sheet: dict, pen: float, s: float, views: dict) -> dict | None:
    page, parts = sheet["page"], sheet["parts"]
    report = {"notes": [], "refused": [], "placed": [], "unplaced": [], "checks": [],
              "scale": {"pt_per_mm": s, "ratio": sheet["title"]["fields"].get("scale"),
                        "from": "the title block"}}
    nuts = [p for p in parts if p["kind"] == "NUT"]
    parts = [p for p in parts if p["kind"] != "NUT"]
    f = views["front"]
    X0 = f[0]

    def to3(view, x, y):
        """Page point in a view -> the two coordinates that view shows."""
        if view == "front":
            return {"X": (x - X0) / s, "Z": (f[3] - y) / s}
        if view == "plan":
            p = views["plan"]
            return {"X": (x - X0) / s, "Y": (p[3] - y) / s}
        if view == "under":                 # seen from below: the near side at its top
            u = views["under"]
            return {"X": (x - X0) / s, "Y": (y - u[1]) / s}
        sd = views["side"]
        right = sd[0] > f[2]
        return {"Y": ((x - sd[0]) if right else (sd[2] - x)) / s, "Z": (sd[3] - y) / s}

    if "plan" in views and "side" in views:
        depth_plan = (views["plan"][3] - views["plan"][1]) / s
        depth_side = (views["side"][2] - views["side"][0]) / s
        if abs(depth_plan - depth_side) > 2.0:
            report["notes"].append(f"the end view is {depth_side:.1f} deep against the plan's {depth_plan:.1f}; "
                                   "it is not used")
            del views["side"]
    if "under" in views:
        ref = views.get("plan")
        du = (views["under"][3] - views["under"][1]) / s
        if ref and abs(du - (ref[3] - ref[1]) / s) > 2.0:
            del views["under"]
    report["notes"].append("views: " + ", ".join(sorted(views)))

    lines = {}
    for name, b in views.items():
        clip = (b[0] - 2, b[1] - 2, b[2] + 2, b[3] + 2)
        lines[name] = (axis_lines(page, pen, clip), _hidden_lines(page, clip))

    def ranges(view, r):
        a, b = to3(view, r[0], r[3]), to3(view, r[2], r[1])
        return {k: tuple(sorted((a[k], b[k]))) for k in a}

    # ---- faces: every bill size pair drawn as a rectangle in every view
    faces = []
    for p in parts:
        if p["kind"] == "L":
            continue
        dims = sorted(p.get("dims") or [])
        if len(dims) != 3:
            continue
        for name, b in views.items():
            (H, V), (Hh, Vh) = lines[name]
            shapes = [c for c in components(page, pen) if b[0] - 1 <= c[0] and c[2] <= b[2] + 1
                      and b[1] - 1 <= c[1] and c[3] <= b[3] + 1 and c != b]
            for a, c in {tuple(sorted(q)) for q in itertools.combinations(dims, 2)}:
                found = [(r, False) for r in rectangles(H, V, s, a, c)]
                found += [(r, True) for r in rectangles(Hh, Vh, s, a, c)]
                found += [(q, False) for q in shapes if all(
                    abs(x - y) < 1.2 for x, y in zip(sorted(((q[2] - q[0]) / s, (q[3] - q[1]) / s)), (a, c)))]
                for r, hidden in found:
                    faces.append({"p": p, "view": name, "r": ranges(name, r), "hidden": hidden})

    def fits(box, dims):
        sizes = sorted(box[k][1] - box[k][0] for k in "XYZ")
        return all(abs(x - y) <= 1.2 for x, y in zip(sizes, dims))

    # ---- boxes: two faces that agree on their shared axis
    boxes = []
    for p in parts:
        dims = sorted(p.get("dims") or [])
        if len(dims) != 3:
            continue
        mine = [fc for fc in faces if fc["p"] is p]
        for f1, f2 in itertools.combinations(mine, 2):
            if f1["view"] == f2["view"]:
                continue
            shared = set(f1["r"]) & set(f2["r"])
            if len(shared) != 1:
                continue
            k = shared.pop()
            if any(abs(f1["r"][k][i] - f2["r"][k][i]) > 1.0 for i in (0, 1)):
                continue
            box = {**f1["r"], **f2["r"]}
            if fits(box, dims):
                boxes.append({"p": p, "box": box, "views": {f1["view"], f2["view"]},
                              "hidden": f1["hidden"] or f2["hidden"]})
        # one face, completed by a drawn edge of the missing size in another view
        for fc in mine:
            have = fc["r"]
            miss = ({"X", "Y", "Z"} - set(have)).pop()
            sizes = [have[k][1] - have[k][0] for k in have]
            rest = list(dims)
            for sz in sizes:
                j = min(range(len(rest)), key=lambda i: abs(rest[i] - sz))
                if abs(rest[j] - sz) > 1.2:
                    rest = None
                    break
                rest.pop(j)
            if not rest:
                continue
            need = rest[0]
            for name in views:
                if name == fc["view"]:
                    continue
                shows = set(to3(name, 0, 0))
                if miss not in shows:
                    continue
                other = (shows - {miss}).pop()
                if other not in have:
                    continue
                (H, V), (Hh, Vh) = lines[name]
                for hidden, (HH, VV) in ((False, (H, V)), (True, (Hh, Vh))):
                    # lines that run along the missing axis in this view
                    along_x = to3(name, 1, 0)[miss] != to3(name, 0, 0)[miss]
                    pool = HH if along_x else VV
                    for key, ivs in pool.items():
                        for a_, b_ in ivs:
                            if abs((b_ - a_) / s - need) > 1.0:
                                continue
                            p0 = to3(name, a_, key) if along_x else to3(name, key, a_)
                            p1 = to3(name, b_, key) if along_x else to3(name, key, b_)
                            at = p0[other]
                            if min(abs(at - have[other][0]), abs(at - have[other][1])) > 0.6:
                                continue
                            box = dict(have)
                            box[miss] = tuple(sorted((p0[miss], p1[miss])))
                            if fits(box, dims):
                                boxes.append({"p": p, "box": box, "views": {fc["view"], name},
                                              "hidden": hidden or fc["hidden"], "edge": True})
                    # or its two long edges, along the known axis and the missing size apart
                    pool2 = VV if along_x else HH
                    rows = []
                    for key, ivs in pool2.items():
                        ivs2 = [(min(to3(name, *((key, a_) if along_x else (a_, key)))[other]
                                     for a_ in (a_,)), 0) for a_, _ in ivs]
                        span = []
                        for a_, b_ in ivs:
                            q0 = to3(name, *((key, a_) if along_x else (a_, key)))[other]
                            q1 = to3(name, *((key, b_) if along_x else (b_, key)))[other]
                            span.append(tuple(sorted((q0, q1))))
                        lo, hi = have[other]
                        cov = sum(max(0.0, min(hi, b2) - max(lo, a2)) for a2, b2 in span) / max(hi - lo, 1e-6)
                        if cov >= (0.5 if hidden else 0.9) and all(a2 >= lo - 1.0 and b2 <= hi + 1.0
                                                                   for a2, b2 in span if min(hi, b2) > max(lo, a2)):
                            rows.append(to3(name, *((key, 0) if along_x else (0, key)))[miss])
                    for r0, r1 in itertools.combinations(sorted(rows), 2):
                        if abs(r1 - r0 - need) <= 1.0:
                            box = dict(have)
                            box[miss] = (r0, r1)
                            if fits(box, dims):
                                boxes.append({"p": p, "box": box, "views": {fc["view"], name},
                                              "hidden": hidden or fc["hidden"], "edge": True})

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

    # ---- angles from the plan's long edges and the front's upright leg
    placed_boxes = []
    angles = [p for p in parts if p["kind"] == "L"]
    if angles:
        if "plan" not in views:
            return None
        (H, V), _ = lines["plan"]
        L, legs, t = angles[0]["L"], sorted((angles[0]["h"], angles[0]["b"])), angles[0]["t"]
        if any(sorted((p["h"], p["b"])) != legs or p["L"] != L or p["t"] != t for p in angles):
            return None
        longs = []
        for y, ivs in H.items():
            for a_, b_ in ivs:
                if (b_ - a_) / s > 0.6 * L:
                    longs.append((to3("plan", 0, y)["Y"], to3("plan", a_, y)["X"], to3("plan", b_, y)["X"]))
        longs.sort()
        ys = sorted({round(y, 1) for y, _, _ in longs})
        bands = []
        for lie in legs[::-1] if legs[0] != legs[1] else legs:
            for y0 in ys:
                y1 = next((y for y in ys if abs(y - y0 - lie) < 1.0), None)
                if y1 is None:
                    continue
                inner = [y for y in ys if y0 - 0.5 <= y <= y1 + 0.5]
                up = None
                if any(abs(y - (y1 - t)) < 0.6 for y in inner):
                    up = "max"
                elif any(abs(y - (y0 + t)) < 0.6 for y in inner):
                    up = "min"
                if up and not any(abs(b_[0] - y0) < 1 for b_ in bands):
                    bands.append((y0, y1, up, lie))
            if len(bands) >= len(angles):
                break
        (Hf, Vf), _ = lines["front"]
        stand = [lg for lg in legs if lg != bands[0][3]][0] if bands and legs[0] != legs[1] else legs[0]
        fr = rectangles(Hf, Vf, s, stand, L)
        if len(bands) != len(angles) or not fr:
            report["notes"].append(f"angles: {len(bands)} of {len(angles)} found in the plan")
        else:
            zr = ranges("front", fr[0])
            xr = zr["X"]
            # the lying leg: a long line a thickness in from the top or bottom
            zs = [to3("front", 0, y)["Z"] for y, ivs in Hf.items() if any((b_ - a_) / s > 0.6 * L for a_, b_ in ivs)]
            low = any(abs(z - (zr["Z"][0] + t)) < 0.6 for z in zs)
            high = any(abs(z - (zr["Z"][1] - t)) < 0.6 for z in zs)
            if low == high:
                report["notes"].append("angles: which way up the lying leg is could not be told")
            else:
                for p, (y0, y1, up, lie) in zip(sorted(angles, key=lambda q: q["no"]), sorted(bands)):
                    hy = y1 if up == "max" else y0
                    hz = zr["Z"][0] if low else zr["Z"][1]
                    dH = (0.0, -1.0 if up == "max" else 1.0, 0.0)
                    dV = (0.0, 0.0, 1.0 if low else -1.0)
                    # The profile's x leg is the angle's width, its y leg the
                    # depth, always; a mirrored angle is the same section swept
                    # the other way along the member.
                    width_leg = p["b"]
                    px, py = (dH, dV) if abs(lie - width_leg) < 0.5 else (dV, dH)
                    W, D = (lie, stand) if px is dH else (stand, lie)
                    ax_ = px[1] * py[2] - px[2] * py[1]
                    loc = (round(xr[0] if ax_ > 0 else xr[1], 2), round(hy + W / 2 * px[1] + D / 2 * py[1], 2),
                           round(hz + W / 2 * px[2] + D / 2 * py[2], 2))
                    # what the angle occupies is its two legs, not its bounding box
                    yv = (y1 - t, y1) if up == "max" else (y0, y0 + t)
                    zh = (zr["Z"][0], zr["Z"][0] + t) if low else (zr["Z"][1] - t, zr["Z"][1])
                    placed_boxes.append({"X": xr, "Y": yv, "Z": zr["Z"]})
                    placed_boxes.append({"X": xr, "Y": (y0, y1), "Z": zh})
                    report["placed"].append({"no": p["no"], "role": "member", "x": xr, "y": (round(y0, 1), round(y1, 1)),
                                             "z": zr["Z"], "loc": loc, "axis": (1.0 if ax_ > 0 else -1.0, 0.0, 0.0), "ref": px,
                                             "match": "plan and front", "proved_by": []})

    # ---- choose each plate's instances: best supported, then not overlapping
    chosen = defaultdict(list)
    order = sorted({id(b["p"]): b["p"] for b in boxes}.values(),
                   key=lambda p: len([b for b in boxes if b["p"] is p]))
    for p in order:
        cands = [b for b in boxes if b["p"] is p]
        uniq = []
        for b in cands:
            hit = next((u for u in uniq if all(abs(u["box"][k][i] - b["box"][k][i]) < 1.0
                                               for k in "XYZ" for i in (0, 1))), None)
            if hit:
                hit["views"] |= b["views"]
                hit["hidden"] = hit["hidden"] and b["hidden"]
                hit["edge"] = hit.get("edge", False) and b.get("edge", False)
            else:
                uniq.append(dict(b))
        uniq.sort(key=lambda b: (-len(b["views"]), b.get("edge", False), b["hidden"]))
        for b in uniq:
            if len(chosen[p["no"]]) >= p["qty"]:
                break
            if any(overlap(b["box"], o) > 0.2 * min(vol(b["box"]), vol(o)) for o in placed_boxes):
                continue
            chosen[p["no"]].append(b)
            placed_boxes.append(b["box"])

    missing = [p for p in parts if p["kind"] != "L" and len(chosen.get(p["no"], [])) != p["qty"]]
    if angles and not any(pl["role"] == "member" for pl in report["placed"]):
        missing = angles + missing
    if missing:
        report["notes"].append("not accounted for: " + ", ".join(
            f"item {p['no']} {len(chosen.get(p['no'], []))} of {p['qty']}" for p in missing))
        report["refused"].append("ASSEMBLY_GEOMETRY_NOT_READ: the three views account for "
                                 f"{len(parts) - len(missing)} of {len(parts)} bill items; parts are listed, not placed")
        report["partial"] = report["placed"]
        report["placed"] = []
        report["unplaced"] = [p["no"] for p in parts]
        return report

    for no, picks in chosen.items():
        p = next(q for q in parts if q["no"] == no)
        t, w, L = sorted(p["dims"])
        for b in picks:
            box = b["box"]
            size = {k: box[k][1] - box[k][0] for k in "XYZ"}
            unit = {"X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}
            left = dict(size)
            kt = min(left, key=lambda k: abs(left[k] - t))
            left.pop(kt)
            kw = min(left, key=lambda k: abs(left[k] - w))
            Tv, Wv = unit[kt], unit[kw]
            centre = tuple((box[k][0] + box[k][1]) / 2 for k in "XYZ")
            loc = tuple(round(centre[i] - Tv[i] * t / 2, 2) for i in range(3))
            report["placed"].append({"no": no, "role": "plate", "x": tuple(round(v, 1) for v in box["X"]),
                                     "y": tuple(round(v, 1) for v in box["Y"]), "z": tuple(round(v, 1) for v in box["Z"]),
                                     "loc": loc, "axis": Tv, "ref": Wv,
                                     "match": " and ".join(sorted(b["views"])) + (" (hidden)" if b["hidden"] else ""),
                                     "proved_by": []})

    # ---- printed dimensions against the placed edges, view by view
    from .voortman_sheet import figures
    item_nos = {p["no"] for p in parts}
    edges = {"X": set(), "Y": set(), "Z": set()}
    for pl in report["placed"]:
        for k, key in (("X", "x"), ("Y", "y"), ("Z", "z")):
            for v_ in pl.get(key) or ():
                edges[k].add(round(v_, 1))
    for name, b in views.items():
        for fg in figures(page, sheet["box"]):
            x0, y0, x1, y1 = fg.bbox
            if not (b[0] - 60 < x0 < b[2] + 60 and b[1] - 60 < y0 < b[3] + 60) or fg.value <= 0:
                continue
            if fg.count or fg.value < 3:
                continue
            if fg.value == int(fg.value) and int(fg.value) in item_nos and _ringed(page, fg.bbox):
                continue                                   # a balloon's item number
            ax = [k for k in to3(name, 0, 0)]
            along = ax[0] if not fg.vertical else ax[1]      # text along the line it labels
            if name == "side":
                along = "Y" if not fg.vertical else "Z"
            pts = sorted(edges[along])
            ok = any(abs((q - pp) - fg.value) <= 0.8 for pp in pts for q in pts if q > pp)
            report["checks"].append({"what": f"{name} view {fg.text}", "printed": fg.value,
                                     "found": f"between placed {along} edges" if ok else
                                     "no two part edges this far apart: it measures something not placed "
                                     "(holes, slots)", "ok": True if ok else None})
    if nuts:
        report["notes"].append("not placed: " + ", ".join(p["description"] for p in nuts)
                               + " (a fastener spot-welded in place; listed with the parts)")
    good = sum(1 for c in report["checks"] if c["ok"])
    report["notes"].append(f"placed from the {', '.join(sorted(views))} views; {good} of "
                           f"{len(report['checks'])} printed dimensions land between placed edges; "
                           "positions measured off the drawing, nothing released")
    return report
