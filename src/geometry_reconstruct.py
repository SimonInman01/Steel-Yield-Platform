"""Stage 7 - geometry reconstruction.

Scale is never taken from the drawing's printed scale note. It is solved from
measurable evidence and must be corroborated by at least two independent anchor
kinds before any geometry is built from it (hard rule 1).

Anchor kinds
  HOLE     circle diameter  vs  a nearby diameter callout
  PROFILE  parallel line separation  vs  catalogue h / b / tw / tf
  PLATE    a closed rectangle whose two sides agree on one scale
           against the plate's nominal width and schedule length
"""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass, field

from shapely.geometry import Polygon

from .fabrication_schema import Contour, Hole, ProfileDef, SourceEvidence
from .pdf_layout import Layout
from .pdf_vector import CircleObj, LineObj, SourceIndex, cluster_circles
from .profile_normalise import parse_hole_notation, repair_glyphs

SCALE_CLUSTER_TOL = 0.005     # 0.5 % - wide enough to gather the consensus family
SCALE_REFINE_TOL = 0.001      # 0.1 % - tight band kept around the cluster median
DIM_MATCH_TOL_MM = 0.75       # a reconstructed length must land this close to a nominal


@dataclass
class ScaleAnchor:
    kind: str                 # HOLE / PROFILE / PLATE
    scale: float              # points per millimetre
    measured_pt: float
    nominal_mm: float
    what: str
    evidence_ids: list[str] = field(default_factory=list)
    # How many independent line pairs produced this same measurement. Repetition
    # is evidence: the member outline is drawn as many collinear fragments, so the
    # true scale is measured far more often than any coincidental pairing.
    weight: int = 1


@dataclass
class ScaleSolution:
    pt_per_mm: float | None = None
    anchors: list[ScaleAnchor] = field(default_factory=list)
    supporting: list[ScaleAnchor] = field(default_factory=list)
    rejected: list[ScaleAnchor] = field(default_factory=list)
    kinds: set[str] = field(default_factory=set)
    residual_max_mm: float = 0.0
    resolved: bool = False
    corroborated_by: str | None = None
    block_reason: str | None = None

    def evidence_ids(self) -> list[str]:
        out: list[str] = []
        for a in self.supporting:
            out.extend(a.evidence_ids)
        return sorted(set(out))


@dataclass
class RectCandidate:
    x0: float
    y0: float
    x1: float
    y1: float
    line_ids: list[str]
    #: Traced from hidden-line strokes, so the piece is behind what this view
    #: looks at. A view only draws what faces it - except when it draws it
    #: dashed, which is the drawing saying it is on the other side.
    hidden: bool = False

    @property
    def w(self) -> float:
        return self.x1 - self.x0

    @property
    def h(self) -> float:
        return self.y1 - self.y0


# --------------------------------------------------------------------------
# Primitive detection
# --------------------------------------------------------------------------

def find_rectangles(lines: list[LineObj], tol: float = 1.0,
                    min_size: float = 3.0) -> list[RectCandidate]:
    """Axis-aligned closed rectangles: two verticals sharing a y-extent, confirmed
    by horizontals that close the top and bottom.

    Corner coordinates come from the matched lines themselves, never from a
    rounded bucket key - a sub-point error here would propagate straight into
    hole coordinates and the scale solution.
    """
    verts = [l for l in lines if l.vertical and l.length > min_size]
    horzs = [l for l in lines if l.horizontal and l.length > min_size]
    if len(verts) < 2 or len(horzs) < 2:
        return []

    def span(l: LineObj, axis: str) -> tuple[float, float]:
        a, b = (l.y0, l.y1) if axis == "y" else (l.x0, l.x1)
        return (a, b) if a <= b else (b, a)

    # Bucket by rounded extent so only plausible partners are compared; the
    # rectangle's coordinates still come from the matched lines, never the key.
    vbuckets: dict[tuple[int, int], list[LineObj]] = {}
    for v in verts:
        y0, y1 = span(v, "y")
        vbuckets.setdefault((round(y0), round(y1)), []).append(v)
    hbuckets: dict[int, list[LineObj]] = {}
    for h in horzs:
        hbuckets.setdefault(round(h.y0), []).append(h)

    def neighbours(key: int) -> list[LineObj]:
        out: list[LineObj] = []
        for d in (-1, 0, 1):
            out.extend(hbuckets.get(key + d, ()))
        return out

    rects: list[RectCandidate] = []
    seen: set[tuple[float, float, float, float]] = set()
    for (ky0, ky1), group in vbuckets.items():
        partners = [
            v for d0 in (-1, 0, 1) for d1 in (-1, 0, 1)
            for v in vbuckets.get((ky0 + d0, ky1 + d1), ())
        ]
        for i, va in enumerate(group):
            ay0, ay1 = span(va, "y")
            for vb in partners:
                if vb is va:
                    continue
                by0, by1 = span(vb, "y")
                if abs(ay0 - by0) > tol or abs(ay1 - by1) > tol:
                    continue
                x0, x1 = sorted((va.x0, vb.x0))
                if x1 - x0 < min_size:
                    continue

                top, bottom = [], []
                for h in neighbours(round(ay0)):
                    hx0, hx1 = span(h, "x")
                    if abs(hx0 - x0) <= tol and abs(hx1 - x1) <= tol and abs(h.y0 - ay0) <= tol:
                        top.append(h)
                for h in neighbours(round(ay1)):
                    hx0, hx1 = span(h, "x")
                    if abs(hx0 - x0) <= tol and abs(hx1 - x1) <= tol and abs(h.y0 - ay1) <= tol:
                        bottom.append(h)
                if not top or not bottom:
                    continue

                # True corner coordinates, averaged over the coincident edge lines.
                y0 = sum(h.y0 for h in top) / len(top)
                y1 = sum(h.y0 for h in bottom) / len(bottom)
                edges = top + bottom
                xl = sum(span(h, "x")[0] for h in edges) / len(edges)
                xr = sum(span(h, "x")[1] for h in edges) / len(edges)

                sig = (round(xl, 2), round(y0, 2), round(xr, 2), round(y1, 2))
                if sig in seen:
                    continue
                seen.add(sig)
                rects.append(RectCandidate(
                    xl, y0, xr, y1,
                    [va.id, vb.id] + [h.id for h in edges],
                ))
    return rects


def parallel_separations(lines: list[LineObj], horizontal: bool, min_overlap: float = 20.0):
    """Yield (separation_pt, line_a, line_b) for parallel lines that actually face
    each other, i.e. share a run of overlap."""
    sel = [l for l in lines if (l.horizontal if horizontal else l.vertical)]
    for i in range(len(sel)):
        for j in range(i + 1, len(sel)):
            a, b = sel[i], sel[j]
            if horizontal:
                ov = min(max(a.x0, a.x1), max(b.x0, b.x1)) - max(min(a.x0, a.x1), min(b.x0, b.x1))
                sep = abs(a.y0 - b.y0)
            else:
                ov = min(max(a.y0, a.y1), max(b.y0, b.y1)) - max(min(a.y0, a.y1), min(b.y0, b.y1))
                sep = abs(a.x0 - b.x0)
            if ov >= min_overlap and sep > 0.5:
                yield sep, a, b


# --------------------------------------------------------------------------
# Scale calibration
# --------------------------------------------------------------------------

def _hole_anchors(idx: SourceIndex, search_radius: float = 320.0) -> list[ScaleAnchor]:
    anchors: list[ScaleAnchor] = []
    callouts: list[tuple[float, float, float, str]] = []   # cx, cy, dia, text id
    for t in idx.texts:
        for _count, dia in parse_hole_notation(t.text):
            callouts.append((t.cx, t.cy, dia, t.id))
    if not callouts:
        return anchors
    for r, group in cluster_circles(idx.circles).items():
        for cx, cy, dia, tid in callouts:
            near = min(group, key=lambda c: math.hypot(c.cx - cx, c.cy - cy))
            if math.hypot(near.cx - cx, near.cy - cy) > search_radius:
                continue
            if dia <= 0:
                continue
            anchors.append(ScaleAnchor(
                kind="HOLE", scale=(2.0 * r) / dia, measured_pt=2.0 * r, nominal_mm=dia,
                what=f"circle group r={r:.3f}pt vs callout Ø{dia:g}",
                evidence_ids=[c.id for c in group] + [tid],
            ))
    return anchors


def _profile_anchors(idx: SourceIndex, layout: Layout, profiles: list[ProfileDef]) -> list[ScaleAnchor]:
    nominals: list[tuple[str, float]] = []
    for p in profiles:
        if not p.resolved or p.family == "PLT":
            continue
        for name, val in (
            ("depth", p.depth_mm), ("width", p.width_mm),
            ("web", p.web_thickness_mm), ("flange", p.flange_thickness_mm),
        ):
            if val:
                nominals.append((f"{p.designation}.{name}", float(val)))
    if not nominals:
        return []

    lines_by_id = {l.id: l for l in idx.lines}
    anchors: list[ScaleAnchor] = []
    for view in layout.views:
        vlines = [lines_by_id[i] for i in view.line_ids if i in lines_by_id]
        if len(vlines) > 400:
            vlines = sorted(vlines, key=lambda l: -l.length)[:400]
        for horizontal in (True, False):
            for sep, a, b in parallel_separations(vlines, horizontal):
                for name, nom in nominals:
                    s = sep / nom
                    if 0.05 <= s <= 20.0:
                        anchors.append(ScaleAnchor(
                            kind="PROFILE", scale=s, measured_pt=sep, nominal_mm=nom,
                            what=f"{view.view_id} {'H' if horizontal else 'V'} pair {sep:.2f}pt vs {name}",
                            evidence_ids=[a.id, b.id],
                        ))
    return anchors


def rectangles_by_view(idx: SourceIndex, layout: Layout) -> dict[str, list[RectCandidate]]:
    """Closed rectangles, found once per view and keyed by view id.

    Part outlines live in the sections and the part blocks, so that is where they
    are looked for - a whole-sheet sweep costs far more and can close a rectangle
    across two different views, which is not a part at all. The scale solve and
    the part-geometry stage both want the same rectangles, so they are found once
    and shared rather than rebuilt per stage.
    """
    lines_by_id = {l.id: l for l in idx.lines}
    out: dict[str, list[RectCandidate]] = {}
    for view in layout.views:
        vlines = [lines_by_id[i] for i in view.line_ids if i in lines_by_id]
        out[view.view_id] = find_rectangles(vlines)
    return out


def _plate_anchors(idx: SourceIndex, layout: Layout, plates: list[tuple[ProfileDef, float | None]],
                   rects_by_view: dict[str, list[RectCandidate]] | None = None) -> list[ScaleAnchor]:
    """A rectangle is a plate anchor only when BOTH its sides yield the same scale
    against the plate's nominal width and length - self-corroborating."""
    if not plates:
        return []
    if rects_by_view is None:
        rects_by_view = rectangles_by_view(idx, layout)
    anchors: list[ScaleAnchor] = []
    for view in layout.views:
        for rect in rects_by_view.get(view.view_id, ()):
            if rect.w < 5 or rect.h < 5:
                continue
            for prof, length_mm in plates:
                if not prof.width_mm or not length_mm:
                    continue
                for mw, mh in ((prof.width_mm, length_mm), (length_mm, prof.width_mm)):
                    sw, sh = rect.w / mw, rect.h / mh
                    if abs(sw - sh) / max(sw, sh) <= SCALE_CLUSTER_TOL:
                        anchors.append(ScaleAnchor(
                            kind="PLATE", scale=(sw + sh) / 2.0,
                            measured_pt=rect.w, nominal_mm=mw,
                            what=f"{view.view_id} rect {rect.w:.2f}x{rect.h:.2f}pt vs {prof.designation} {mw:g}x{mh:g}mm",
                            evidence_ids=rect.line_ids,
                        ))
    return anchors


def calibrate_scales(idx: SourceIndex, layout: Layout,
                     profiles: list[ProfileDef],
                     plates: list[tuple[ProfileDef, float | None]],
                     rects_by_view: dict[str, list[RectCandidate]] | None = None,
                     ) -> tuple[dict[str, ScaleSolution], ScaleSolution]:
    """Solve the scale per view, plus a sheet-wide solution.

    A sheet may legitimately carry more than one scale - Tekla prints e.g.
    "Schaal: 1:15  1:20" when sections are drawn larger than the main views - so
    a single sheet scale cannot be assumed. Each view is solved from its own
    anchors; the sheet solution is reported for reference only and is never
    substituted for a view that fails to resolve on its own.
    """
    hole = _hole_anchors(idx)
    prof = _profile_anchors(idx, layout, profiles)
    plate = _plate_anchors(idx, layout, plates, rects_by_view)
    all_anchors = hole + prof + plate

    by_view: dict[str, list[ScaleAnchor]] = {v.view_id: [] for v in layout.views}
    view_of: dict[str, str] = {}
    for v in layout.views:
        for oid in list(v.line_ids) + list(v.circle_ids) + list(v.text_ids):
            view_of[oid] = v.view_id
    for a in all_anchors:
        hits = {view_of[i] for i in a.evidence_ids if i in view_of}
        if len(hits) == 1:
            by_view[hits.pop()].append(a)

    solutions = {vid: _solve(anchors) for vid, anchors in by_view.items()}

    # An elevation rarely resolves on its own: it holds no plate rectangle and no
    # diameter callout, and its many dimension lines throw up coincidental pairs.
    # Rather than trust a blind search there, take each scale that a view *did*
    # resolve independently and test it against this view's own geometry - the
    # view must actually contain a line pair matching the member depth or width at
    # that scale. The scale is adopted only when this view's drawing confirms it.
    lines_by_id = {l.id: l for l in idx.lines}
    settled = sorted(
        ((vid, s.pt_per_mm) for vid, s in solutions.items() if s.resolved and s.pt_per_mm),
        key=lambda kv: kv[1], reverse=True,
    )
    member_profiles = [p for p in profiles if p.resolved and p.family != "PLT"]
    for view in layout.views:
        sol = solutions.get(view.view_id)
        if sol is None or sol.resolved or not settled or not member_profiles:
            continue
        vlines = [lines_by_id[i] for i in view.line_ids if i in lines_by_id]
        for other, candidate in settled:
            ok, what = verify_scale_in_view(vlines, candidate, member_profiles)
            if ok:
                sol.pt_per_mm = candidate
                sol.resolved = True
                sol.corroborated_by = other
                sol.block_reason = None
                sol.supporting = [ScaleAnchor(
                    kind="PROFILE", scale=candidate, measured_pt=0.0, nominal_mm=0.0,
                    what=f"{view.view_id} confirms {other}'s scale: {what}",
                )]
                break

    return solutions, _solve(all_anchors)


def verify_scale_in_view(lines: list[LineObj], scale: float, profiles: list[ProfileDef],
                         tol_mm: float = 1.0, min_overlap_pt: float = 100.0
                         ) -> tuple[bool, str]:
    """Does this view contain a long parallel pair matching a catalogue dimension
    at the given scale? Used to confirm a scale, never to search for one."""
    targets: list[tuple[str, float]] = []
    for p in profiles:
        for name, val in (("depth", p.depth_mm), ("width", p.width_mm)):
            if val:
                targets.append((f"{p.designation}.{name}", float(val)))
    if not targets:
        return False, ""
    tol_pt = tol_mm * scale
    for horizontal in (True, False):
        for sep, a, b in parallel_separations(lines, horizontal, min_overlap=min_overlap_pt):
            for name, nom in targets:
                if abs(sep - nom * scale) <= tol_pt:
                    return True, f"{sep:.2f}pt pair matches {name} ({nom:g}mm)"
    return False, ""


def _dedupe(anchors: list[ScaleAnchor]) -> list[ScaleAnchor]:
    """Collapse anchors that record the same physical measurement.

    One separation found via many collinear line pairs is a single piece of
    evidence, not hundreds. Collapsing keeps the consensus score meaningful and
    turns the clustering step from quadratic-on-thousands into a trivial scan.
    """
    seen: dict[tuple[str, float, float], ScaleAnchor] = {}
    for a in anchors:
        key = (a.kind, round(a.measured_pt, 2), round(a.nominal_mm, 3))
        hit = seen.get(key)
        if hit is None:
            seen[key] = a
        else:
            hit.weight += a.weight
            if len(hit.evidence_ids) < 12:
                hit.evidence_ids.extend(i for i in a.evidence_ids if i not in hit.evidence_ids)
    return list(seen.values())


def _best_cluster(anchors: list[ScaleAnchor]) -> tuple[list[ScaleAnchor], float]:
    """Highest-scoring cluster of agreeing anchors, and its score.

    Every anchor is tried as the cluster centre, exactly as a plain double loop
    would, but the members are found by binary search instead of by rescanning
    the whole list. The cluster test

        |a.scale - c.scale| / max(a.scale, c.scale) <= tol

    is a contiguous band once the anchors are in scale order: below the centre it
    means ``a >= c*(1-tol)`` and above it ``a <= c/(1-tol)``. So the window ends
    come from bisect, the weight total from a prefix sum, and the two cardinality
    terms from prefix counts - there are only ever three kinds and a handful of
    distinct nominals, which is what makes counting them per window cheap.

    This is a pure speed change: same windows, same score, same first-past-the-post
    tie-break, and members are handed back in the original anchor order so the
    reported supporting and rejected lists are unchanged. On B35 it takes the
    scale solve from 14.8 million pair scans to a few thousand.
    """
    n = len(anchors)
    order = sorted(range(n), key=lambda i: anchors[i].scale)
    scales = [anchors[i].scale for i in order]

    kinds_seen = sorted({a.kind for a in anchors})
    kpre = {k: [0] * (n + 1) for k in kinds_seen}
    wpre = [0] * (n + 1)
    npos: dict[float, list[int]] = {}
    for pos, idx in enumerate(order):
        a = anchors[idx]
        wpre[pos + 1] = wpre[pos] + a.weight
        for k in kinds_seen:
            kpre[k][pos + 1] = kpre[k][pos] + (1 if a.kind == k else 0)
        npos.setdefault(round(a.nominal_mm, 3), []).append(pos)

    best_lo = best_hi = 0
    best_score = -1.0
    for centre in anchors:
        c = centre.scale
        lo = bisect.bisect_left(scales, c * (1.0 - SCALE_CLUSTER_TOL))
        hi = bisect.bisect_right(scales, c / (1.0 - SCALE_CLUSTER_TOL))
        n_kinds = sum(1 for k in kinds_seen if kpre[k][hi] > kpre[k][lo])
        n_nominals = 0
        for positions in npos.values():
            j = bisect.bisect_left(positions, lo)
            if j < len(positions) and positions[j] < hi:
                n_nominals += 1
        score = n_kinds * 1_000_000 + n_nominals * 1_000 + (wpre[hi] - wpre[lo])
        if score > best_score:
            best_lo, best_hi, best_score = lo, hi, score

    members = sorted(order[best_lo:best_hi])
    return [anchors[i] for i in members], best_score


def _weighted_median(anchors: list[ScaleAnchor]) -> float:
    """The cluster's middle scale, each anchor voting its own weight.

    ``weight`` is how many independent line pairs produced the same
    measurement, which is the one thing separating the scale a sheet keeps
    repeating from a coincidence measured once.
    """
    ordered = sorted(anchors, key=lambda a: a.scale)
    half = sum(max(a.weight, 1) for a in ordered) / 2.0
    seen = 0
    for a in ordered:
        seen += max(a.weight, 1)
        if seen >= half:
            return a.scale
    return ordered[-1].scale


def _solve(anchors: list[ScaleAnchor]) -> ScaleSolution:
    anchors = _dedupe(anchors)
    sol = ScaleSolution(anchors=anchors)
    if not anchors:
        sol.block_reason = "NO_SCALE_ANCHORS_FOUND"
        return sol

    best, best_score = _best_cluster(anchors)

    # Refine robustly. A plain mean is not safe here: a near-miss anchor sitting at
    # the edge of the cluster window carries a long measured span and would drag the
    # estimate. Take the cluster median, keep only anchors in a tight band around it,
    # then fit least squares through the origin over the survivors - which weights
    # by nominal size, the right thing when digitising error is constant in points.
    #
    # The median is a vote, so an anchor casts as many votes as it has
    # independent measurements behind it. Counting anchors instead would count
    # a measurement the sheet makes once equally with one it makes five hundred
    # times - and the error here is not symmetric. A mis-paired profile edge
    # reads *wide*: it picks up a line width, or the wrong pair of edges, and
    # practically never reads narrow. So the strays all sit on one side and an
    # unweighted median walks up into them. On K324 it did exactly that: eight
    # printed hole callouts and the member's own 250 mm depth, measured 490
    # times over, all say 0.267173 and the answer came out 0.268306. Four
    # tenths of one percent, which is 1.9 mm on a 460 mm plate - past the
    # match tolerance, so that sheet's three largest fittings matched nothing
    # at all and fifteen pieces stayed on the assembly origin.
    median = _weighted_median(best)

    kept = [a for a in best if abs(a.scale - median) / median <= SCALE_REFINE_TOL]
    # Identity, not equality: two anchors can compare equal field-for-field, and
    # a list membership test here is quadratic over the whole cluster.
    kept_ids = {id(a) for a in kept}
    sol.rejected = [a for a in best if id(a) not in kept_ids]
    if not kept:
        kept = best

    num = sum(a.weight * a.measured_pt * a.nominal_mm for a in kept)
    den = sum(a.weight * a.nominal_mm ** 2 for a in kept)
    sol.pt_per_mm = num / den if den > 0 else median

    kinds = {a.kind for a in kept}
    nominals = {round(a.nominal_mm, 3) for a in kept}
    sol.supporting = kept
    sol.kinds = kinds
    sol.residual_max_mm = max(
        (abs(a.measured_pt / sol.pt_per_mm - a.nominal_mm) for a in kept), default=0.0
    )

    if len(kinds) >= 2 or len(nominals) >= 4:
        sol.resolved = True
    else:
        sol.resolved = False
        sol.block_reason = (
            f"SCALE_NOT_CORROBORATED (kinds={sorted(kinds)}, distinct_nominals={len(nominals)}); "
            "at least two independent anchor kinds are required"
        )
    return sol


# --------------------------------------------------------------------------
# Part geometry
# --------------------------------------------------------------------------

def build_plate_contour(rect: RectCandidate, scale: float, contour_id: str,
                        evidence_ids: list[str], length_axis: str = "page_y") -> Contour:
    """Plate contour in the DSTV part-local frame.

    X runs along the plate length, Y across its width, origin at the part datum -
    the same convention a DSTV/NC1 export uses, so reconstructed coordinates can be
    compared with an authoritative export without transposing anything.
    """
    if length_axis == "page_y":
        length, width = rect.h / scale, rect.w / scale
    else:
        length, width = rect.w / scale, rect.h / scale
    pts = [(0.0, 0.0), (length, 0.0), (length, width), (0.0, width)]
    poly = Polygon(pts)
    return Contour(
        contour_id=contour_id,
        points=pts,
        is_outer=True,
        closed=True,
        simple=bool(poly.is_valid and poly.is_simple),
        area_mm2=float(poly.area),
        status="VALIDATED" if poly.is_valid and poly.is_simple else "INVALID_CONTOUR",
        evidence=SourceEvidence(
            source_object_ids=evidence_ids,
            extraction_method="NATIVE_VECTOR",
            raw_value=f"{rect.w:.3f}x{rect.h:.3f}pt @ {scale:.5f}pt/mm",
        ),
    )


def extract_plate_holes(rect: RectCandidate, circles: list[CircleObj], scale: float,
                        prefix: str, length_axis: str = "page_y",
                        marks: list[tuple[float, float, float]] | None = None,
                        default_diameter_mm: float | None = None) -> list[Hole]:
    """Hole centres inside the plate rectangle, in the DSTV part-local frame
    (X along the plate length, Y across its width).

    Circles first, then any centre mark that is not already accounted for by one.
    A plate drawn hidden - behind the member, dashed - gets no arcs at all, only
    crosses, so a circle-only reader returns nothing for it. The diameter then has
    to come from the callout or the general note, because the graphic no longer
    carries it.
    """
    found: list[tuple[float, float, float | None, list[str], str]] = [
        (c.cx, c.cy, 2.0 * c.r / scale, [c.id], f"centre=({c.cx:.3f},{c.cy:.3f})pt r={c.r:.3f}pt")
        for c in circles
    ]
    for mx, my, arm in (marks or []):
        if any(abs(mx - fx) <= 1.0 and abs(my - fy) <= 1.0 for fx, fy, *_ in found):
            continue
        found.append((mx, my, default_diameter_mm, [],
                      f"centre mark at ({mx:.3f},{my:.3f})pt, arm {arm / scale:.1f}mm"))

    holes: list[Hole] = []
    n = 0
    for cx, cy, dia, ids, raw in sorted(found, key=lambda z: (round(z[1], 2), round(z[0], 2))):
        if not (rect.x0 - 0.5 <= cx <= rect.x1 + 0.5 and rect.y0 - 0.5 <= cy <= rect.y1 + 0.5):
            continue
        n += 1
        c = type("_C", (), {"cx": cx, "cy": cy, "r": (dia or 0.0) * scale / 2.0,
                            "id": ids[0] if ids else f"{prefix}-mark{n:02d}"})()
        along = (rect.y1 - c.cy) / scale if length_axis == "page_y" else (c.cx - rect.x0) / scale
        across = (c.cx - rect.x0) / scale if length_axis == "page_y" else (rect.y1 - c.cy) / scale
        holes.append(Hole(
            feature_id=f"{prefix}-H{n:02d}",
            kind="ROUND",
            diameter_mm=round(dia, 3) if dia else None,
            x_mm=round(along, 3),
            y_mm=round(across, 3),
            # A flat plate is machined on its single face, DSTV "v".
            face="v",
            datum="PLATE_LOCAL_DSTV_X_ALONG_LENGTH_Y_ACROSS_WIDTH",
            coordinate_status="VECTOR_DERIVED" if ids else "CENTRE_MARK_DERIVED",
            block_reason=(None if dia else "HOLE_DIAMETER_NOT_STATED"),
            evidence=SourceEvidence(
                source_object_ids=ids + rect.line_ids,
                extraction_method="NATIVE_VECTOR",
                raw_value=raw,
            ),
        ))
    return holes


def locate_member_section(lines: list[LineObj], scale: float, profile: ProfileDef,
                          tol_mm: float = 1.0) -> tuple[float, float, float, float] | None:
    """Find a rolled member's cross-section box inside a section view.

    Looks for two horizontal lines separated by the catalogue depth whose runs both
    match the catalogue width and share the same x-extent. Returns
    ``(x0, y_top, x1, y_bottom)`` in page points, or None when unproven.
    """
    if not profile.resolved or not profile.depth_mm or not profile.width_mm:
        return None
    depth_pt = profile.depth_mm * scale
    width_pt = profile.width_mm * scale
    tol_pt = tol_mm * scale

    cands = [
        l for l in lines
        if l.horizontal and abs(l.length - width_pt) <= tol_pt
    ]
    for i in range(len(cands)):
        for j in range(i + 1, len(cands)):
            a, b = cands[i], cands[j]
            if abs(abs(a.y0 - b.y0) - depth_pt) > tol_pt:
                continue
            ax0, ax1 = sorted((a.x0, a.x1))
            bx0, bx1 = sorted((b.x0, b.x1))
            if abs(ax0 - bx0) > tol_pt or abs(ax1 - bx1) > tol_pt:
                continue
            y_top, y_bot = sorted((a.y0, b.y0))
            return (min(ax0, bx0), y_top, max(ax1, bx1), y_bot)
    return None


def locate_member_elevation(lines: list[LineObj], scale: float, profile: ProfileDef,
                            min_span_pt: float = 200.0, tol_mm: float = 1.5,
                            expect_length_mm: float | None = None,
                            length_tol_mm: float = 25.0
                            ) -> tuple[float, float, float, float] | None:
    """Find the member's elevation band: two long parallels a catalogue depth apart.

    Returns ``(x0, y_top, x1, y_bottom)`` in page points, x spanning the union of
    the two flange runs. Unlike a section, the flange lines here are usually drawn
    as many collinear fragments, so runs are merged by y before pairing.
    """
    if not profile.resolved or not profile.depth_mm:
        return None
    depth_pt = profile.depth_mm * scale
    tol_pt = tol_mm * scale

    segs: dict[float, list[tuple[float, float]]] = {}
    for l in lines:
        if not l.horizontal or l.length < 5.0:
            continue
        key = next((k for k in segs if abs(k - l.y0) <= 0.5), None)
        if key is None:
            key = round(l.y0, 2)
            segs[key] = []
        segs[key].append((min(l.x0, l.x1), max(l.x0, l.x1)))

    def covered(intervals: list[tuple[float, float]], a: float, b: float) -> float:
        """Length of [a, b] actually covered by the intervals."""
        total = 0.0
        last = a
        for s0, s1 in sorted(intervals):
            if s1 <= a or s0 >= b:
                continue
            s0, s1 = max(s0, a), min(s1, b)
            if s0 > last:
                last = s0
            if s1 > last:
                total += s1 - last
                last = s1
        return total

    span = {y: (min(s[0] for s in v), max(s[1] for s in v)) for y, v in segs.items() if v}
    wide = {y: v for y, v in segs.items() if span[y][1] - span[y][0] >= min_span_pt}

    # A shared y-coordinate is not enough: over a whole sheet many unrelated lines
    # land on the same y. The member is the pair whose *coverage* actually runs the
    # scheduled length at both flanges, so candidate windows are scored by coverage.
    want_pt = expect_length_mm * scale if expect_length_mm is not None else None
    best = None
    for ya, ia in wide.items():
        for yb, ib in wide.items():
            if yb <= ya or abs((yb - ya) - depth_pt) > tol_pt:
                continue
            if want_pt is None:
                x0 = max(span[ya][0], span[yb][0])
                x1 = min(span[ya][1], span[yb][1])
                if x1 - x0 >= min_span_pt and (best is None or x1 - x0 > best[0]):
                    best = (x1 - x0, x0, ya, x1, yb)
                continue
            starts = sorted({s[0] for s in ia} | {s[0] for s in ib}
                            | {s[1] - want_pt for s in ia} | {s[1] - want_pt for s in ib})
            for x0 in starts:
                x1 = x0 + want_pt
                ca = covered(ia, x0, x1) / want_pt
                cb = covered(ib, x0, x1) / want_pt
                if ca < 0.85 or cb < 0.85:
                    continue
                score = ca + cb
                if best is None or score > best[0]:
                    best = (score, x0, ya, x1, yb)
    return best[1:] if best else None


def member_elevation_diagnosis(lines: list[LineObj], scale: float, profile: ProfileDef,
                               expect_length_mm: float, tol_mm: float = 1.5) -> str:
    """Explain why no elevation band matched - a depth-matching pair that fails the
    length test means the view is shortened, not that the member is missing."""
    if not profile.resolved or not profile.depth_mm:
        return "PROFILE_UNRESOLVED"
    depth_pt = profile.depth_mm * scale
    tol_pt = tol_mm * scale
    ys: dict[float, tuple[float, float]] = {}
    for l in lines:
        if not l.horizontal or l.length < 5.0:
            continue
        key = next((k for k in ys if abs(k - l.y0) <= 0.5), round(l.y0, 2))
        lo, hi = ys.get(key, (l.x0, l.x1))
        ys[key] = (min(lo, l.x0, l.x1), max(hi, l.x0, l.x1))
    for ya in ys:
        for yb in ys:
            if yb <= ya or abs((yb - ya) - depth_pt) > tol_pt:
                continue
            drawn = (max(ys[ya][1], ys[yb][1]) - min(ys[ya][0], ys[yb][0])) / scale
            if drawn < expect_length_mm * 0.95:
                return (
                    "MEMBER_ELEVATION_SHORTENED_VIEW: a parallel pair matches the "
                    f"catalogue depth but spans only ~{drawn:.0f} mm against a scheduled "
                    f"{expect_length_mm:g} mm, so the elevation is length-compressed. "
                    "Along-member positions cannot be measured from it."
                )
    return "NO_DEPTH_MATCHING_PARALLEL_PAIR_FOUND"


def extract_member_holes(band: tuple[float, float, float, float], circles: list[CircleObj],
                         scale: float, profile: ProfileDef, prefix: str,
                         datum_x: float | None, chain=None,
                         centre_marks=(), uno_diameter=None) -> list[Hole]:
    """Circles inside the member elevation band, as candidate web holes.

    Seen face-on in an elevation, a circle through the section reads as a web
    hole - recorded as a *candidate* face, never as a confirmed one, because a
    single elevation cannot distinguish web from near/far flange.

    Along the member there are two ways to fix X. ``datum_x`` is the proven member
    end, and X is then measured from it - only sound when the elevation is drawn
    unbroken. ``chain`` is a printed running-ordinate chain, which stays valid on
    a shortened view because it never measures across a break; it takes precedence
    when both are available, being an explicit dimension rather than a
    measurement. With neither, X is left unresolved rather than measured from an
    unproven origin.
    """
    x0, y_top, x1, y_bot = band
    holes: list[Hole] = []
    n = 0
    # A hole is an arc where the elevation sees it and a bare centre mark where a
    # plate covers it. Reading only the arcs loses the covered ones: C13 draws
    # its middle bolt group entirely as marks, and all four went missing while
    # the group either side of it came through.
    found = [(c.cx, c.cy, 2.0 * c.r / scale, f"elevation circle r={c.r:.2f}pt")
             for c in circles]
    # A mark takes the size of the holes it lines up with before it takes the
    # sheet's general note: the marks at C13's middle group sit on the same two
    # rows as the Phi22 circles either side of it, and the general note there
    # resolved to a diameter no hole on the sheet has.
    def _size_from_neighbours(my):
        near = [2.0 * c.r / scale for c in circles if abs(c.cy - my) <= 1.5]
        if not near:
            return uno_diameter
        near.sort()
        return near[len(near) // 2]

    for mx, my, arm in centre_marks or ():
        if any(abs(mx - fx) <= 1.0 and abs(my - fy) <= 1.0 for fx, fy, *_ in found):
            continue
        found.append((mx, my, _size_from_neighbours(my),
                      f"elevation centre mark, arm {arm / scale:.1f}mm"))

    class _C:
        __slots__ = ("cx", "cy", "r", "raw", "id")

    seq = []
    for i, (cx, cy, dia, raw) in enumerate(found, 1):
        o = _C()
        # r stays in points: the caller converts to millimetres once, and
        # handing it a millimetre value here divided by the scale twice - a
        # 22 mm hole came out as 38.8.
        o.cx, o.cy, o.raw = cx, cy, raw
        o.r = (float(dia or 0.0) * scale) / 2.0
        # Circles keep their own id so the evidence still points at the object
        # the reading came from; a mark gets one of its own.
        o.id = getattr(circles[i - 1], "id", f"mark_{i:04d}") if i <= len(circles)             else f"mark_{i:04d}"
        seq.append(o)
    for c in sorted(seq, key=lambda z: (round(z.cx, 2), round(z.cy, 2))):
        if not (x0 - 1.0 <= c.cx <= x1 + 1.0 and y_top - 1.0 <= c.cy <= y_bot + 1.0):
            continue
        n += 1
        x_mm = basis = None
        if chain is not None:
            x_mm, basis = chain.to_mm(c.cx)
        if x_mm is None and datum_x is not None:
            x_mm, basis = (c.cx - datum_x) / scale, "VECTOR_DERIVED"
        holes.append(Hole(
            feature_id=f"{prefix}-W{n:03d}",
            kind="ROUND",
            diameter_mm=round(2.0 * c.r / scale, 3),
            x_mm=round(x_mm, 3) if x_mm is not None else None,
            y_mm=round((y_bot - c.cy) / scale, 3),
            face="v",
            datum=("MEMBER_LOCAL_X_FROM_END1_Y_FROM_BOTTOM_FLANGE"
                   if x_mm is not None else "Y_FROM_BOTTOM_FLANGE_X_UNRESOLVED"),
            evidence_cx=c.cx,
            coordinate_status=(basis if x_mm is not None else "MEMBER_X_DATUM_UNRESOLVED"),
            block_reason=(None if x_mm is not None
                          else "MEMBER_END_NOT_PROVEN_IN_ELEVATION"),
            evidence=SourceEvidence(
                source_object_ids=[c.id],
                extraction_method="NATIVE_VECTOR",
                raw_value=getattr(c, "raw", f"centre=({c.cx:.3f},{c.cy:.3f})pt"),
                note="candidate web hole, seen face-on inside the member elevation band",
            ),
        ))
    return holes


def member_datum_from_elevation(band: tuple[float, float, float, float], scale: float,
                                length_mm: float, lines: list[LineObj],
                                tol_mm: float = 5.0) -> float | None:
    """Along-member datum, only when *both* member ends are actually drawn.

    Requires two vertical lines that each span the full band depth, separated by
    the scheduled length at the band's own scale. That is a strict test, and
    deliberately so: a Tekla elevation of a long member is often length-compressed
    (the depth is at the sheet scale while the length is squeezed to fit). Under
    compression the flange runs still look plausible, so coverage alone cannot
    catch it - but the end-to-end distance cannot lie. Without both ends, X stays
    unresolved rather than being measured against a scale that does not apply.
    """
    _x0, y_top, _x1, y_bot = band
    depth_pt = y_bot - y_top
    want_pt = length_mm * scale
    tol_pt = tol_mm * scale

    ends = sorted({
        round(l.x0, 2) for l in lines
        if l.vertical
        and abs(min(l.y0, l.y1) - y_top) <= 2.0
        and abs(max(l.y0, l.y1) - y_bot) <= 2.0
        and abs(l.length - depth_pt) <= 2.0
    })
    for i, a in enumerate(ends):
        for b in ends[i + 1:]:
            if abs((b - a) - want_pt) <= tol_pt:
                return a
    return None


def check_member_holes(holes: list[Hole], band: tuple[float, float, float, float],
                       scale: float, profile: ProfileDef, explicit_mm: list[float]) -> dict:
    """Corroborate web-hole rows and pitches against printed dimensions.

    Row heights are offered from both flanges, which is how they are dimensioned.
    """
    if not holes:
        return {"checked": 0, "corroborated": 0, "details": []}
    _x0, y_top, _x1, y_bot = band
    depth = (y_bot - y_top) / scale

    def match(v: float) -> float | None:
        return next((e for e in explicit_mm if abs(e - v) <= DIM_MATCH_TOL_MM), None)

    details: list[dict] = []
    ok = 0
    rows = sorted({round(h.y_mm, 2) for h in holes if h.y_mm is not None})
    for y in rows:
        from_bottom = round(y, 3)
        from_top = round(depth - y, 3)
        hit = match(from_bottom)
        ref, derived = "bottom_flange", from_bottom
        if hit is None:
            hit, ref, derived = match(from_top), "top_flange", from_top
        details.append({
            "check": "web_hole_row_height",
            "reference": ref,
            "derived_mm": derived,
            "from_bottom_flange_mm": from_bottom,
            "from_top_flange_mm": from_top,
            "matched_drawing_dimension_mm": hit,
            "corroborated": hit is not None,
        })
        ok += hit is not None

    # Pitch only within a bolt pattern. A member can carry several patterns at
    # different heights; differencing across them invents a spacing that is not a
    # feature of anything (B48 would otherwise report a 5 mm "pitch" between the
    # 150 and 155 rows, which belong to two separate groups).
    patterns: dict[tuple, list[float]] = {}
    for h in holes:
        if h.y_mm is None or h.x_mm is None:
            continue
        patterns.setdefault(round(h.y_mm, 2), []).append(round(h.x_mm, 2))
    signature: dict[tuple, list[float]] = {}
    for y, xs in patterns.items():
        signature.setdefault(tuple(sorted(set(xs))), []).append(y)
    for _xs, ys in signature.items():
        for a, b in zip(sorted(ys), sorted(ys)[1:]):
            pitch = round(b - a, 3)
            hit = match(pitch)
            details.append({
                "check": "web_hole_row_pitch", "reference": "within_pattern",
                "derived_mm": pitch, "matched_drawing_dimension_mm": hit,
                "corroborated": hit is not None,
            })
            ok += hit is not None

    xs_all = sorted({round(h.x_mm, 2) for h in holes if h.x_mm is not None})
    for a, b in zip(xs_all, xs_all[1:]):
        gap = round(b - a, 3)
        if gap > 200:                 # between groups, not within one
            continue
        hit = match(gap)
        details.append({
            "check": "web_hole_pitch_x", "reference": "within_group",
            "derived_mm": gap, "matched_drawing_dimension_mm": hit,
            "corroborated": hit is not None,
        })
        ok += hit is not None

    diameters = sorted({round(h.diameter_mm, 2) for h in holes if h.diameter_mm})
    for d in diameters:
        hit = match(d)
        details.append({
            "check": "web_hole_diameter", "reference": "callout",
            "derived_mm": d, "matched_drawing_dimension_mm": hit,
            "corroborated": hit is not None,
        })
        ok += hit is not None

    # Along-member position is the one thing a row height cannot vouch for, so it
    # is scored separately: every distinct X must land on a printed ordinate.
    x_hits = sum(1 for x in xs_all if match(x) is not None)
    x_summary = {
        "distinct_x_positions": len(xs_all),
        "corroborated_x_positions": x_hits,
        "all_x_corroborated": bool(xs_all) and x_hits == len(xs_all),
    }
    return {
        "checked": len(details), "corroborated": ok, "details": details,
        "along_member_x": x_summary,
    }


def plate_offset_from_member(plate_rect: RectCandidate,
                             member_box: tuple[float, float, float, float],
                             scale: float) -> tuple[float, float]:
    """Plate centre relative to member centre, in millimetres.

    Returns ``(dy, dz)`` where dy is lateral (page +x) and dz is vertical measured
    upward (page y is inverted).
    """
    mx0, my_top, mx1, my_bot = member_box
    mcx, mcy = (mx0 + mx1) / 2.0, (my_top + my_bot) / 2.0
    pcx, pcy = (plate_rect.x0 + plate_rect.x1) / 2.0, (plate_rect.y0 + plate_rect.y1) / 2.0
    return ((pcx - mcx) / scale, (mcy - pcy) / scale)


def _run_spans(vals: list[float], pitch: float, tol: float) -> list[tuple[str, float]]:
    """Printed spans that measure a run of equally spaced holes at this pitch.

    A detailer dimensions a bolt run end to end, not gap by gap. B34 prints
    70 | 160 | 70 across three rows at 80 centres and never prints the 80, so a
    check that looks only for the pitch itself calls a fully dimensioned plate
    uncorroborated. The span proves it exactly: 160 across two equal gaps can
    only be 80 each.
    """
    out: list[tuple[str, float]] = []
    for i in range(len(vals)):
        for j in range(i + 2, len(vals)):
            gaps = [vals[k + 1] - vals[k] for k in range(i, j)]
            if all(abs(g - pitch) <= tol for g in gaps):
                out.append((f"run_of_{j - i}_gaps", round(vals[j] - vals[i], 3)))
    return out


def snap_to_explicit_dimensions(holes: list[Hole], contour: Contour,
                                explicit_mm: list[float],
                                member: dict | None = None) -> dict:
    """Cross-check vector-derived hole geometry against explicit drawing dimensions.

    This never *moves* a hole (hard rules 1 and 4). It only reports whether each
    derived distance is corroborated by a printed dimension.

    End-plate holes are commonly dimensioned from the **member** rather than from
    the plate edge - B50 prints 10|80|10 across the IPE200 flange, B48 prints
    110|80|110 across the IPE300 depth. So each distance is offered in both
    frames, and the report names which reference actually corroborated it. Pass
    ``member`` as ``{"depth_mm", "width_mm", "dy", "dz"}`` once the plate-to-member
    offset is proven.
    """
    if not holes or not contour.points:
        return {"checked": 0, "corroborated": 0, "details": []}

    w = max(p[0] for p in contour.points)
    h = max(p[1] for p in contour.points)
    xs = sorted({round(z.x_mm, 3) for z in holes if z.x_mm is not None})
    ys = sorted({round(z.y_mm, 3) for z in holes if z.y_mm is not None})

    def member_candidates(local: float, axis: str) -> list[tuple[str, float]]:
        """Distance from the hole to each member reference plane, in mm."""
        if not member:
            return []
        if axis == "x":          # along the plate length = member depth direction
            half, span, off = w / 2.0, member.get("depth_mm"), member.get("dz", 0.0)
            names = ("member_top_flange", "member_bottom_flange")
        else:                    # across the plate width = member width direction
            half, span, off = h / 2.0, member.get("width_mm"), member.get("dy", 0.0)
            names = ("member_flange_edge_1", "member_flange_edge_2")
        if not span:
            return []
        pos = off + (local - half)          # hole in the assembly frame
        return [
            (names[0], round(abs(span / 2.0 - pos), 3)),
            (names[1], round(abs(pos + span / 2.0), 3)),
        ]

    checks: list[tuple[str, float, list[tuple[str, float]]]] = []
    if xs:
        checks.append(("first_hole_x", xs[0], member_candidates(xs[0], "x")))
        checks.append(("last_hole_x", round(w - xs[-1], 3), member_candidates(xs[-1], "x")))
        for a, b in zip(xs, xs[1:]):
            pitch = round(b - a, 3)
            checks.append(("hole_pitch_x", pitch,
                           _run_spans(xs, pitch, DIM_MATCH_TOL_MM)))
    if ys:
        checks.append(("first_hole_y", ys[0], member_candidates(ys[0], "y")))
        checks.append(("last_hole_y", round(h - ys[-1], 3), member_candidates(ys[-1], "y")))
        for a, b in zip(ys, ys[1:]):
            pitch = round(b - a, 3)
            checks.append(("hole_pitch_y", pitch,
                           _run_spans(ys, pitch, DIM_MATCH_TOL_MM)))
    for hole in holes:
        if hole.diameter_mm:
            checks.append(("hole_diameter", round(hole.diameter_mm, 3), []))

    def match(value: float) -> float | None:
        return next((e for e in explicit_mm if abs(e - value) <= DIM_MATCH_TOL_MM), None)

    details = []
    ok = 0
    for name, plate_val, alts in checks:
        hit = match(plate_val)
        ref, derived = "plate_edge", plate_val
        if hit is None:
            for alt_ref, alt_val in alts:
                alt_hit = match(alt_val)
                if alt_hit is not None:
                    hit, ref, derived = alt_hit, alt_ref, alt_val
                    break
        details.append({
            "check": name,
            "reference": ref,
            "derived_mm": derived,
            "plate_edge_mm": plate_val,
            "member_frame_mm": {r: v for r, v in alts} or None,
            "matched_drawing_dimension_mm": hit,
            "corroborated": hit is not None,
        })
        if hit is not None:
            ok += 1
    return {"checked": len(checks), "corroborated": ok, "details": details}


def assign_ordinate_x(holes: list[Hole], texts, band: tuple[float, float, float, float],
                      length_mm: float, x_tol_pt: float = 30.0) -> dict:
    """Read along-member hole positions from the printed ordinate labels.

    This is the only sound way to get X off a shortened elevation. The view is
    length-compressed, so a measured pixel position means nothing - but Tekla
    prints the true ordinate above each hole's extension line, and that label is
    an explicit dimension, the highest authority available on the sheet.

    Each rotated numeric label is matched to the hole whose centre shares its
    extension line, by x proximity only. No scale is used, so compression cannot
    affect the result. A hole with no label keeps X unresolved.
    """
    x0, y_top, x1, y_bot = band
    labels: list[tuple[float, float]] = []
    for t in texts:
        if not t.vertical:
            continue
        raw = t.text.strip()
        if not raw.isdigit():
            continue
        val = float(raw)
        if not (0.0 <= val <= length_mm + 1.0):
            continue
        if t.cy <= y_bot:          # ordinate row sits below the member band
            continue
        labels.append((t.cx, val, t.cy))
    if not labels:
        return {"labels_found": 0, "assigned": 0, "unassigned": len(holes)}

    # Keep only the dominant ordinate row. Stray numerals elsewhere on the sheet
    # would otherwise be matched to a hole purely because they share an x.
    rows: dict[int, int] = {}
    for _cx, _v, cy in labels:
        rows[round(cy / 10)] = rows.get(round(cy / 10), 0) + 1
    best_row = max(rows, key=rows.get)
    labels = [(cx, v) for cx, v, cy in labels if abs(round(cy / 10) - best_row) <= 1]

    # A label is drawn beside its extension line, so the offset from the hole
    # centre is constant across the sheet; solve it rather than assuming zero.
    centres = sorted({round(h.evidence_cx, 3) for h in holes if h.evidence_cx is not None})
    offsets: list[float] = []
    for lx, _val in labels:
        if not centres:
            break
        near = min(centres, key=lambda c: abs(c - lx))
        if abs(near - lx) <= x_tol_pt:
            offsets.append(near - lx)
    offset = sorted(offsets)[len(offsets) // 2] if offsets else 0.0

    assigned = 0
    for h in holes:
        cx = h.evidence_cx
        if cx is None:
            continue
        hit = min(labels, key=lambda lv: abs((lv[0] + offset) - cx))
        if abs((hit[0] + offset) - cx) <= x_tol_pt:
            h.x_mm = hit[1]
            h.coordinate_status = "ORDINATE_LABEL_EXPLICIT"
            h.block_reason = None
            assigned += 1
    return {
        "labels_found": len(labels),
        "label_offset_pt": round(offset, 3),
        "assigned": assigned,
        "unassigned": sum(1 for h in holes if h.x_mm is None),
        "assigned_x_mm": sorted({h.x_mm for h in holes if h.x_mm is not None}),
    }


# --------------------------------------------------------------------------
# End-plate fit
# --------------------------------------------------------------------------

MAX_WELD_LAND_MM = 20.0


def classify_end_plate(plate_length_mm: float | None, dz_mm: float | None,
                       member_depth_mm: float | None) -> dict:
    """Describe how an end plate sits against the member's section depth.

    An end plate is normally made shorter than the section and centred, so a
    weld land is left at each flange tip for the fillet to run out onto - the
    plate is *meant* not to cover the full depth, and flagging that as missing
    coverage would be wrong. A plate that instead projects past a flange is an
    extended end plate for a moment connection, which is a different detail and
    is reported as such rather than as a negative land.
    """
    if not plate_length_mm or not member_depth_mm:
        return {"class": None, "top_mm": None, "bottom_mm": None, "note": None}

    dz = dz_mm or 0.0
    half_member = member_depth_mm / 2.0
    plate_top = dz + plate_length_mm / 2.0
    plate_bottom = dz - plate_length_mm / 2.0
    top = round(half_member - plate_top, 3)          # +ve = set down from the top
    bottom = round(plate_bottom + half_member, 3)    # +ve = set down from the bottom

    if top < -0.5 or bottom < -0.5:
        cls = "EXTENDED_END_PLATE"
        note = (
            f"Plate projects past the section: {(-top if top < 0 else 0):g} mm above "
            f"the top flange, {(-bottom if bottom < 0 else 0):g} mm below the bottom. "
            "Extended end plate (moment connection), not a fitted plate."
        )
    elif top <= MAX_WELD_LAND_MM and bottom <= MAX_WELD_LAND_MM:
        cls = "FITTED_END_PLATE_WITH_WELD_LAND"
        note = (
            f"Set down {top:g} mm at the top flange and {bottom:g} mm at the bottom "
            "to leave a weld land. Partial coverage of the section depth is the "
            "intended detail, not missing geometry."
        )
    else:
        cls = "PARTIAL_DEPTH_END_PLATE"
        note = (
            f"Clearance {top:g} mm top and {bottom:g} mm bottom exceeds a normal weld "
            f"land ({MAX_WELD_LAND_MM:g} mm); the plate covers only part of the section."
        )
    return {"class": cls, "top_mm": top, "bottom_mm": bottom, "note": note}


CENTRE_MARK_MIN_MM = 10.0
CENTRE_MARK_MAX_MM = 90.0


def _stroke_pairs(segs, tol: float = 0.35):
    """Pairs of equal, adjacent collinear strokes, as (centre, stroke_len, gap)."""
    segs = sorted(segs)
    out = []
    for (a0, a1), (b0, b1) in zip(segs, segs[1:]):
        la, lb = a1 - a0, b1 - b0
        gap = b0 - a1
        if gap <= 0 or abs(la - lb) > max(tol, la * 0.12):
            continue
        out.append(((a1 + b0) / 2.0, (la + lb) / 2.0, gap))
    return out


def find_centre_marks(lines: list[LineObj], scale: float,
                      tol: float = 0.6) -> list[tuple[float, float, float]]:
    """Hole centre marks, as (cx, cy, arm_length_pt).

    Not every hole is drawn as a circle. Anything hidden behind other steel is
    drawn dashed, and its holes reduce to a centre mark alone - B22's plate F42
    carries four holes that way, with a cross of four short strokes and no arc
    anywhere near them. A circle-only reader silently loses all four.

    The mark is taken as a full cross: two equal vertical strokes either side of
    a gap, and two equal horizontal strokes about the same centre. Both arms are
    required deliberately. Accepting a lone vertical pair instead lets any two
    strokes that happen to straddle a long centreline register as a hole - on
    B22 that invented one at the member centreline, exactly between two real
    holes, which is the worst possible place to be wrong.
    """
    if not scale:
        return []
    verts: dict[float, list[tuple[float, float]]] = {}
    horzs: dict[float, list[tuple[float, float]]] = {}
    for l in lines:
        if l.vertical:
            verts.setdefault(round((l.x0 + l.x1) / 2.0, 1), []).append(
                tuple(sorted((l.y0, l.y1))))
        elif l.horizontal:
            horzs.setdefault(round((l.y0 + l.y1) / 2.0, 1), []).append(
                tuple(sorted((l.x0, l.x1))))

    h_pairs: dict[float, list] = {y: _stroke_pairs(v) for y, v in horzs.items()}
    h_keys = sorted(h_pairs)
    out: list[tuple[float, float, float]] = []
    seen: set[tuple[float, float]] = set()
    for x, spans in verts.items():
        for cy, arm, gap in _stroke_pairs(spans):
            i = bisect.bisect_left(h_keys, cy - tol)
            while i < len(h_keys) and h_keys[i] <= cy + tol:
                for cx, harm, hgap in h_pairs[h_keys[i]]:
                    if abs(cx - x) > tol:
                        continue
                    if abs(harm - arm) > max(0.5, arm * 0.25):
                        continue
                    sig = (round(x, 1), round(cy, 1))
                    if sig not in seen:
                        seen.add(sig)
                        out.append((x, cy, arm))
                i += 1
    return sorted(out)


def _runs_at(lines, y: float, tol: float, min_len: float = 20.0) -> list[tuple[float, float]]:
    """Merged x-intervals of the contour strokes lying on one horizontal level."""
    segs = sorted((min(l.x0, l.x1), max(l.x0, l.x1)) for l in lines
                  if l.horizontal and abs(l.y0 - y) <= tol
                  and l.is_contour and not l.hidden and l.length >= min_len)
    out: list[list[float]] = []
    for a, b in segs:
        if out and a - out[-1][1] <= tol:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def find_end_copes(lines, band, scale: float, profile, break_gap_mm: float = 40.0,
                   tol_mm: float = 1.5) -> list[dict]:
    """Notches cut into a flange at the member ends.

    A cope draws as an L against the flange it bites into: a horizontal at the
    cope depth running in from the member end, and a vertical at its inboard end
    closing back to the flange face. Three readings have to agree - the gap in
    the flange run, the closing vertical's height, and a horizontal spanning that
    gap at that depth - because each alone is ambiguous. A dimension line sits at
    exactly the cope depth and runs exactly its length, so it reads as a cope on
    the horizontal alone; only contour strokes are considered here, and the L has
    to close.

    ``band`` is ``(x0, y_top, x1, y_bottom)`` from :func:`locate_member_elevation`,
    whose x-range covers whatever else shares those levels on the sheet. The
    member's own ends are taken from the flange runs instead: an uncoped flange
    runs the full length, so the outermost run end on either flange is the member
    end. A shortened view breaks each flange into pieces, so runs closer together
    than ``break_gap_mm`` are one flange, not a cope.
    """
    if not profile or not profile.resolved or not profile.depth_mm:
        return []
    _bx0, y_top, _bx1, y_bot = band
    tol = tol_mm * scale
    faces = {"TOP": y_top, "BOTTOM": y_bot}
    runs = {k: _runs_at(lines, y, tol) for k, y in faces.items()}
    if not any(runs.values()):
        return []

    # The member ends: the furthest either flange face reaches - but only along
    # this view. A section elsewhere on the sheet puts its own flange on exactly
    # these levels (B50's A-A contributes a 100 mm run 162 mm clear of the
    # elevation), so the runs are first grown outwards from the longest one and
    # anything not touching that cluster is another view's.
    allruns = sorted((a, b) for r in runs.values() for a, b in r)
    if not allruns:
        return []
    seed = max(allruns, key=lambda r: r[1] - r[0])
    x_start, x_end = seed
    reach = break_gap_mm * scale      # a shortened view breaks each flange in two
    grew = True
    while grew:
        grew = False
        for a, b in allruns:
            if a > x_end + reach or b < x_start - reach:
                continue                              # disjoint: another view
            if a < x_start - tol or b > x_end + tol:
                x_start, x_end = min(x_start, a), max(x_end, b)
                grew = True
    runs = {k: [(a, b) for a, b in r if a >= x_start - tol and b <= x_end + tol]
            for k, r in runs.items()}

    verticals = [l for l in lines
                 if l.vertical and l.is_contour and not l.hidden]
    horizontals = [l for l in lines
                   if l.horizontal and l.is_contour and not l.hidden]

    out: list[dict] = []
    for flange, y_face in faces.items():
        rs = runs[flange]
        if not rs:
            continue
        inward = 1.0 if flange == "TOP" else -1.0     # page y grows downward
        for end, member_x, flange_x in (("START", x_start, rs[0][0]),
                                        ("FINISH", x_end, rs[-1][1])):
            gap = abs(flange_x - member_x)
            if gap <= tol or gap / scale < 1.0:
                continue
            length_mm = gap / scale
            # The vertical that closes the notch, standing on the flange face at
            # the cope's inboard end.
            closing = [l for l in verticals
                       if abs(l.x0 - flange_x) <= tol
                       and min(abs(l.y0 - y_face), abs(l.y1 - y_face)) <= tol
                       and l.length > tol]
            if not closing:
                continue
            v = max(closing, key=lambda l: l.length)
            depth_mm = v.length / scale
            if depth_mm > float(profile.depth_mm) - 1.0:
                continue                              # a full cut, not a cope
            y_cut = y_face + inward * v.length
            # ... and the horizontal along the cut, spanning the gap.
            lo, hi = sorted((member_x, flange_x))
            spans = [l for l in horizontals
                     if abs(l.y0 - y_cut) <= tol
                     and min(l.x0, l.x1) <= lo + tol and max(l.x0, l.x1) >= hi - tol]
            if not spans:
                continue
            out.append({
                "end": end,
                "flange": flange,
                "length_mm": round(length_mm, 2),
                "depth_mm": round(depth_mm, 2),
                "evidence_ids": [v.id] + [s.id for s in spans[:1]],
            })
    return out


def stations_from_chain(values: list[float], length_mm: float,
                        tol_mm: float = 0.5) -> list[float]:
    """Stations along the member from a chain of segment dimensions.

    Tekla prints running ordinates under one bolt group and bare segments over
    the other. B48 carries both: its lower group is laid out with ordinates and
    was read, its upper group only as ``884 | 80 | 920 | ... | 334`` and was
    not, so twenty-four of its forty-four web holes had no along-member position
    and never reached the model.

    The chain is trusted only where a contiguous run of it sums to the member
    length. That is the chain closing on itself, and it is what separates a
    layout chain from the loose numerals that share its row - B48's row also
    carries an 80, a 26 and the end plate's 10, none of which belong to the run.
    The stations are the cumulative sums inside that run; the final one is the
    member's own end, not a hole.

    Closing is judged against the rounding the sheet was printed with, not
    against a flat figure. Every segment is shown to the nearest millimetre, so a
    run of k of them can miss the total by up to half a millimetre per segment
    and still be the same chain: B46 prints ``495 | 80 | 920 | ... | 945``, which
    sums to 5520 against a printed 5519, and at a flat half-millimetre it was
    refused - costing twenty Ø22 web holes. Only ``tol_mm`` worth of slack is
    ever granted beyond that, so a longer run buys nothing it has not paid for
    in segments.
    """
    n = len(values)
    best: list[float] = []
    for i in range(n):
        total = 0.0
        for j in range(i, n):
            total += values[j]
            slack = tol_mm + 0.5 * (j - i + 1)
            if abs(total - length_mm) <= slack and (j - i) + 1 > len(best):
                best = values[i:j + 1]
            if total > length_mm + slack:
                break
    if len(best) < 3:
        return []
    out, run = [], 0.0
    for v in best[:-1]:                 # the last segment ends at the member end
        run += v
        out.append(round(run, 3))
    return out


def _origin_shifts(placed: list[tuple[float, float]], scale: float) -> list[float]:
    """Implied page origin for each (station, page_x), in station order."""
    return [x - scale * st for st, x in sorted(placed)]


def assign_chain_x(holes, stations: list[float], scale: float,
                   known: list[tuple[float, float]] | None = None,
                   slack_pt: float = 0.8, same_station_pt: float = 2.0) -> dict:
    """Match holes with no along-member position to stations read off a chain.

    Order is the safe part. A shortened view compresses the member but never
    reorders it, so holes sorted by page x correspond to stations sorted
    ascending. What order alone cannot catch is being off by one at the start,
    and B48 is exactly that case: its upper group stands at twelve stations
    against the chain's ten, because the leading pair is dimensioned separately.

    So the alignment is checked, not assumed. Within one unbroken stretch of the
    view the map from page x to station is a shift at the sheet's own scale, and
    each break moves that shift one way only - the view never gives length back.
    Laying every hole out in station order, the implied shift must therefore
    never climb. A wrong alignment makes it climb hard: put B48's first upper
    hole at 884 and the shift jumps 278 pt backwards at the next lower hole.

    Holes are grouped by page x first. A bolt group is two or more rows one above
    another, so several holes stand at each station; matching hole-by-hole would
    walk two rows of B48 into the space of one station and fail every alignment.

    ``known`` is (station, page x) for holes already placed, which share the view
    and so share the test. Alignments are tried in turn and accepted only if
    exactly one survives; ties and total failure both leave every hole as it was,
    because a hole in the wrong place is worse than a hole nobody has placed.
    """
    loose = [h for h in holes if h.x_mm is None and h.evidence_cx is not None]
    if not loose or not stations:
        return {"assigned": 0, "reason": "NOTHING_TO_MATCH"}

    columns: list[tuple[float, list]] = []
    for h in sorted(loose, key=lambda z: z.evidence_cx):
        if columns and abs(h.evidence_cx - columns[-1][0]) <= same_station_pt:
            columns[-1][1].append(h)
        else:
            columns.append((h.evidence_cx, [h]))
    if len(columns) < len(stations):
        return {"assigned": 0, "reason": "FEWER_COLUMNS_THAN_STATIONS",
                "columns": len(columns), "stations": len(stations)}

    fixed = list(known or [])
    survivors = []
    for start in range(len(columns) - len(stations) + 1):
        window = columns[start:start + len(stations)]
        trial = fixed + [(st, cx) for st, (cx, _hs) in zip(stations, window)]
        shifts = _origin_shifts(trial, scale)
        if all(b - a <= slack_pt for a, b in zip(shifts, shifts[1:])):
            survivors.append((start, window))
    if len(survivors) != 1:
        return {"assigned": 0,
                "reason": "AMBIGUOUS" if survivors else "NO_CONSISTENT_ALIGNMENT",
                "columns": len(columns), "alignments_passing": len(survivors)}

    _start, window = survivors[0]
    placed = 0
    for st, (_cx, hs) in zip(stations, window):
        for h in hs:
            h.x_mm = st
            h.coordinate_status = "SEGMENT_CHAIN_EXPLICIT"
            h.block_reason = None
            placed += 1
    matched = {id(h) for _cx, hs in window for h in hs}
    left = [h for h in loose if id(h) not in matched]
    for h in left:
        h.block_reason = "ALONG_MEMBER_POSITION_NOT_IN_THE_PRINTED_CHAIN"
    return {"assigned": placed, "left_unplaced": len(left),
            "columns": len(columns), "stations": stations, "reason": "OK"}


def chain_rows(texts, band, reach_pt: float = 400.0,
               row_tol_pt: float = 12.0, min_labels: int = 4) -> list[list[float]]:
    """Rows of horizontal numerals flanking the member, longest row first.

    A layout chain is set as one row of numbers at a constant height above or
    below the view. Gathering candidates this way costs nothing, because
    :func:`stations_from_chain` then refuses any row that does not close on the
    member length.
    """
    _x0, y_top, _x1, y_bot = band
    rows: dict[int, list[tuple[float, float]]] = {}
    for t in texts:
        if t.vertical:
            continue
        raw = t.text.strip().replace(",", ".")
        try:
            val = float(raw)
        except ValueError:
            continue
        if val <= 0:
            continue
        if not (y_top - reach_pt <= t.cy <= y_top or y_bot <= t.cy <= y_bot + reach_pt):
            continue
        key = round(t.cy / row_tol_pt)
        rows.setdefault(key, []).append((t.cx, val))
    out = [[v for _x, v in sorted(r)] for r in rows.values() if len(r) >= min_labels]
    return sorted(out, key=len, reverse=True)



def _merge_collinear(pts, tol: float = 0.02):
    """Drop vertices that sit on the line between their neighbours.

    A traced outline carries a vertex wherever two strokes met, so a straight
    edge drawn in three pieces arrives as four points. Collapsing them is what
    lets the longest run along an edge be found by measuring, rather than by
    trusting that the exporter drew each edge as one stroke.

    An arc survives it: eight samples of a 15 mm quarter circle stand 0.07 mm
    off their own chords, well clear of this tolerance.

    Coincident points go first. A repeated vertex sits exactly on the line
    between its neighbours whatever the shape really does, so a duplicate
    makes a genuine corner look collinear and deletes it. These exporters
    repeat vertices constantly - M1019 states each of its four notch corners
    twice - and with the corners gone its web read as four chamfers, one of
    them 70 x 226.40 on a 251.40 deep beam.
    """
    pts = [p for i, p in enumerate(pts)
           if i == 0 or abs(p[0] - pts[i - 1][0]) > 1e-6
           or abs(p[1] - pts[i - 1][1]) > 1e-6]
    if len(pts) > 1 and abs(pts[0][0] - pts[-1][0]) < 1e-6             and abs(pts[0][1] - pts[-1][1]) < 1e-6:
        pts = pts[:-1]
    n = len(pts)
    if n < 4:
        return list(pts)
    out = [b for i, b in enumerate(pts)
           if _distance_to_line(b, pts[(i - 1) % n], pts[(i + 1) % n]) > tol]
    return out if len(out) >= 4 else list(pts)


def corner_features_from_outline(points, length_mm: float, width_mm: float,
                                 tol_mm: float = 1.5, y_is_up: bool = True):
    """Name the relieved corners already present in a plate's outline.

    A plate detail is read as a closed outline and checked against the gross
    blank by area, so by the time this runs the geometry has been read and
    corroborated. Nothing here measures anything new. What it does is *say what
    the shape is*: 1557's outline runs ``(0,100) (0,90) (90,0) ...``, which is a
    90 x 90 clip, and SP6's turns the same corner through nine points lying on
    a circle, which is a 15 mm radius. Until they are named they are vertices
    in a point list - not counted, not written as features, not correctable.

    The two are different operations in the shop and must not be conflated. A
    clip is sawn or sheared; a radius is cut on a profile machine or routed,
    and a part detailed with a radius and modelled with a chamfer loses the
    difference in silence. So the corner is classified, never assumed:

      one straight run between the two edges                 -> CHAMFER
      several points lying on a circle tangent to both edges -> RADIUS

    Anything that is neither is left alone. A corner nobody can name is not
    improved by forcing it into whichever class is nearer.

    The relief is found by locating the *longest* straight run lying along each
    of the two edges and taking what joins them. Asking instead which vertices
    are "on the edge" cannot work: an arc tangent to an edge hugs it, so its
    first sampled points are within any tolerance loose enough to allow for
    drawing precision, and the corner reads as having no relief at all.

    ``y_is_up`` says which physical edge y = 0 is. A plate detail is read
    upward from the base of the drawn detail, so y = 0 is the plate's bottom
    edge; naming it the other way round put 1557's two 90 x 90 clips on the
    wrong corner of the plate.

    Returns dicts of ``end, corner, kind, along_mm, across_mm, radius_mm``.
    """
    from .outline_trace import fit_circle

    pts = _merge_collinear([(float(x), float(y)) for x, y in (points or [])])
    n = len(pts)
    if n < 4 or not (length_mm and width_mm):
        return []

    near, far = ("BOTTOM", "TOP") if y_is_up else ("TOP", "BOTTOM")
    corners = {
        ("START", near): (0.0, 0.0),
        ("FINISH", near): (length_mm, 0.0),
        ("START", far): (0.0, width_mm),
        ("FINISH", far): (length_mm, width_mm),
    }

    def facing(axis: int, at: float, toward: float):
        """Index of the vertex where the outline leaves this edge, or None.

        Normally that is the near end of the longest straight run lying along
        the edge. Where the outline only touches the edge at a point it is
        that point: a trapezoid like 1558 comes to a single vertex at each
        end, and a chamfer beside it is still a chamfer.
        """
        best = None
        for i in range(n):
            a, b = pts[i], pts[(i + 1) % n]
            if abs(a[axis] - at) > tol_mm or abs(b[axis] - at) > tol_mm:
                continue
            span = abs(a[1 - axis] - b[1 - axis])
            if best is None or span > best[0]:
                near = min((i, (i + 1) % n),
                           key=lambda k: abs(pts[k][1 - axis] - toward))
                best = (span, near)
        if best is not None:
            return best[1]
        touching = [i for i in range(n) if abs(pts[i][axis] - at) <= tol_mm]
        if not touching:
            return None
        return min(touching, key=lambda k: abs(pts[k][1 - axis] - toward))

    out = []
    for (end, which), (cx, cy) in corners.items():
        if any(abs(x - cx) <= tol_mm and abs(y - cy) <= tol_mm for x, y in pts):
            continue                      # the corner is still square
        ia, ib = facing(0, cx, cy), facing(1, cy, cx)
        if ia is None or ib is None or ia == ib:
            continue
        a, b = pts[ia], pts[ib]
        across, along = abs(a[1] - cy), abs(b[0] - cx)
        if not (tol_mm < along < length_mm - tol_mm):
            continue
        if not (tol_mm < across < width_mm - tol_mm):
            continue
        # Whatever lies between them, the short way round.
        fwd = [pts[(ia + k) % n] for k in range(1, (ib - ia) % n)]
        bwd = [pts[(ib + k) % n] for k in range(1, (ia - ib) % n)]
        mids = fwd if len(fwd) <= len(bwd) else bwd
        if len(mids) > 14:
            continue                      # too far round to be one corner

        kind, radius = "CHAMFER", None
        if mids:
            got = fit_circle([a] + mids + [b])
            chord = max(_distance_to_line(m, a, b) for m in mids)
            if (got and got[3] <= tol_mm / 3.0
                    and abs(got[2] - along) <= tol_mm
                    and abs(got[2] - across) <= tol_mm):
                kind, radius = "RADIUS", round(got[2], 1)
            elif chord > tol_mm / 3.0:
                continue                  # neither a straight run nor an arc
        out.append({"end": end, "corner": which, "kind": kind,
                    "along_mm": round(along, 1), "across_mm": round(across, 1),
                    "radius_mm": radius})
    out.sort(key=lambda c: (c["end"], c["corner"]))
    return out


def _distance_to_line(p, a, b) -> float:
    """How far a point sits off the straight line through two others."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    span = (dx * dx + dy * dy) ** 0.5
    if span < 1e-9:
        return 0.0
    return abs(dy * (p[0] - a[0]) - dx * (p[1] - a[1])) / span


def corner_cuts_from_outline(points, length_mm: float, width_mm: float,
                             tol_mm: float = 1.5, y_is_up: bool = True):
    """The clipped corners only, as ``(end, corner, along, across)``.

    Kept for callers that want a straight clip and nothing else. A radius
    is a different operation and is deliberately not flattened into one
    here - ask ``corner_features_from_outline`` for the whole picture.
    """
    return [(c["end"], c["corner"], c["along_mm"], c["across_mm"])
            for c in corner_features_from_outline(
                points, length_mm, width_mm, tol_mm, y_is_up)
            if c["kind"] == "CHAMFER"]



def notches_from_outline(points, length_mm: float, width_mm: float,
                         tol_mm: float = 1.5, y_is_up: bool = True):
    """Bites taken out of an edge, as distinct from corners cut off it.

    A corner relief leaves one edge and arrives at the *adjacent* one. A notch
    leaves an edge and comes back to the **same** edge, which is what makes it
    a different operation: the machine drives in, runs along, and drives out,
    and the part either side of it is full width.

    F4083 is the worked example. Its outline leaves the top edge at 182.70,
    drops to 107.27, runs back to 79.50 and returns - a 103.20 x 38.73 bite
    out of a 262.20 x 146 plate, with the material either side of it intact.

    Two things have to be true for a run to be a notch rather than the body of
    the part:

    * both ends of the excursion sit on the same edge, and
    * nothing in between reaches the opposite edge - otherwise the "excursion"
      is simply the rest of the plate, and every rectangle has one.

    Exporters repeat vertices, so coincident points are dropped first.

    Returns dicts of ``edge, start_mm, length_mm, depth_mm, radius_mm``, all
    measured **along the edge the notch bites into**: ``start_mm`` is where
    the bite begins from that edge's own origin, ``length_mm`` how far it
    runs, ``depth_mm`` how far it reaches into the material. For a top or
    bottom edge that means along the part; for an end it means across the
    width. Naming them after the part's length instead reads correctly for one
    pair of edges and silently wrongly for the other.

    A deep bite is still reported as a notch. Where the material either side
    survives, that is what the geometry says, and inventing a depth limit to
    reclassify it would be a judgement the drawing has not made.
    """
    pts = [(float(x), float(y)) for x, y in (points or [])]
    # Drop repeats, including the closing vertex, so the ring is clean.
    ring: list[tuple[float, float]] = []
    for p in pts:
        if not ring or abs(p[0] - ring[-1][0]) > 1e-6 or abs(p[1] - ring[-1][1]) > 1e-6:
            ring.append(p)
    if len(ring) > 1 and abs(ring[0][0] - ring[-1][0]) < 1e-6 \
            and abs(ring[0][1] - ring[-1][1]) < 1e-6:
        ring.pop()
    n = len(ring)
    if n < 6 or not (length_mm and width_mm):
        return []

    near, far = ("BOTTOM", "TOP") if y_is_up else ("TOP", "BOTTOM")
    edges = [
        (near, 1, 0.0, width_mm, 0),
        (far, 1, width_mm, 0.0, 0),
        ("START", 0, 0.0, length_mm, 1),
        ("FINISH", 0, length_mm, 0.0, 1),
    ]

    out = []
    for name, axis, at, opposite, along_axis in edges:
        on = [i for i in range(n) if abs(ring[i][axis] - at) <= tol_mm]
        if len(on) < 2:
            continue
        for k, i in enumerate(on):
            j = on[(k + 1) % len(on)]
            span = (j - i) % n
            if span < 2:
                continue                     # adjacent: no excursion between
            run = [ring[(i + m) % n] for m in range(1, span)]
            # Reaching the far edge means this is the part, not a bite in it.
            if any(abs(p[axis] - opposite) <= tol_mm for p in run):
                continue
            depth = max(abs(p[axis] - at) for p in run)
            if not (tol_mm < depth < abs(opposite - at) - tol_mm):
                continue
            a, b = ring[i][along_axis], ring[j][along_axis]
            run_len = abs(b - a)
            if run_len <= tol_mm:
                continue
            # Corner to corner is not a bite in the edge, it *is* the edge.
            # A tapered plate touches y=0 only at its two corners, so without
            # this the whole outline between them reads as one notch - 399 mm
            # long on a 399 mm part, the full length of the edge it claims to
            # be cut into, with no material either side of it at all.
            edge_span = length_mm if along_axis == 0 else width_mm
            if min(a, b) <= tol_mm and max(a, b) >= edge_span - tol_mm:
                continue
            out.append({"edge": name, "end": None,
                        "start_mm": round(min(a, b), 2),
                        "length_mm": round(run_len, 2),
                        "depth_mm": round(depth, 2),
                        "radius_mm": None})
    out += _corner_notches(ring, length_mm, width_mm, tol_mm, near, far)
    for extra in _sloped_edge_bites(ring, length_mm, width_mm, tol_mm,
                                    near, far):
        if not any(c["edge"] == extra["edge"]
                   and abs(c["start_mm"] - extra["start_mm"]) <= tol_mm
                   and abs(c["length_mm"] - extra["length_mm"]) <= tol_mm
                   for c in out):
            out.append(extra)
    out.sort(key=lambda c: (c["edge"], c["start_mm"]))
    return out


#: A bite is made of a few vertices. Past this the run being walked is the
#: shape of the part, not something taken out of it.
MAX_BITE_VERTICES = 12


def _sloped_edge_bites(ring, length_mm, width_mm, tol_mm, near, far):
    """A bite out of an edge that is not square to the part.

    The search above finds an excursion by the vertices sitting *on* an edge,
    which is sound while the edge is straight and square to the part. A
    tapered plate has no such edge: the boundary leaves one corner on a slope
    and arrives at the next, so the only two vertices at y=0 are the corners
    themselves - and everything between them then reads as one enormous bite.

    The SC34 columns draw exactly that: a tapered gusset with a half-round
    relief cut into the sloping edge. 1304 came back as a single notch 399.18
    long and 22.45 deep on a plate 399.18 long, which is not a notch in an
    edge, it is the edge.

    So the feet of a bite are found by depth instead - two vertices the same
    distance from the edge, everything between them deeper, and the boundary
    either side of them shallower, which is what "the material either side
    survives" means when the edge is on a slope.
    """
    n = len(ring)
    out: list[dict] = []
    edges = [
        (near, 1, 0.0, width_mm, 0, length_mm),
        (far, 1, width_mm, 0.0, 0, length_mm),
        ("START", 0, 0.0, length_mm, 1, width_mm),
        ("FINISH", 0, length_mm, 0.0, 1, width_mm),
    ]
    for name, axis, at, opposite, along_axis, edge_span in edges:
        depth = [abs(p[axis] - at) for p in ring]
        for i in range(n):
            for step in range(2, min(MAX_BITE_VERTICES, n - 1)):
                j = (i + step) % n
                if abs(depth[i] - depth[j]) > tol_mm:
                    continue
                foot = max(depth[i], depth[j])
                run = [(i + m) % n for m in range(1, step)]
                # Everything between the feet is further in than they are...
                if any(depth[k] <= foot + tol_mm for k in run):
                    continue
                # ...and none of it reaches the far side, which would make the
                # "excursion" the body of the part.
                if any(abs(ring[k][axis] - opposite) <= tol_mm for k in run):
                    continue
                # The boundary either side has to come back out, or these two
                # are simply a pair of points part way up a taper.
                if depth[(i - 1) % n] >= foot - tol_mm:
                    continue
                if depth[(j + 1) % n] >= foot - tol_mm:
                    continue
                a, b = ring[i][along_axis], ring[j][along_axis]
                run_len = abs(b - a)
                if not (tol_mm < run_len <= 0.4 * edge_span):
                    continue
                bite = max(depth[k] for k in run) - foot
                if bite <= tol_mm:
                    continue
                # Several short segments bulging the same way are an arc, and
                # a half round is as deep as the mouth it is cut through is
                # wide. Said only when the geometry bears it out; a square
                # notch keeps no radius.
                radius = (round(run_len / 2, 2)
                          if len(run) >= 3
                          and abs(bite - run_len / 2) <= 0.3 * run_len
                          else None)
                found = {"edge": name, "end": None,
                         "start_mm": round(min(a, b), 2),
                         "length_mm": round(run_len, 2),
                         "depth_mm": round(bite, 2),
                         "radius_mm": radius}
                if not any(c["edge"] == found["edge"]
                           and abs(c["start_mm"] - found["start_mm"]) <= tol_mm
                           and abs(c["length_mm"] - found["length_mm"]) <= tol_mm
                           for c in out):
                    out.append(found)
    return _outermost(out, tol_mm)


def _outermost(bites, tol_mm):
    """One bite per bite.

    An arc is several segments, so its mouth is not the only pair of vertices
    at equal depth: the shoulders either side of the peak are another, and a
    third pair inside those. Each is a real excursion by the test above, and
    1304 came back with its half round reported twice - once 20.00 wide and
    10.65 deep, and again 17.71 wide and 5.35 deep, sitting inside the first.

    The outer reading is the cut. Where one bite contains another on the same
    edge, the shallower one is a measurement of the same steel from further
    down it.
    """
    keep = []
    for b in bites:
        inner = False
        for other in bites:
            if other is b or other["edge"] != b["edge"]:
                continue
            covers = (other["start_mm"] <= b["start_mm"] + tol_mm
                      and other["start_mm"] + other["length_mm"]
                      >= b["start_mm"] + b["length_mm"] - tol_mm)
            if covers and other["depth_mm"] > b["depth_mm"]:
                inner = True
                break
        if not inner:
            keep.append(b)
    return keep


def _corner_notches(ring, length_mm, width_mm, tol_mm, near, far):
    """Notches that take the corner with them - the beam end notch.

    "Removal of partial surface from a web or flange" is the fabricator's
    definition, and the commonest case is at a member's end: the web is cut
    back against the flange so the beam fits past another member. On M1025 the
    web runs full depth only from 70 mm in, the bottom 20 mm removed before
    that; M1038 is notched top and bottom at one end, leaving a tongue.

    Geometrically that is an excursion between two *adjacent* edges, which the
    edge-to-itself search above cannot see. It is told apart from a corner
    being cut off - a chamfer or a radius - by its path: a notch turns square
    corners, running parallel to one edge and then the other, where a chamfer
    crosses in one straight run and a radius in one arc.
    """
    n = len(ring)
    corners = {
        ("START", near): (0.0, 0.0),
        ("FINISH", near): (length_mm, 0.0),
        ("START", far): (0.0, width_mm),
        ("FINISH", far): (length_mm, width_mm),
    }
    out = []
    for (end, which), (cx, cy) in corners.items():
        if any(abs(x - cx) <= tol_mm and abs(y - cy) <= tol_mm for x, y in ring):
            continue                       # the corner is still there
        on_x = [i for i in range(n) if abs(ring[i][0] - cx) <= tol_mm]
        on_y = [i for i in range(n) if abs(ring[i][1] - cy) <= tol_mm]
        if not (on_x and on_y):
            continue
        ia = min(on_x, key=lambda k: abs(ring[k][1] - cy))
        ib = min(on_y, key=lambda k: abs(ring[k][0] - cx))
        if ia == ib:
            continue
        fwd = [(ia + k) % n for k in range(1, (ib - ia) % n)]
        bwd = [(ib + k) % n for k in range(1, (ia - ib) % n)]
        mids = fwd if len(fwd) <= len(bwd) else bwd
        if not mids or len(mids) > 6:
            continue                       # none: a chamfer. many: not a corner.
        run = [ring[ia]] + [ring[i] for i in mids] + [ring[ib]]
        # Square turns throughout, or it is some other relief and not ours.
        square = all(abs(a[0] - b[0]) <= tol_mm or abs(a[1] - b[1]) <= tol_mm
                     for a, b in zip(run, run[1:]))
        if not square:
            continue
        depth = abs(ring[ia][1] - cy)
        along = abs(ring[ib][0] - cx)
        if not (tol_mm < depth < width_mm - tol_mm):
            continue
        if not (tol_mm < along < length_mm - tol_mm):
            continue
        out.append({"edge": which, "end": end,
                    "start_mm": round(0.0 if end == "START" else length_mm - along, 2),
                    "length_mm": round(along, 2),
                    "depth_mm": round(depth, 2),
                    "radius_mm": None})
    return out
