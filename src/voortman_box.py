"""Voortman open boxes of folded walls (012-6566, the test weight).

A base plate on four angle feet, walled by two plates folded into a U (a long
side and two half ends each), with angle posts in the inside corners, plates
standing on edge across the base, and doublers on the outside of the walls at
the lifting points. Drawn in plan (looking in), front, and a view from below.

What each view gives:

* plan - the walls as bands of their thickness, the posts as L shapes, the
  base plate's outline, the cross plates as bands at an angle, the doublers as
  bands outside the walls;
* front - the walls' height, the feet's height, the doublers' height;
* below - the feet as L shapes (the posts' footprint, seen from underneath).

Heights nothing shows - the base plate, the posts and the cross plates inside
the walls - are inferred and said to be: the base plate lies on the feet, flush
with the walls' bottom; posts and cross plates stand on it; a second base-size
plate in the bill closes the top on the posts, as the filling sheet draws it.
Nothing here is released.
"""
from __future__ import annotations

import math
from collections import defaultdict

from .voortman_plates import segments
from .voortman_frames import bands
from .voortman_plates import axis_lines


#: How far the base plate sits up inside the walls from their bottom edge,
#: leaving the corner for the fillet weld that makes the bottom watertight.
BASE_SET_IN = 3.0


def _lines(page, pen, b, s, up_is_y=True):
    """Model-unit line segments of a view: (x0, y0, x1, y1), y up."""
    out = []
    for p in segments(page, pen, (b[0] - 1, b[1] - 1, b[2] + 1, b[3] + 1)):
        (x0, y0), (x1, y1) = p[0], p[-1]
        X0, X1 = (x0 - b[0]) / s, (x1 - b[0]) / s
        Y0 = ((b[3] - y0) if up_is_y else (y0 - b[1])) / s
        Y1 = ((b[3] - y1) if up_is_y else (y1 - b[1])) / s
        if math.hypot(X1 - X0, Y1 - Y0) > 5:
            out.append((X0, Y0, X1, Y1))
    return out


def _l_shapes(segs, leg, t, tol=1.5):
    """Angles seen end-on: two outer legs meeting at a heel, each `leg` long,
    with the inner faces a thickness in. -> [(hx, hy, dx, dy)]"""
    ax = [s_ for s_ in segs if (abs(s_[0] - s_[2]) < 0.2 or abs(s_[1] - s_[3]) < 0.2)
          and abs(math.hypot(s_[2] - s_[0], s_[3] - s_[1]) - leg) < tol]
    out = []
    for i, a in enumerate(ax):
        for c in ax[i + 1:]:
            for pa in ((a[0], a[1]), (a[2], a[3])):
                for pc in ((c[0], c[1]), (c[2], c[3])):
                    if math.dist(pa, pc) > 0.6:
                        continue
                    qa = (a[2], a[3]) if pa == (a[0], a[1]) else (a[0], a[1])
                    qc = (c[2], c[3]) if pc == (c[0], c[1]) else (c[0], c[1])
                    da = ((qa[0] - pa[0]) / leg, (qa[1] - pa[1]) / leg)
                    dc = ((qc[0] - pc[0]) / leg, (qc[1] - pc[1]) / leg)
                    if abs(da[0] * dc[0] + da[1] * dc[1]) > 0.05:
                        continue
                    dx = round(da[0] + dc[0])
                    dy = round(da[1] + dc[1])
                    # the inner faces: a line a thickness in from each leg
                    inner = any(abs(s_[0] - s_[2]) < 0.2 and abs(s_[0] - (pa[0] + dx * t)) < 0.8 for s_ in segs) and \
                        any(abs(s_[1] - s_[3]) < 0.2 and abs(s_[1] - (pa[1] + dy * t)) < 0.8 for s_ in segs)
                    if inner and not any(math.dist((o[0], o[1]), pa) < 1 for o in out):
                        out.append((pa[0], pa[1], dx, dy))
    return out


def solve(sheet: dict) -> dict | None:
    from .voortman_views import SCALE_FACTORS, find_views
    from .voortman_sheet import outline_segments
    parts = sheet["parts"]
    folded = [p for p in parts if p["kind"] == "FOLDED"]
    if len(folded) != 1 or folded[0]["qty"] != 2 or len(folded[0]["dims"]) != 4:
        return None
    fd = folded[0]
    A, B, Hh, T = fd["dims"]                    # base, flange, height, thickness
    page = sheet["page"]
    title = sheet["scale"]
    for k in SCALE_FACTORS:
        s = title * k
        heavy, _ = outline_segments(page, sheet["box"], parts, s)
        if not heavy:
            continue
        pen = heavy[0][0]
        views = find_views(page, pen, sheet["box"])
        if not views or "plan" not in views:
            continue
        f = views["front"]
        if abs((f[2] - f[0]) / s - A) < 2.0:
            break
    else:
        return None
    report = {"notes": [], "refused": [], "placed": [], "unplaced": [], "checks": [],
              "scale": {"pt_per_mm": s, "ratio": f"1:{round(1 / (s / 72 * 25.4)):g}",
                        "from": "the walls' drawn length (the title block's differs)" if k != 1.0
                        else "the title block"}}
    if k != 1.0:
        report["notes"].append(f"views drawn at {report['scale']['ratio']}, not the title block's "
                               f"{sheet['title']['fields'].get('scale')}")
    plan, front = views["plan"], views["front"]
    under = views.get("under")
    P = _lines(page, pen, plan, s)
    F = _lines(page, pen, front, s)
    U = _lines(page, pen, under, s, up_is_y=False) if under else []

    # ---- walls: the plan's outermost bands of the wall thickness
    H_, V_ = axis_lines(page, pen, (plan[0] - 1, plan[1] - 1, plan[2] + 1, plan[3] + 1))
    bd = bands(H_, V_, s, T)
    ys = sorted(((plan[3] - k1) / s, (plan[3] - k0) / s, (b - a) / s)
                for (o, k0, k1), pcs in bd.items() if o == "h" for a, b in pcs if (b - a) / s > 0.5 * A)
    xs = sorted(((k0 - plan[0]) / s, (k1 - plan[0]) / s) for (o, k0, k1), pcs in bd.items() if o == "v"
                for a, b in pcs if (b - a) / s > 0.2 * B)
    if len(ys) < 2 or len(xs) < 2:
        return None
    y_lo, y_hi = ys[0][0], ys[-1][1]
    x_lo, x_hi = xs[0][0], xs[-1][1]
    if abs((x_hi - x_lo) - A) > 2.0 or abs((y_hi - y_lo) - 2 * B) > 2.0:
        report["notes"].append(f"walls {x_hi - x_lo:.0f} x {y_hi - y_lo:.0f}, not two U's of "
                               f"{A:g} with {B:g} flanges")
        return None
    Y0 = y_lo                                    # model Y from the near wall's outer face
    zw = [((min(a[1], a[3])), max(a[1], a[3])) for a in F
          if abs(a[0] - a[2]) < 0.2 and abs(abs(a[3] - a[1]) - Hh) < 2.0]
    if not zw:
        return None
    wz0, wz1 = min(zw)
    report["notes"].append(f"walls: two folded U's, {A:g} long with {B:g} flanges, {wz1 - wz0:.0f} high "
                           f"from {wz0:.0f}")
    report["checks"].append({"what": "folded walls close the box", "printed": 2 * B,
                             "found": f"{y_hi - y_lo:.1f} deep in the plan", "ok": True})
    for i_, (ref, cy) in enumerate((((0.0, 1.0, 0.0), B / 2), ((0.0, -1.0, 0.0), 2 * B - B / 2))):
        report["placed"].append({"no": fd["no"], "role": "folded wall (U)", "x": (0.0, A),
                                 "y": (cy - B / 2, cy + B / 2), "z": (round(wz0, 1), round(wz1, 1)),
                                 "loc": (round((x_hi - x_lo) / 2, 2), round(cy, 2), round(wz0, 2)),
                                 "axis": (0.0, 0.0, 1.0), "ref": ref, "match": "plan and front",
                                 "proved_by": [], "shape": "U"})
    report["notes"].append("the walls' top edge, cut down between the lifting points, is drawn in the "
                           "front view but not modelled")

    # ---- angles: posts from the plan, feet from below, heights from the front
    angles = [p for p in parts if p["kind"] == "L"]
    feet_z = None
    for p in angles:
        leg = p["b"]
        tt = p["t"]
        seen_in = U if p["L"] < Hh / 2 and U else P
        shapes = _l_shapes(seen_in, leg, tt)
        if len(shapes) != p["qty"]:
            report["notes"].append(f"item {p['no']}: {len(shapes)} of {p['qty']} angles seen end-on")
            continue
        # height: a front-view leg face of this length under the walls, or standing on the base
        fz = [(min(a[1], a[3]), max(a[1], a[3])) for a in F
              if abs(a[0] - a[2]) < 0.2 and abs(abs(a[3] - a[1]) - p["L"]) < 2.0 and max(a[1], a[3]) <= wz0 + 1]
        if fz:
            z0, z1 = min(fz)
            feet_z = (z0, z1)
            how = "front view"
        else:
            z0, z1 = None, None
            how = None
        for hx, hy, dx, dy in shapes:
            hy_m = hy - Y0 if seen_in is P else (plan[3] - plan[1]) / s - hy - Y0
            if seen_in is U:
                hy_m = hy - (under[3] - under[1]) / s + (plan[3] - plan[1]) / s - Y0
                hy_m = ((plan[3] - plan[1]) / s - hy) - Y0
                dy = -dy
            report["placed"].append({"no": p["no"], "role": "angle", "heel": (hx, hy_m), "dirs": (dx, dy),
                                     "leg": leg, "t": tt, "L": p["L"], "z": (z0, z1), "how": how})
    # ---- the base plate: the plan's outline inside the walls, lying on the feet
    plates = [p for p in parts if p["kind"] == "PLATE"]
    base = next((p for p in plates if sorted(p["dims"])[1:] == sorted(p["dims"])[1:] and
                 abs(sorted(p["dims"])[2] - (A - 2 * T)) < 2 * T + 6), None)
    if base is None:
        return None
    bt, bw, bL = sorted(base["dims"])
    vx = sorted({round(min(a[0], a[2]), 1) for a in P if abs(a[0] - a[2]) < 0.2
                 and abs(a[3] - a[1]) > 0.8 * bw and x_lo + T - 1 < a[0] < x_hi - T + 1})
    hy_ = sorted({round(min(a[1], a[3]), 1) for a in P if abs(a[1] - a[3]) < 0.2
                  and abs(a[2] - a[0]) > 0.8 * bL and y_lo + T - 1 < a[1] < y_hi - T + 1})
    bx = next(((a, b) for a in vx for b in vx if abs(b - a - bL) < 1.5), None)
    by = next(((a, b) for a in hy_ for b in hy_ if abs(b - a - bw) < 1.5), None)
    if bx is None or by is None:
        report["notes"].append("the base plate's outline is not in the plan")
        return None
    # set into the walls, its underside a little above their bottom edge so the
    # fillet weld round it sits in the corner
    base_z = (wz0 + BASE_SET_IN, wz0 + BASE_SET_IN + bt)
    report["placed"].append({"no": base["no"], "role": "base plate", "x": bx, "y": (by[0] - Y0, by[1] - Y0),
                             "z": base_z, "inferred": f"set {BASE_SET_IN:g} mm into the walls from their bottom "
                                                      "edge, for the weld"})
    top = base_z[1]

    # ---- cross plates: bands at an angle in the plan, standing on the base
    diag = [a for a in P if abs(a[0] - a[2]) > 1 and abs(a[1] - a[3]) > 1]
    for p in plates:
        if p is base or p["qty"] < 1:
            continue
        pt, pw, pL = sorted(p["dims"])
        cands = [a for a in diag if abs(math.hypot(a[2] - a[0], a[3] - a[1]) - pL) < 2.0]
        pairs = []
        for i, a in enumerate(cands):
            for c in cands[i + 1:]:
                ux, uy = (a[2] - a[0]), (a[3] - a[1])
                L_ = math.hypot(ux, uy)
                ux, uy = ux / L_, uy / L_
                if abs(ux * (c[3] - c[1]) - uy * (c[2] - c[0])) > 0.02 * L_:
                    continue
                off = abs((c[0] - a[0]) * -uy + (c[1] - a[1]) * ux)
                if abs(off - pt) > 0.8:
                    continue
                # the two faces of one plate run side by side, not end to end
                pa0, pa1 = 0.0, L_
                pc = sorted(((c[0] - a[0]) * ux + (c[1] - a[1]) * uy, (c[2] - a[0]) * ux + (c[3] - a[1]) * uy))
                if min(pa1, pc[1]) - max(pa0, pc[0]) < 0.8 * L_:
                    continue
                if any(id(a) in used or id(c) in used for used in [set()]):
                    pass
                pairs.append((a, c))
        # each face belongs to one plate
        kept, used_ = [], set()
        for a, c in pairs:
            if id(a) in used_ or id(c) in used_:
                continue
            kept.append((a, c))
            used_ |= {id(a), id(c)}
        pairs = kept
        if len(pairs) < p["qty"]:
            continue
        for a, c in pairs[:p["qty"]]:
            mx = (a[0] + a[2] + c[0] + c[2]) / 4
            my = (a[1] + a[3] + c[1] + c[3]) / 4 - Y0
            ux, uy = (a[2] - a[0]), (a[3] - a[1])
            L_ = math.hypot(ux, uy)
            ux, uy = ux / L_, uy / L_
            report["placed"].append({"no": p["no"], "role": "cross plate", "centre": (mx, my), "dir": (ux, uy),
                                     "t": pt, "w": pw, "L": pL, "z": (top, top + pw),
                                     "inferred": "stands on the base plate"})
        p["qty_done"] = True

    # ---- doublers: the front's plates at the walls' top, thickness bands outside the walls
    Hf, Vf = axis_lines(page, pen, (front[0] - 1, front[1] - 1, front[2] + 1, front[3] + 1))
    for p in plates:
        if p is base or p.get("qty_done"):
            continue
        pt, pw, pL = sorted(p["dims"])
        verts = [a for a in F if abs(a[0] - a[2]) < 0.2 and wz0 < min(a[1], a[3]) and 0.8 * pw <= abs(a[3] - a[1]) <= pw + 1]
        xs_ = sorted({round(a[0], 1) for a in verts})
        boxes = [(x0, x1) for x0 in xs_ for x1 in xs_ if abs(x1 - x0 - pL) < 1.5]
        if not boxes:
            continue
        zs = [max(a[1], a[3]) for a in F if abs(a[1] - a[3]) < 0.2 and abs(max(a[1], a[3]) - wz1) < 1.0]
        z1 = wz1 if zs else None
        sides = [(y_lo - pt, y_lo), (y_hi, y_hi + pt)]
        bd2 = bands(H_, V_, s, pt)
        seen_sides = set()
        for (o, k0, k1), pcs in bd2.items():
            if o != "h":
                continue
            yb = ((plan[3] - k1) / s, (plan[3] - k0) / s)
            for sd in sides:
                if abs(yb[0] - sd[0]) < 1.0:
                    seen_sides.add(sd)
        n = 0
        for x0, x1 in boxes:
            for sd in sorted(seen_sides):
                n += 1
                report["placed"].append({"no": p["no"], "role": "doubler", "x": (x0, x1),
                                         "y": (sd[0] - Y0, sd[1] - Y0), "z": (wz1 - pw, wz1)})
        if n != p["qty"]:
            report["notes"].append(f"item {p['no']}: {n} of {p['qty']} doublers found")
        p["qty_done"] = True

    # ---- a second base-size plate has no position in the views: it is listed
    # and laid out beside the box, not put anywhere
    n_base = sum(1 for pl in report["placed"] if pl["no"] == base["no"])
    spare = base["qty"] - n_base
    posts = [pl for pl in report["placed"] if pl.get("role") == "angle" and pl["z"][0] is None]
    for pl in posts:
        pl["z"] = (top, top + pl["L"])
        pl["inferred"] = "stands on the base plate"

    # ---- every piece accounted for?
    counts = defaultdict(int)
    for pl in report["placed"]:
        counts[pl["no"]] += 1
    missing = [p for p in parts if counts[p["no"]] != p["qty"] and not (p is base and counts[p["no"]] >= 1)]
    for p in plates:
        p.pop("qty_done", None)
    if missing:
        report["notes"].append("not accounted for: " + ", ".join(
            f"item {p['no']} {counts[p['no']]} of {p['qty']}" for p in missing))
        report["refused"].append("ASSEMBLY_GEOMETRY_NOT_READ: the views account for "
                                 f"{len(parts) - len(missing)} of {len(parts)} bill items; parts are listed, not placed")
        report["partial"] = report["placed"]
        report["placed"] = []
        report["unplaced"] = [p["no"] for p in parts]
        return report

    # ---- to the common placement form
    out = []
    for pl in report["placed"]:
        if pl.get("shape") == "U":
            out.append(pl)
            continue
        if pl["role"] == "angle":
            hx, hy = pl["heel"]
            dx, dy = pl["dirs"]
            leg, z0, z1 = pl["leg"], pl["z"][0], pl["z"][1]
            px, py = (float(dx), 0.0, 0.0), (0.0, float(dy), 0.0)      # profile x, y legs
            up = px[0] * py[1] - px[1] * py[0]                          # x cross y along Z
            loc = (round(hx + leg / 2 * dx, 2), round(hy + leg / 2 * dy, 2), round(z0 if up > 0 else z1, 2))
            out.append({"no": pl["no"], "role": "angle " + ("foot" if pl.get("how") else "post"),
                        "x": tuple(sorted((hx, hx + dx * leg))), "y": tuple(sorted((hy, hy + dy * leg))),
                        "z": (round(z0, 1), round(z1, 1)), "loc": loc, "axis": (0.0, 0.0, 1.0 if up > 0 else -1.0),
                        "ref": px, "match": "plan" if not pl.get("how") else "below and front",
                        "proved_by": [], "inferred": pl.get("inferred")})
            continue
        if pl["role"] == "cross plate":
            mx, my = pl["centre"]
            ux, uy = pl["dir"]
            t_, w_, L_ = pl["t"], pl["w"], pl["L"]
            Tv = (-uy, ux, 0.0)
            z0, z1 = pl["z"]
            loc = (round(mx - Tv[0] * t_ / 2, 2), round(my - Tv[1] * t_ / 2, 2), round((z0 + z1) / 2, 2))
            ex, ey = abs(ux) * L_ / 2 + abs(uy) * t_ / 2, abs(uy) * L_ / 2 + abs(ux) * t_ / 2
            out.append({"no": pl["no"], "role": "cross plate", "x": (round(mx - ex, 1), round(mx + ex, 1)),
                        "y": (round(my - ey, 1), round(my + ey, 1)), "z": (round(z0, 1), round(z1, 1)),
                        "loc": loc, "axis": Tv, "ref": (0.0, 0.0, 1.0), "match": "plan",
                        "proved_by": [], "inferred": pl.get("inferred")})
            continue
        # plates lying flat (base, lid) or standing against a wall (doublers)
        x0, x1 = pl["x"]
        y0, y1 = pl["y"]
        z0, z1 = pl["z"]
        size = {"X": x1 - x0, "Y": y1 - y0, "Z": z1 - z0}
        kt = min(size, key=size.get)
        unit = {"X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}
        rest = {k: v for k, v in size.items() if k != kt}
        kw = min(rest, key=rest.get)
        Tv, Wv = unit[kt], unit[kw]
        c = ((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2)
        loc = tuple(round(c[i] - Tv[i] * size[kt] / 2, 2) for i in range(3))
        out.append({"no": pl["no"], "role": pl["role"], "x": (round(x0, 1), round(x1, 1)),
                    "y": (round(y0, 1), round(y1, 1)), "z": (round(z0, 1), round(z1, 1)),
                    "loc": loc, "axis": Tv, "ref": Wv, "match": "plan and front" if pl["role"] == "doubler" else "plan",
                    "proved_by": [], "inferred": pl.get("inferred")})
    report["placed"] = out
    for pl in out:
        if pl.get("inferred"):
            report["notes"].append(f"item {pl['no']} ({pl['role']}): height inferred - {pl['inferred']}")
    report["notes"] = list(dict.fromkeys(report["notes"]))
    report["folded"] = {fd["no"]: {"shape": "U", "base": A, "flange": B, "height": Hh, "t": T}}
    if spare > 0:
        report["notes"].append(f"item {base['no']}: {spare} of {base['qty']} has no position in the views - "
                               "laid out beside the box")
    return report
