"""Welds on a US column assembly: where steel meets steel, sized by its symbol.

Two questions, answered separately because they have different evidence:

**Where is there a weld?** Wherever two pieces of steel meet. The reader has
already proved every plate's box in the column's frame, so the joints are found
by contact between boxes - the column itself taken as three (two flanges and a
web), each plate as one:

* a plate **edge** on a surface (a shear tab on a flange, a stiffener on a
  doubler) is a pair of fillets, one down each face of the plate, along the
  line of contact;
* a plate **face** on a member's end (a base plate, a cap) is a fillet round
  the footprint of what stands on it - the column's I outline;
* a plate face lying on a surface (a doubler on the web) is a fillet round the
  plate's edges where they lie on it.

**How big?** What the weld symbol pointing at that joint says. A symbol is a
size on a reference line (above it for the other side, below for the arrow
side - two sizes stacked is both sides) with a leader to an arrow. The arrow's
tip is put into the column's frame through the view it is drawn in, and the
nearest joint takes the size - every instance of the same plate on the same
kind of surface with it, since a detailer calls a weld once and the rest are
typical. A joint no symbol reaches is still welded - two pieces of steel do not
hold together otherwise - but at the AWS D1.1 minimum for the parts it joins,
marked as such and held for review.

A field weld (the flag) is not shop work: recorded, not modelled.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from .fabrication_schema import ReleaseState, SourceEvidence, Weld
from .imperial import MM_PER_INCH, ImperialError, parse_inches

AXES = ("X", "Y", "Z")
IDX = {"X": 0, "Y": 1, "Z": 2}
GAP_IN = 0.08
MIN_RUN_IN = 0.25


def aws_minimum_in(thicker_in: float) -> float:
    """AWS D1.1 Table 5.7 (2020 Table 5.7): minimum fillet by the thicker part."""
    if thicker_in <= 0.25:
        return 1 / 8
    if thicker_in <= 0.5:
        return 3 / 16
    if thicker_in <= 0.75:
        return 1 / 4
    return 5 / 16


@dataclass
class WeldNote:
    """A general weld note: one size for every joint no symbol reaches."""
    text: str
    size_in: float
    scope: str                      # ALL | SHOP | FIELD
    minimum: bool                   # "MIN": the size is a floor, not the size


_NOTE_SIZE = re.compile(
    r'(?P<mm>\d+(?:\.\d+)?)\s*MM\b|(?P<imp>\d+/\d+|\d+\s+\d+/\d+)\s*(?:"|IN\b|INCH)?')


def general_weld_notes(page) -> list[WeldNote]:
    """Every note on the sheet that gives a weld size in words.

    ``ALL WELDS 6mm``, ``1/4" FILLET WELD (TYP)``, ``SHOP WELDS 5/16 U.N.O.``.
    A note on a line that names FIELD welds is about the erection welds and
    is kept apart: it says nothing about the welds that join this assembly.
    A note's line is read with the line after it, because a note box wraps
    ``... FILLET`` / ``WELDS TYP``.
    """
    lines = [l.strip() for l in page.get_text("text").splitlines() if l.strip()]
    out: list[WeldNote] = []
    for i, line in enumerate(lines):
        u = line.upper()
        if "WELD" not in u and "FILLET" not in u:
            continue
        m = _NOTE_SIZE.search(u)
        if not m:
            continue
        if m.group("mm"):
            size = float(m.group("mm")) / MM_PER_INCH
        else:
            try:
                size = parse_inches(m.group("imp"))
            except ImperialError:
                continue
        if not 0.06 <= size <= 1.0:
            continue
        nxt = lines[i + 1].upper() if i + 1 < len(lines) else ""
        both = u + " " + nxt
        if not re.search(r"\bTYP\b|\bALL\b|U\.?N\.?O|UNLESS|\bMIN\b", both):
            continue          # a size beside the word weld, but not a rule for the sheet
        scope = "FIELD" if "FIELD" in u else "SHOP" if "SHOP" in u else "ALL"
        out.append(WeldNote(line + (" / " + lines[i + 1] if "TYP" in nxt and "TYP" not in u else ""),
                            size, scope, bool(re.search(r"\bMIN", u))))
    return out


@dataclass
class Solid:
    name: str                       # "102C14:TF", "p9-1"
    mark: str                       # part mark the weld is reported against
    kind: str                       # FLANGE | WEB | PLATE
    box: dict
    thickness_axis: str | None = None
    thickness: float = 0.0


@dataclass
class Run:
    a: Solid                        # the piece being welded on (the plate)
    b: Solid                        # what it is welded to
    joint: str                      # EDGE | END_FACE | LAP
    axis: str                       # run direction
    lo: float
    hi: float
    at: dict                        # fixed coordinates of the run on the other two axes
    leg1: tuple                     # unit vector, first leg
    leg2: tuple
    group: str                      # joint type key, shared by typical instances
    size_in: float | None = None
    size_from: str | None = None
    sides: str | None = None

    @property
    def length(self) -> float:
        return self.hi - self.lo

    def point(self, t: float) -> dict:
        p = dict(self.at)
        p[self.axis] = t
        return p


def _unit(ax: str, sign: float) -> tuple:
    v = [0.0, 0.0, 0.0]
    v[IDX[ax]] = 1.0 if sign >= 0 else -1.0
    return tuple(v)


def _overlap(a, b):
    lo, hi = max(a[0], b[0]), min(a[1], b[1])
    return (lo, hi) if hi - lo > 0.05 else None


def solids(report: dict, cat: dict, length_in: float, mark: str) -> list[Solid]:
    imp = cat["imperial"]
    d, bf, tf, tw = imp["d_in"], imp["bf_in"], imp["tf_in"], imp["tw_in"]
    X = (0.0, length_in)
    out = [Solid(f"{mark}:TF", mark, "FLANGE", {"X": X, "Y": (-bf / 2, bf / 2), "Z": (d / 2 - tf, d / 2)}),
           Solid(f"{mark}:BF", mark, "FLANGE", {"X": X, "Y": (-bf / 2, bf / 2), "Z": (-d / 2, -d / 2 + tf)}),
           Solid(f"{mark}:W", mark, "WEB", {"X": X, "Y": (-tw / 2, tw / 2), "Z": (-d / 2 + tf, d / 2 - tf)})]
    for p in report["plates"]:
        for n, inst in enumerate(p["instances"]):
            box = inst["box"]
            t_ax = min(AXES, key=lambda a: box[a][1] - box[a][0])
            name = f"{p['mark']}-{n + 1}" if len(p["instances"]) > 1 else p["mark"]
            out.append(Solid(name, p["mark"], "PLATE", box, t_ax, box[t_ax][1] - box[t_ax][0]))
    return out


def _footprint_edges(rects: list[tuple[tuple, tuple]]):
    """Boundary of a union of axis-aligned rectangles: ((u0,v0),(u1,v1), outward)."""
    us = sorted({r[0][0] for r in rects} | {r[0][1] for r in rects})
    vs = sorted({r[1][0] for r in rects} | {r[1][1] for r in rects})

    def filled(i, j):
        if i < 0 or j < 0 or i >= len(us) - 1 or j >= len(vs) - 1:
            return False
        cu, cv = (us[i] + us[i + 1]) / 2, (vs[j] + vs[j + 1]) / 2
        return any(r[0][0] <= cu <= r[0][1] and r[1][0] <= cv <= r[1][1] for r in rects)

    edges = []
    for i in range(len(us) - 1):
        for j in range(len(vs) - 1):
            if not filled(i, j):
                continue
            if not filled(i - 1, j):
                edges.append(("v", us[i], vs[j], vs[j + 1], -1))
            if not filled(i + 1, j):
                edges.append(("v", us[i + 1], vs[j], vs[j + 1], +1))
            if not filled(i, j - 1):
                edges.append(("u", vs[j], us[i], us[i + 1], -1))
            if not filled(i, j + 1):
                edges.append(("u", vs[j + 1], us[i], us[i + 1], +1))
    # merge collinear neighbours
    merged = []
    for e in sorted(edges):
        if merged and merged[-1][0] == e[0] and abs(merged[-1][1] - e[1]) < 1e-6 \
                and merged[-1][4] == e[4] and abs(merged[-1][3] - e[2]) < 1e-6:
            merged[-1] = (e[0], e[1], merged[-1][2], e[3], e[4])
        else:
            merged.append(e)
    return merged


def joints(sol: list[Solid]) -> list[Run]:
    runs: list[Run] = []
    plates = [s for s in sol if s.kind == "PLATE"]
    member = [s for s in sol if s.kind != "PLATE"]
    for p in plates:
        t = p.thickness_axis
        end_face: dict[tuple, list] = {}
        for s in member + [q for q in plates if q is not p]:
            for n in AXES:
                for side, gap in ((+1, s.box[n][0] - p.box[n][1]), (-1, p.box[n][0] - s.box[n][1])):
                    if abs(gap) > GAP_IN:
                        continue
                    tang = [a for a in AXES if a != n]
                    ov = {a: _overlap(p.box[a], s.box[a]) for a in tang}
                    if any(v is None for v in ov.values()):
                        continue
                    plane = p.box[n][1] if side > 0 else p.box[n][0]
                    toward_p = _unit(n, -side)            # from the contact into p's side
                    if s.kind == "PLATE" and s.thickness_axis == n and t != n:
                        pass                               # p's edge on s's face: weld below
                    elif s.kind == "PLATE" and t == n and s.thickness_axis != n:
                        continue                           # s's edge on p's face: s welds it
                    if t != n:
                        # p's edge on s: a fillet down each face of p
                        r = next(a for a in tang if a != t)
                        lo, hi = ov[r]
                        if hi - lo < MIN_RUN_IN:
                            continue
                        for face_sign, face in ((-1, p.box[t][0]), (+1, p.box[t][1])):
                            # the corner must have s on the far side of p's face
                            if not (s.box[t][0] - 0.01 <= face <= s.box[t][1] + 0.01):
                                continue
                            at = {n: plane, t: face}
                            runs.append(Run(p, s, "EDGE", r, lo, hi, at, toward_p,
                                            _unit(t, face_sign),
                                            group=f"{p.mark}>{s.kind if s.kind != 'PLATE' else s.mark}:{n}"))
                    else:
                        # p's face on s
                        if s.kind == "PLATE" and s.thickness_axis == n:
                            continue                       # plate on plate face-to-face: none here
                        if s.kind != "PLATE" and n == "X" and (
                                p.box[n][1] <= GAP_IN or p.box[n][0] >= s.box["X"][1] - GAP_IN):
                            end_face.setdefault((n, side, plane), []).append((s, ov))
                        else:
                            # a lap: round the edges of p that lie on s
                            a1, a2 = tang
                            for ax, other in ((a1, a2), (a2, a1)):
                                for edge_sign, val in ((-1, p.box[ax][0]), (+1, p.box[ax][1])):
                                    if not (s.box[ax][0] + 0.01 < val < s.box[ax][1] - 0.01):
                                        continue
                                    lo, hi = ov[other]
                                    runs.append(Run(p, s, "LAP", other, lo, hi, {n: plane, ax: val},
                                                    toward_p, _unit(ax, edge_sign),
                                                    group=f"{p.mark}>{s.kind}:lap"))
        # end plates: round the column's footprint on the plate
        for (n, side, plane), parts in end_face.items():
            tang = [a for a in AXES if a != n]
            rects = [(ov[tang[0]], ov[tang[1]]) for s, ov in parts]
            for kind, fixed, a, b, out_sign in _footprint_edges(rects):
                ax_run = tang[1] if kind == "v" else tang[0]
                ax_fix = tang[0] if kind == "v" else tang[1]
                if b - a < 0.05:
                    continue
                # The fillet sits on the plate's face against the column: one
                # leg runs off the plate up (or down) the column, the other out
                # from the column's face.
                runs.append(Run(p, parts[0][0], "END_FACE", ax_run, a, b, {n: plane, ax_fix: fixed},
                                _unit(n, side), _unit(ax_fix, out_sign),
                                group=f"{p.mark}>MEMBER_END"))
    return runs


# --------------------------------------------------------------------------
# Weld symbols
# --------------------------------------------------------------------------

@dataclass
class Symbol:
    sizes: list[float]              # one per side called
    texts: list[str]
    tip: tuple[float, float]
    view: object = None
    all_around: bool = False
    field: bool = False
    label: str = ""


def read_symbols(page, figures, k, views, dims_used: set) -> list[Symbol]:
    """Weld sizes on reference lines, followed down their leaders to the arrow."""
    from .us_beam_sheet import Seg
    lines = [s for s in k.dim if s.horizontal and s.length > 6]
    others = [s for s in k.dim if not s.horizontal]
    sized = []
    for f in figures:
        if not re.fullmatch(r"\d+/\d+|\d+", f.text) or f.inches is None:
            continue
        if f.inches > 1.0 or not f.horizontal:
            continue
        ref = None
        for s in lines:
            lo, hi = sorted((s.x0, s.x1))
            if lo - 2 <= f.cx <= hi + 2 and (abs(s.y0 - f.bbox[3]) < 3.5 or abs(f.bbox[1] - s.y0) < 3.5):
                ref = s
                break
        if ref is None:
            continue
        sized.append((ref, f))
    by_ref: dict[int, list] = {}
    refs = {}
    for ref, f in sized:
        by_ref.setdefault(id(ref), []).append(f)
        refs[id(ref)] = ref
    out = []
    allsegs = k.dim
    for rid, figs in by_ref.items():
        ref = refs[rid]
        tips = []
        for ex, ey in ((ref.x0, ref.y0), (ref.x1, ref.y1)):
            # Every leader off this end of the reference line, followed through
            # its bends to where it stops. A symbol may send three arrows - to
            # the web and to each flange - from one line.
            def touching(pt, exclude):
                return [g for g in allsegs if g is not ref and g not in exclude and g.length > 1.0 and (
                    math.hypot(g.x0 - pt[0], g.y0 - pt[1]) < 0.4 or math.hypot(g.x1 - pt[0], g.y1 - pt[1]) < 0.4)]
            for first in touching((ex, ey), []):
                if first.horizontal or first.vertical or first.length < 6:
                    continue                    # a leader leaves the line at an angle
                path, cur = [first], (ex, ey)
                g = first
                while True:
                    cur = (g.x1, g.y1) if math.hypot(g.x0 - cur[0], g.y0 - cur[1]) < 0.4 else (g.x0, g.y0)
                    nxt = [h for h in touching(cur, path) if h.length > 3]
                    if not nxt or len(path) > 4:
                        break
                    g = nxt[0]
                    path.append(g)
                tips.append(cur)
        if not tips:
            continue
        for tip in tips:
            # A section's area is tight round its own geometry; an elevation's
            # is wide and can overlap it. A tip inside a section is that
            # section's.
            view = next((v for v in sorted(views, key=lambda v: v.kind != "SECTION")
                         if v.region[0] <= tip[0] <= v.region[2]
                         and v.region[1] <= tip[1] <= v.region[3]), None)
            out.append(Symbol(sizes=[f.inches for f in figs], texts=[f.text for f in figs],
                              tip=tip, view=view, label=str(rid)))
    return out


def size_runs(runs: list[Run], symbols: list[Symbol]) -> list[dict]:
    """Give each joint the size its symbol calls; typical instances follow.

    A joint no symbol reaches is kept, at the AWS minimum and held for review.
    Dropping it would be safer-looking and wrong: a symbol the reader missed
    would silently take a weld out of the model.
    """
    used = []
    group_size: dict[str, tuple[float, str, str]] = {}
    for sym in symbols:
        v = sym.view
        if v is None:
            continue
        mc = v.to_member(*sym.tip)
        if any(mc.get(a) is None for a in v.axes):
            continue
        a0, a1 = v.axes
        best = None
        cands = []
        station = getattr(v, "station_x_in", None)
        for r in runs:
            if v.kind == "SECTION" and station is not None:
                # A section sees only what lies on the side it looks toward.
                if v.right_is_plus_y and r.point(r.lo)["X"] > station + 0.05 and r.axis != "X":
                    continue
                if v.right_is_plus_y and r.axis == "X" and r.lo > station + 0.05:
                    continue
            # distance from the tip to the run, in the view's plane
            p0, p1 = r.point(r.lo), r.point(r.hi)
            def proj(p):
                return (p[a0], p[a1])
            q0, q1 = proj(p0), proj(p1)
            tx, ty = mc[a0], mc[a1]
            dx, dy = q1[0] - q0[0], q1[1] - q0[1]
            L2 = dx * dx + dy * dy
            u = 0.0 if L2 < 1e-9 else max(0.0, min(1.0, ((tx - q0[0]) * dx + (ty - q0[1]) * dy) / L2))
            dist = math.hypot(q0[0] + u * dx - tx, q0[1] + u * dy - ty)
            cands.append((dist, r))
            if best is None or dist < best[0]:
                best = (dist, r)
        if best is not None:
            # Of the joints the arrow could mean, the one nearest the viewer:
            # a section looking at the base sees the base plate's weld through
            # the section, behind the tab the arrow is drawn to.
            near = [c for c in cands if c[0] <= best[0] + 0.15]
            def toward_viewer(c):
                mid = c[1].point((c[1].lo + c[1].hi) / 2)
                if v.kind == "SECTION":
                    return mid["X"] if v.right_is_plus_y else -mid["X"]
                return mid["Z"] if v.kind == "PLAN" else -mid["Y"]
            # A weld to the column outranks a plate bearing on a plate where the
            # two coincide in the view - a doubler's end under the cap plate
            # draws exactly over the cap's own weld in the front elevation.
            best = max(near, key=lambda c: (c[1].b.kind != "PLATE" or c[1].joint == "END_FACE",
                                            toward_viewer(c)))
        if best is None or best[0] > 1.0:
            used.append({"symbol": sym.texts, "view": v.name, "joint": None,
                         "note": f"arrow lands {best[0]:.2f} in from the nearest joint" if best else "no joint"})
            continue
        r = best[1]
        size = max(sym.sizes)
        sides = "BOTH" if len(sym.sizes) >= 2 else "ARROW"
        if r.group not in group_size:
            group_size[r.group] = (size, f"symbol {'/'.join(sym.texts)} in {v.name}", sides)
        used.append({"symbol": sym.texts, "view": v.name, "joint": r.group, "sides": sides,
                     "distance_in": round(best[0], 3)})
    for r in runs:
        g = group_size.get(r.group)
        if g:
            r.size_in, r.size_from, r.sides = g
    return used


def clear_corners(runs: list[Run], sol: list[Solid], eps: float = 0.06) -> tuple[list[Run], int]:
    """Keep only the length of each run whose corner is open.

    A fillet needs the corner it sits in to be air. Where a third piece of
    steel fills that corner - the doubler lying on the web under the cap plate,
    or the web itself against a doubler's inner face - the run is trimmed to
    the stretches that are free, and a run with nothing free is not a weld.
    """
    out, trimmed = [], 0
    for r in runs:
        probe = dict(r.at)
        for ax in AXES:
            if ax == r.axis:
                continue
            probe[ax] = r.at[ax] + eps * (r.leg1[IDX[ax]] + r.leg2[IDX[ax]])
        blocked = []
        for s in sol:
            if s is r.a or s is r.b:
                continue
            if all(s.box[ax][0] + 1e-6 < probe[ax] < s.box[ax][1] - 1e-6 for ax in AXES if ax != r.axis):
                lo, hi = max(r.lo, s.box[r.axis][0]), min(r.hi, s.box[r.axis][1])
                if hi > lo:
                    blocked.append((lo, hi))
        if not blocked:
            out.append(r)
            continue
        trimmed += 1
        free, cur = [], r.lo
        for lo, hi in sorted(blocked):
            if lo > cur:
                free.append((cur, lo))
            cur = max(cur, hi)
        if cur < r.hi:
            free.append((cur, r.hi))
        for lo, hi in free:
            if hi - lo >= MIN_RUN_IN:
                out.append(Run(r.a, r.b, r.joint, r.axis, lo, hi, dict(r.at), r.leg1, r.leg2,
                               r.group, r.size_in, r.size_from, r.sides))
    return out, trimmed


def inherit_end_plate_size(runs: list[Run]) -> None:
    """A plate whose edge bears on a cap or base plate continues that plate's
    all-round weld: the doubler under the cap is welded to it at the cap's size."""
    end_sizes = {r.a.name: r for r in runs if r.joint == "END_FACE" and r.size_in is not None}
    for r in runs:
        if r.size_in is None and r.b.name in end_sizes:
            src = end_sizes[r.b.name]
            r.size_in, r.sides = src.size_in, src.sides
            r.size_from = f"{src.size_from}, carried on round {r.a.name} where it fills the corner"


def to_welds(runs: list[Run], mark: str, notes: list[WeldNote] | None = None) -> list[Weld]:
    """``notes``: the sheet's general weld notes. Where no symbol reaches a
    contact face, a note that covers the shop welds sizes it; only where the
    sheet says nothing at all is the AWS minimum laid, for review."""
    rule = next((n for n in notes or [] if n.scope in ("SHOP", "ALL")), None)
    out = []
    for i, r in enumerate(runs, 1):
        mid = r.point((r.lo + r.hi) / 2)
        thick = max(r.a.thickness or 0.0, r.b.thickness or (0.94 if r.b.kind == "FLANGE" else 0.5))
        by_note = r.size_in is None and rule is not None
        if by_note:
            floor = aws_minimum_in(thick)
            r.size_in = max(rule.size_in, floor) if rule.minimum else rule.size_in
            r.size_from = (f'general note "{rule.text}"'
                           + (f", raised to the AWS D1.1 minimum {floor * 16:.0f}/16"
                              if rule.minimum and floor > rule.size_in else ""))
            r.sides = "BOTH"
        stated = r.size_in is not None
        leg_in = r.size_in if stated else aws_minimum_in(thick)
        leg = leg_in * MM_PER_INCH
        out.append(Weld(
            weld_id=f"{r.a.name}-W{i:02d}",
            weld_type="FILLET",
            leg_z_mm=round(leg, 2), throat_a_mm=round(leg / math.sqrt(2), 2),
            length_mm=round(r.length * MM_PER_INCH, 1),
            xyz=tuple(round(mid[a] * MM_PER_INCH, 2) for a in AXES),
            direction=_unit(r.axis, 1),
            leg_axis=r.leg1, leg_axis2=r.leg2,
            standard="AWS D1.1",
            source=("DRAWING_NOTE" if by_note else "DRAWING_SYMBOL") if stated else "UNKNOWN",
            validation_status=ReleaseState.VALIDATED if stated else ReleaseState.REVIEW_REQUIRED,
            block_reason=None if stated else
            f"NO_SYMBOL_REACHES_THIS_JOINT: laid at the AWS D1.1 minimum, {leg_in * 16:.0f}/16 in",
            evidence=SourceEvidence(
                extraction_method="DERIVED",
                raw_value=f"{r.joint} {r.a.name} to {r.b.name}, {r.length:.3f} in along {r.axis}",
                note=(r.size_from if by_note else
                      r.size_from + (" (both sides)" if r.sides == "BOTH" else " (arrow side, applied to the joint)"))
                if stated else "size not stated on the sheet")))
    return out


def weld_assembly(sheet: dict, report: dict, project) -> dict:
    asm = project.sheets[0].assemblies[0]
    mark = asm.assembly_mark
    length_in = asm.main_part.manufacturing_length_mm / MM_PER_INCH
    sol = solids(report, sheet["catalogue"], length_in, mark)
    runs = joints(sol)
    used_ids = {id(d.figure) for d in sheet["dimensions"]}
    symbols = read_symbols(sheet["page"], sheet["figures"], sheet["ink"], report["views_obj"], used_ids)
    usage = size_runs(runs, symbols)
    runs, trimmed = clear_corners(runs, sol)
    inherit_end_plate_size(runs)
    notes = general_weld_notes(sheet["page"])
    asm.welds = to_welds(runs, mark, notes)
    stated = sum(1 for w in asm.welds if w.source == "DRAWING_SYMBOL")
    noted = sum(1 for w in asm.welds if w.source == "DRAWING_NOTE")
    return {"welds": len(asm.welds), "sized_by_symbol": stated,
            "sized_by_general_note": noted,
            "at_aws_minimum": len(asm.welds) - stated - noted,
            "general_notes": [{"text": n.text, "size_in": n.size_in, "scope": n.scope,
                               "minimum": n.minimum,
                               "applied": n.scope in ("SHOP", "ALL")} for n in notes],
            "symbols": usage,
            "joints": sorted({r.group for r in runs}),
            "runs_trimmed_where_a_corner_is_filled": trimmed,
            "total_length_in": round(sum(r.length for r in runs), 2)}
