"""Holes stated by callout, placed by the dimensions that point at them.

Single-part workshop sheets of the Australian Tekla kind (the DRIOUN set) say
everything about a hole outright and draw nothing that needs measuring:

- a callout ``3 - 22ø`` states how many and what diameter, and its leader ends
  on the centre of one of them;
- each hole is a filled dot, and an extension line runs from it to a dimension
  dot on a running-ordinate row (``0 100 550 ... 7560``) or on a chain
  (``35 | 7490 | 35``) - so the station is *read*, from the dot under the hole;
- a chain down the side of the view (``62 | 90 | 90 | 62``) gives where across
  the face each row sits, and what it adds up to says which face it is: the
  section's depth is the web, its flange width a flange.

The elevation is usually broken, so nothing is measured along it. A hole whose
station or row no dimension gives is still counted - the callout states it - but
it is left unplaced with the reason, never put somewhere it might be.
"""

from __future__ import annotations

import math
import re

from .fabrication_schema import Hole, ReleaseState, SourceEvidence

CALLOUT_RE = re.compile(r"^\s*(\d+)\s*[-x×]\s*(\d+(?:[.,]\d+)?)\s*[øØ⌀]\s*$")
_NUM_RE = re.compile(r"^\d+(?:[.,]\d+)?$")

#: A dimension dot is a fraction of a point; a hole drawn solid is bigger.
DIM_DOT_MAX_R = 0.8
HOLE_DOT_MIN_R = 1.0
#: How far a hole may sit off the line through its dimension dot.
ALIGN_PT = 1.0
#: How near a leader must end to a hole's centre, and to its callout.
LEADER_HOLE_PT = 1.0
LEADER_BOX_PT = 14.0
#: How close a sum must come to the section's own depth or width.
SPAN_TOL_MM = 2.0


def _num(t) -> float | None:
    s = (t.text or "").strip().replace(",", ".")
    return float(s) if _NUM_RE.match(s) else None


def callouts(idx) -> list[dict]:
    out = []
    for t in idx.texts:
        m = CALLOUT_RE.match(t.text or "")
        if m:
            out.append({"count": int(m.group(1)), "dia": float(m.group(2).replace(",", ".")),
                        "text": t.text.strip(), "id": t.id,
                        "box": (t.x0, t.y0, t.x1, t.y1)})
    return out


def _near_box(x, y, box, pad):
    x0, y0, x1, y1 = box
    return x0 - pad <= x <= x1 + pad and y0 - pad <= y <= y1 + pad


def _holes_and_dims(idx):
    seen, holes, dims = set(), [], []
    for cx, cy, r in getattr(idx, "dots", []) or []:
        key = (round(cx, 1), round(cy, 1))
        if key in seen:
            continue
        seen.add(key)
        if r >= HOLE_DOT_MIN_R:
            holes.append({"x": cx, "y": cy, "r": r})
        elif r <= DIM_DOT_MAX_R:
            dims.append((cx, cy))
    return holes, dims


def _diameters(holes, calls, lines) -> dict[float, float]:
    """Drawn radius -> stated diameter, from the leaders that join them."""
    out: dict[float, float] = {}
    for c in calls:
        for ln in lines:
            for (ax, ay), (bx, by) in (((ln.x0, ln.y0), (ln.x1, ln.y1)),
                                       ((ln.x1, ln.y1), (ln.x0, ln.y0))):
                if not _near_box(bx, by, c["box"], LEADER_BOX_PT):
                    continue
                h = next((h for h in holes if abs(h["x"] - ax) <= LEADER_HOLE_PT
                          and abs(h["y"] - ay) <= LEADER_HOLE_PT), None)
                if h:
                    out[round(h["r"], 1)] = c["dia"]
    # Every callout one diameter: every hole drawn is that diameter.
    dias = {c["dia"] for c in calls}
    if len(dias) == 1:
        d = next(iter(dias))
        for h in holes:
            out.setdefault(round(h["r"], 1), d)
    # The holes are drawn to the view's scale, so one size tied to its callout
    # gives the rest: a drawn size is taken as a stated diameter only where the
    # scale puts it within 15% of one, and only one.
    if out:
        ratios = [d / (2 * r) for r, d in out.items()]
        mm_per_pt = sum(ratios) / len(ratios)
        for h in holes:
            key = round(h["r"], 1)
            if key in out:
                continue
            est = 2 * h["r"] * mm_per_pt
            near = [d for d in dias if abs(d - est) / d <= 0.15]
            if len(near) == 1:
                out[key] = near[0]
    return out


def _outer(gaps, spare, first, last, reach=18.0):
    """An end gap too small for its figures has them printed just beyond it:
    p03's flange chain puts both 50s outside its outer dots."""
    if gaps and gaps[0] is None:
        near = [v for c, v in spare if first - reach <= c < first]
        if len(near) == 1:
            gaps[0] = near[0]
    if gaps and gaps[-1] is None:
        near = [v for c, v in spare if last < c <= last + reach]
        if len(near) == 1:
            gaps[-1] = near[0]


# -- along the member ---------------------------------------------------------------

def _ordinates(idx, dims) -> dict[tuple, float]:
    """Dimension dots that carry a running ordinate: the value is printed
    upright beside its dot, just to the left of it."""
    out = {}
    for t in idx.texts:
        if not t.vertical:
            continue
        v = _num(t)
        if v is None:
            continue
        best = None
        for d in dims:
            dx = d[0] - t.x1
            if -1.5 <= dx <= 6.0 and t.y0 - 4.0 <= d[1] <= t.y1 + 8.0:
                score = abs(dx) + abs(d[1] - t.y1) * 0.2
                if best is None or score < best[0]:
                    best = (score, d)
        if best:
            out[best[1]] = v
    return out


def _chains(idx, dims, length_mm) -> tuple[dict[tuple, float], list[dict]]:
    """Dimension dots on a horizontal chain that closes on the member length.
    The station of each dot is the sum of the gaps to its left."""
    rows: dict[float, list] = {}
    for d in dims:
        key = next((k for k in rows if abs(k - d[1]) <= 0.6), d[1])
        rows.setdefault(key, []).append(d)
    texts = [(t, _num(t)) for t in idx.texts if not t.vertical]
    texts = [(t, v) for t, v in texts if v is not None]
    out, report = {}, []
    for y, ds in rows.items():
        ticks = sorted({round(d[0], 2): d for d in ds}.values())
        if len(ticks) < 2:
            continue
        gaps = [None] * (len(ticks) - 1)
        row = [(t, v) for t, v in texts if y - 14.0 <= t.cy <= y + 2.0]
        used = set()
        for t, v in row:
            for i in range(len(gaps)):
                if ticks[i][0] - 2.0 <= t.cx <= ticks[i + 1][0] + 2.0 and gaps[i] is None:
                    gaps[i] = v
                    used.add(t.id)
                    break
        _outer(gaps, [(t.cx, v) for t, v in row if t.id not in used],
               ticks[0][0], ticks[-1][0])
        if None in gaps:
            continue
        total = sum(gaps)
        closes = abs(total - length_mm) <= 1.0
        report.append({"y_pt": round(y, 1), "values": gaps, "closes_on_length": closes})
        if not closes:
            continue
        run = 0.0
        out[ticks[0]] = 0.0
        for i, g in enumerate(gaps):
            run += g
            out[ticks[i + 1]] = run
    return out, report


def joined(lines, h, d, along: bool) -> bool:
    """An extension line runs from the hole to the dimension dot. Lining up is
    not enough: on p41 a web hole sits exactly above an ordinate of the plan
    view below it, and took the member's full length as its station."""
    a, b = sorted((h["y"], d[1])) if along else sorted((h["x"], d[0]))
    at = h["x"] if along else h["y"]
    spans = []
    for ln in lines:
        if along and abs(ln.x0 - ln.x1) < 0.5 and abs(ln.x0 - at) <= ALIGN_PT:
            spans.append(sorted((ln.y0, ln.y1)))
        elif not along and abs(ln.y0 - ln.y1) < 0.5 and abs(ln.y0 - at) <= ALIGN_PT:
            spans.append(sorted((ln.x0, ln.x1)))
    slack = h["r"] + 3.0
    reach = None
    for lo, hi in sorted(spans):
        if hi < a - slack:
            continue                    # wholly before the hole: another hole's crosshair
        if reach is None:
            if lo > a + slack:
                return False
            reach = hi
        elif lo <= reach + 3.0:
            reach = max(reach, hi)
        else:
            break
        if reach >= b - 3.0:
            return True
    return False


def _station(h, ords, chain, lines) -> tuple[float | None, str]:
    for table, basis in ((ords, "RUNNING_ORDINATE"), (chain, "CHAIN_CLOSING_ON_THE_LENGTH")):
        hits = {v for d, v in table.items() if abs(d[0] - h["x"]) <= ALIGN_PT
                and joined(lines, h, d, along=True)}
        if len(hits) == 1:
            return hits.pop(), basis
    return None, "NO_DIMENSION_UNDER_THE_HOLE"


# -- across the face ------------------------------------------------------------------

def _side_chains(idx, dims) -> list[dict]:
    """Columns of dimension dots with upright values between them: the
    rows of a view, top to bottom, and what they add up to."""
    cols: dict[float, list] = {}
    for d in dims:
        key = next((k for k in cols if abs(k - d[0]) <= 0.6), d[0])
        cols.setdefault(key, []).append(d)
    texts = [(t, _num(t)) for t in idx.texts if t.vertical]
    texts = [(t, v) for t, v in texts if v is not None]
    out = []
    for x, ds in cols.items():
        ticks = sorted({round(d[1], 2): d for d in ds}.values(), key=lambda d: d[1])
        if len(ticks) < 2:
            continue
        gaps = [None] * (len(ticks) - 1)
        # Beside the line, either side: where a gap is too tight for its
        # figures the detailer moves them across (p03 prints 33 on the right).
        col = [(t, v) for t, v in texts if x - 14.0 <= t.cx <= x + 16.0]
        used = set()
        for t, v in col:
            for i in range(len(gaps)):
                if ticks[i][1] - 1.0 <= t.cy <= ticks[i + 1][1] + 1.0 and gaps[i] is None:
                    gaps[i] = v
                    used.add(t.id)
                    break
        _outer(gaps, [(t.cy, v) for t, v in col if t.id not in used],
               ticks[0][1], ticks[-1][1])
        if None in gaps:
            continue
        cum, run = [0.0], 0.0
        for g in gaps:
            run += g
            cum.append(run)
        out.append({"x": x, "ticks": [t[1] for t in ticks], "values": gaps,
                    "from_top": cum, "total": run})
    return out


def _face_of(chain, profile) -> tuple[str | None, float | None]:
    depth, width = profile.depth_mm, profile.width_mm
    if depth and abs(chain["total"] - depth) <= SPAN_TOL_MM:
        return "WEB", depth
    if width and abs(chain["total"] - width) <= SPAN_TOL_MM:
        return "FLANGE", width
    # Two equal values either side of a centreline: a pair of rows gauged off
    # the middle of a flange, as RB18/7 prints 25 | 25.
    if width and len(chain["values"]) == 2 and chain["values"][0] == chain["values"][1] \
            and chain["total"] < width:
        return "FLANGE_CENTRED", width
    return None, None


def _between(w: dict, placed: list[dict]) -> float | None:
    """The station of hole ``w`` from two placed holes it lies between on one
    straight line in the drawing, or None. It must sit on the segment joining
    them (within ALIGN_PT of the line, strictly between its ends), and the two
    must be at different stations, or there is nothing to read a lean from."""
    h = w["h"]
    best = None
    for i, a in enumerate(placed):
        for b in placed[i + 1:]:
            if a["x"] == b["x"]:
                continue
            ax, ay, bx, by = a["h"]["x"], a["h"]["y"], b["h"]["x"], b["h"]["y"]
            dx, dy = bx - ax, by - ay
            seg = math.hypot(dx, dy)
            if seg < 1e-6:
                continue
            t = ((h["x"] - ax) * dx + (h["y"] - ay) * dy) / seg ** 2
            off = abs((h["x"] - ax) * dy - (h["y"] - ay) * dx) / seg
            if not (0.05 < t < 0.95) or off > ALIGN_PT:
                continue
            x = a["x"] + t * (b["x"] - a["x"])
            if best is None or seg < best[0]:
                best = (seg, x)
    return round(best[1], 1) if best else None


def holes_from_callouts(main, idx) -> tuple[list[Hole], dict]:
    profile = main.profile
    length = main.manufacturing_length_mm
    calls = callouts(idx)
    report: dict = {"route": "CALLOUTS_AND_PRINTED_DIMENSIONS", "callouts": [c["text"] for c in calls],
                    "stated": sum(c["count"] for c in calls), "drawn": 0, "placed": 0,
                    "unplaced": 0, "why": None}
    if not calls:
        report["why"] = "NO_HOLE_CALLOUT"
        return [], report
    if not (profile and profile.resolved and length):
        report["why"] = "PROFILE_OR_LENGTH_UNRESOLVED"

    holes, dims = _holes_and_dims(idx)
    report["drawn"] = len(holes)
    dia_of = _diameters(holes, calls, idx.lines)
    ords = _ordinates(idx, dims)
    chain, chain_report = _chains(idx, dims, length or 0.0)
    sides = _side_chains(idx, dims)
    report["chains"] = chain_report

    # Which side chain each hole's row is on, and which face that chain spans.
    views = []
    for sc in sides:
        face, span = _face_of(sc, profile) if profile and profile.resolved else (None, None)
        if face:
            views.append({**sc, "face": face, "span": span})
    web_y = [v["ticks"][0] for v in views if v["face"] == "WEB"]

    # Across first: a row joined to a side chain, then carried along that row
    # (views are stacked one above another, so a row is never two views).
    # The chain a row belongs to is the view the hole is in.
    work = []
    for h in sorted(holes, key=lambda h: (h["y"], h["x"])):
        dia = dia_of.get(round(h["r"], 1))
        if dia is None:
            continue
        w = {"h": h, "dia": dia, "view": None, "tick": None, "x": None,
             "along": "NO_DIMENSION_UNDER_THE_HOLE", "across": "NO_SIDE_DIMENSION_ON_THE_ROW"}
        for vi, v in enumerate(views):
            hit = next((i for i, ty in enumerate(v["ticks"]) if abs(ty - h["y"]) <= ALIGN_PT
                        and joined(idx.lines, h, (v["x"], ty), along=False)), None)
            if hit is not None:
                w["view"], w["tick"] = vi, hit
                break
        work.append(w)
    for w in work:
        if w["view"] is None:
            mate = next((m for m in work if m["view"] is not None
                         and abs(m["h"]["y"] - w["h"]["y"]) <= ALIGN_PT), None)
            if mate:
                w["view"], w["tick"] = mate["view"], mate["tick"]

    # Then along: a hole joined to its dimension dot, then carried up and down
    # its column - to holes of the same view only. On a raked member each hole
    # of a column sits at its own station, and the column is not straight, so
    # nothing carries.
    for w in work:
        w["x"], w["along"] = _station(w["h"], ords, chain, idx.lines)
    for w in work:
        if w["x"] is None and w["view"] is not None:
            mate = next((m for m in work if m["x"] is not None and m["view"] == w["view"]
                         and abs(m["h"]["x"] - w["h"]["x"]) <= ALIGN_PT), None)
            if mate:
                w["x"], w["along"] = mate["x"], mate["along"] + "_SAME_COLUMN"
    # A hole with no station of its own, drawn on the straight line between two
    # placed holes of its view, sits where that line puts it. Holes set out
    # along a raked end are drawn so, and only the end holes' stations printed:
    # M/179's middle hole, between 430 and 446, is at 438.
    for w in work:
        if w["x"] is not None or w["view"] is None:
            continue
        got = _between(w, [m for m in work if m["x"] is not None and m["view"] == w["view"]])
        if got is not None:
            w["x"], w["along"] = got, "BETWEEN_TWO_PRINTED_HOLES_ON_ONE_LINE"

    out: list[Hole] = []
    placed_by_dia: dict[float, int] = {}
    for w in work:
        dia, x, along = w["dia"], w["x"], w["along"]
        y = face = None
        across = w["across"]
        if w["view"] is not None:
            v, hit = views[w["view"]], w["tick"]
            if v["face"] == "WEB":
                face, y = "v", round(v["span"] - v["from_top"][hit], 3)
                across = "SIDE_CHAIN_CLOSING_ON_THE_DEPTH"
            else:
                # A flange view drawn below the web view is looked at from below.
                below = bool(web_y) and v["ticks"][0] > max(web_y)
                face = "u" if below or not web_y else "o"
                if v["face"] == "FLANGE":
                    y = round(v["span"] - v["from_top"][hit], 3)
                    across = "SIDE_CHAIN_CLOSING_ON_THE_FLANGE_WIDTH"
                else:
                    off = v["from_top"][hit] - v["values"][0]
                    y = round(v["span"] / 2.0 - off, 3)
                    across = "GAUGED_OFF_THE_FLANGE_CENTRELINE"
        ok = x is not None and y is not None
        between = along == "BETWEEN_TWO_PRINTED_HOLES_ON_ONE_LINE"
        whole = between and abs(x - round(x)) <= 0.25
        out.append(Hole(
            feature_id=f"H{len(out) + 1:03d}", kind="ROUND", diameter_mm=dia,
            x_mm=(round(x) if whole else x) if ok else None, y_mm=y if ok else None, face=face,
            coordinate_status=("BETWEEN_PRINTED_HOLES" if between else "PRINTED_DIMENSIONS") if ok
            else "UNPLACED",
            validation_status=ReleaseState.VALIDATED if ok and (whole or not between)
            else ReleaseState.REVIEW_REQUIRED,
            block_reason=None if ok else (along if x is None else across),
            evidence=SourceEvidence(
                page=1, extraction_method="NATIVE_TEXT", confidence=1.0 if ok else 0.5,
                raw_value=(f"D{dia:g} by callout; station {x if x is not None else '?'} "
                           f"({along}); {y if y is not None else '?'} across face "
                           f"{face or '?'} ({across})"))))
        placed_by_dia[dia] = placed_by_dia.get(dia, 0) + 1

    # The callouts are the count. Holes stated but not drawn as dots (seen edge
    # on through a flange, or hidden behind the near one) are added, unplaced.
    stated: dict[float, int] = {}
    for c in calls:
        stated[c["dia"]] = stated.get(c["dia"], 0) + c["count"]
    agree = {}
    for dia, n in stated.items():
        drawn = placed_by_dia.get(dia, 0)
        agree[f"{dia:g}"] = {"stated": n, "drawn": drawn}
        if drawn > n:
            # More dots than the callouts state: the reading is not to be trusted.
            report["why"] = f"MORE_HOLES_DRAWN_THAN_STATED_D{dia:g}"
            return [], {**report, "by_diameter": agree}
        for _ in range(n - drawn):
            out.append(Hole(
                feature_id=f"H{len(out) + 1:03d}", kind="ROUND", diameter_mm=dia,
                coordinate_status="UNPLACED", validation_status=ReleaseState.REVIEW_REQUIRED,
                block_reason="STATED_BY_CALLOUT_BUT_NOT_DRAWN_AS_A_HOLE",
                evidence=SourceEvidence(page=1, extraction_method="NATIVE_TEXT", confidence=0.5,
                                        raw_value=f"D{dia:g}: callouts state {n}, {drawn} drawn")))
    report["by_diameter"] = agree
    report["placed"] = sum(1 for h in out if h.x_mm is not None)
    report["unplaced"] = len(out) - report["placed"]
    return out, report


# -- skewed ends -----------------------------------------------------------------------

#: An end line this close to square is square.
SQUARE_DEG = 0.3


def skewed_ends(main, idx) -> tuple[list, dict]:
    """Ends cut at an angle in elevation, read off the web view's outline.

    The web view's side chain gives its two flange faces exactly (its first and
    last dots). An outline line running from one face to the other is an end;
    if it leans, the end is skewed. The angle is taken from the line itself -
    over the depth of the section the view is to scale both ways even where the
    length is broken - and checked against the offset the sheet prints where it
    prints one (p25: 14 over a 156 deep UB150 is 5.13 degrees)."""
    from .fabrication_schema import EndCut
    import math

    profile = main.profile
    report: dict = {"route": "WEB_VIEW_OUTLINE", "ends": []}
    if not (profile and profile.resolved and profile.depth_mm and main.manufacturing_length_mm):
        report["why"] = "PROFILE_OR_LENGTH_UNRESOLVED"
        return [], report
    _holes, dims = _holes_and_dims(idx)
    webs = [sc for sc in _side_chains(idx, dims) if _face_of(sc, profile)[0] == "WEB"]
    if not webs:
        report["why"] = "NO_WEB_VIEW_DIMENSIONED"
        return [], report
    top, bot = webs[0]["ticks"][0], webs[0]["ticks"][-1]
    depth_pt = bot - top
    found = []
    for ln in idx.lines:
        if not ln.is_contour or ln.hidden:
            continue
        (xa, ya), (xb, yb) = sorted(((ln.x0, ln.y0), (ln.x1, ln.y1)), key=lambda p: p[1])
        if abs(ya - top) > 3.0 or abs(yb - bot) > 3.0 or (yb - ya) < 0.9 * depth_pt:
            continue
        found.append((xa, ya, xb, yb))
    if not found:
        report["why"] = "NO_END_LINE_FROM_FLANGE_TO_FLANGE"
        return [], report
    # One end line each side, the outermost.
    found.sort(key=lambda f: (f[0] + f[2]) / 2)
    ends = {"START": found[0]}
    if len(found) > 1 and abs((found[-1][0] + found[-1][2]) / 2 - (found[0][0] + found[0][2]) / 2) > 20:
        ends["FINISH"] = found[-1]
    # What the sheet prints to check against: offsets are whole millimetres,
    # and a slope is a triangle of a value over 1000 (p06 prints 44 / 1000).
    nums = [(t, _num(t)) for t in idx.texts]
    printed = {v for _t, v in nums if v is not None and v == int(v) and 0 < v < 500}
    slopes = set()
    for t, v in nums:
        if v != 1000:
            continue
        for u, w in nums:
            if w and w < 1000 and u is not t and abs(u.cx - t.cx) < 25 and abs(u.cy - t.cy) < 25:
                slopes.add(math.degrees(math.atan(w / 1000.0)))
    cuts = []
    L, d = main.manufacturing_length_mm, profile.depth_mm
    for end, (xa, ya, xb, yb) in ends.items():
        dx, dy = xb - xa, yb - ya              # top to bottom, page axes
        ang = math.degrees(math.atan2(abs(dx), dy))
        if ang < SQUARE_DEG:
            report["ends"].append({"end": end, "square": True})
            continue
        slope = min(slopes, key=lambda a: abs(a - ang), default=None)
        if slope is not None and abs(slope - ang) <= 0.6:
            ang = slope                         # the printed slope is the dimension
        offset = d * math.tan(math.radians(ang))
        match = next((v for v in sorted(printed) if abs(v - offset) <= max(1.5, 0.06 * offset)), None)
        if match:                               # the printed offset is the dimension
            ang = math.degrees(math.atan(match / d))
            offset = match
        # Member axes: x along, y up the web. The cut runs (dx, -dy) in them.
        ux, uy = dx, -dy
        n = math.hypot(ux, uy)
        nx, ny = uy / n, -ux / n
        if (end == "START" and nx > 0) or (end == "FINISH" and nx < 0):
            nx, ny = -nx, -ny
        cuts.append(EndCut(
            end=end, normal=(round(nx, 6), round(ny, 6), 0.0),
            x_at_centre=round(offset / 2 if end == "START" else L - offset / 2, 3),
            angle_deg=round(ang, 2), source="DRAWING",
            evidence=SourceEvidence(
                page=1, extraction_method="NATIVE_VECTOR",
                confidence=1.0 if (match or slope is not None and ang == slope) else 0.8,
                raw_value=(f"{end} end leans {ang:.2f} deg over the {d:g} mm depth"
                           + (f"; offset {match:g} printed" if match else "; no offset printed")))))
        report["ends"].append({"end": end, "angle_deg": round(ang, 2),
                               "offset_mm": round(offset, 1), "printed_offset": match})
    return cuts, report
