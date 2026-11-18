"""Along-member placement from a printed ordinate chain.

A shortened elevation cannot be measured. Tekla draws the member at true scale
but removes chunks of it at break lines, so a page distance spanning a break
means nothing while a page distance *not* spanning one is exact. The printed
running-ordinate chain is what ties the two halves together, and it is an
explicit dimension - the highest authority on the sheet.

The chain is read as its own small coordinate system:

  * The ticks are the ends of the chained dimension-line segments, which are
    real geometry, not text. Their page x is exact.
  * The values come from the numerals along the row. A numeral is drawn beside
    its tick, not on it, so the offset is *solved* across the whole row rather
    than assumed - on C1 every label sits 17.3 pt to the left of its tick, and
    assuming zero would shift every part by 21 mm.
  * Between two ticks the drawing is either at true scale (no break) or not.
    That is tested, not guessed: where the local scale matches the calibrated
    one the segment is interpolated, and where it does not the feature is
    anchored to whichever tick is nearer, so a break is never crossed.

Anchoring to the nearer tick is what makes a face like a base plate outer face
resolvable at all: it sits 20 mm from the zero tick, on the near side of a
1104 mm break, so it is exactly measurable even though the rest of that segment
is not.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .weld_rules import fits_section_extremity

MAX_LABEL_OFFSET_PT = 60.0
TRUE_SCALE_TOL = 0.01          # fraction of the calibrated scale
MIN_SEGMENT_PT = 20.0
TICK_MATCH_PT = 6.0
MIN_CHAIN_SPAN_PT = 100.0


@dataclass
class OrdinateChain:
    """A running-dimension row: printed values bound to exact page positions."""

    ticks: list[tuple[float, float]]        # (value_mm, page_x), sorted by value
    scale: float                            # calibrated pt/mm
    row_y: float
    view_id: str | None = None
    label_offset_pt: float = 0.0
    notes: list[str] = field(default_factory=list)

    @property
    def span_mm(self) -> float:
        return self.ticks[-1][0] - self.ticks[0][0] if len(self.ticks) > 1 else 0.0

    def segment_kind(self, i: int) -> str:
        """TRUE_SCALE or BROKEN for the segment between tick i and i+1."""
        (v0, x0), (v1, x1) = self.ticks[i], self.ticks[i + 1]
        if v1 - v0 <= 0:
            return "BROKEN"
        local = (x1 - x0) / (v1 - v0)
        return ("TRUE_SCALE"
                if abs(local - self.scale) <= self.scale * TRUE_SCALE_TOL
                else "BROKEN")

    def to_mm(self, page_x: float) -> tuple[float | None, str]:
        """Member position for a page x, with the basis that produced it."""
        ticks = self.ticks
        if not ticks:
            return None, "NO_CHAIN"
        for i in range(len(ticks) - 1):
            (v0, x0), (v1, x1) = ticks[i], ticks[i + 1]
            if not (x0 - 0.5 <= page_x <= x1 + 0.5):
                continue
            if self.segment_kind(i) == "TRUE_SCALE":
                return v0 + (page_x - x0) / self.scale, "ORDINATE_CHAIN_TRUE_SCALE"
            # A broken segment: only the neighbourhood of each tick is honest.
            if (page_x - x0) <= (x1 - page_x):
                return v0 + (page_x - x0) / self.scale, "ORDINATE_TICK_LOCAL"
            return v1 - (x1 - page_x) / self.scale, "ORDINATE_TICK_LOCAL"
        # Outside the chain - a plate hanging off either end of the member.
        v, xt = min(ticks, key=lambda t: abs(t[1] - page_x))
        return v + (page_x - xt) / self.scale, "ORDINATE_TICK_EXTRAPOLATED"


def _tick_positions(segs, tol: float = 0.5) -> list[float]:
    """The ends of every segment on the row, deduplicated.

    Emphatically *not* a merge of abutting runs. A running chain is drawn as
    segments laid end to end, and each junction is a tick - fusing 0-2074,
    2074-2470 and 2470-5785 into one 0-5785 run throws away every interior
    ordinate and leaves the chain unusable.
    """
    ends: list[float] = []
    for a, b in segs:
        ends.extend((a, b))
    out: list[float] = []
    for v in sorted(ends):
        if not out or v - out[-1] > tol:
            out.append(v)
        else:
            out[-1] = (out[-1] + v) / 2.0
    return [round(v, 2) for v in out]


def _bind_row(ticks_x: list[float], labels, length_mm: float):
    """Bind printed values to tick positions, or None if this row is not a chain.

    The label-to-tick offset is solved, not assumed: every numeral on the row
    votes, outliers beyond a label's width are ignored, and the median wins. On
    C1 that offset is 17.3 pt and taking it as zero would move every part 21 mm.
    """
    if len(labels) < 3:
        return None
    offsets = []
    for t in labels:
        d = min(ticks_x, key=lambda x: abs(x - t.cx)) - t.cx
        if abs(d) <= MAX_LABEL_OFFSET_PT:
            offsets.append(d)
    if len(offsets) < 3:
        return None
    offsets.sort()
    offset = offsets[len(offsets) // 2]

    bound: dict[float, float] = {}
    for t in labels:
        try:
            val = float(t.text.strip())
        except ValueError:
            continue
        if not (-1.0 <= val <= length_mm + 1.0):
            continue
        tx = min(ticks_x, key=lambda x: abs(x - (t.cx + offset)))
        if abs(tx - (t.cx + offset)) > TICK_MATCH_PT:
            continue
        prev = bound.get(tx)
        if prev is None or abs(val - prev) < 1e-6:
            bound[tx] = val
    if len(bound) < 3:
        return None
    ticks = sorted((v, x) for x, v in bound.items())
    # A running chain increases in both value and page position, and it has to
    # span the member: anything else is a local dimension that shares this row.
    if any(b[1] <= a[1] for a, b in zip(ticks, ticks[1:])):
        return None
    if ticks[0][0] > 1.0 or abs(ticks[-1][0] - length_mm) > max(2.0, length_mm * 0.01):
        return None
    return ticks, offset


def find_ordinate_chains(lines, texts, scale: float, length_mm: float,
                         view_bbox=None) -> list[OrdinateChain]:
    """Every running-dimension row that spans the member, richest first.

    A row qualifies only if its ticks carry printed values running from about
    zero to about the member length: that is what separates the along-member
    chain from a local plate dimension that happens to share a y.
    """
    if not scale or length_mm <= 0:
        return []
    x0v, y0v, x1v, y1v = view_bbox or (-1e9, -1e9, 1e9, 1e9)

    rows: dict[int, list[tuple[float, float]]] = {}
    for L in lines:
        if abs(L.y0 - L.y1) > 0.4 or abs(L.x1 - L.x0) < MIN_SEGMENT_PT:
            continue
        y = (L.y0 + L.y1) / 2.0
        xa, xb = sorted((L.x0, L.x1))
        if not (x0v - 40 <= xa and xb <= x1v + 40 and y0v - 200 <= y <= y1v + 200):
            continue
        rows.setdefault(round(y * 2), []).append((xa, xb))

    numerals = [t for t in texts if t.text.strip().replace(".", "", 1).isdigit()]

    chains: list[OrdinateChain] = []
    for key, segs in rows.items():
        ticks_x = _tick_positions(segs)
        if len(ticks_x) < 3:
            continue
        row_y = key / 2.0
        # A cheap pre-filter only, and deliberately not scaled off the member
        # length: the whole point of a shortened view is that the chain spans far
        # less page than the member would at true scale. B22's chain covers 415 pt
        # of a 5613 mm member, so a "20 % of true scale" test threw away the one
        # row that could place its plate. What actually identifies a running chain
        # is that its printed values run from zero to the member length, and
        # _bind_row already insists on exactly that.
        if (ticks_x[-1] - ticks_x[0]) < MIN_CHAIN_SPAN_PT:
            continue

        near = [t for t in numerals if abs(t.cy - row_y) <= 90.0]
        # Tekla rotates the *cumulative* ordinates and leaves the incremental
        # ones upright, so the running chain can be read off the rotation alone.
        # Both are tried, rotated first, because a sheet that does not follow
        # that habit still has to be readable.
        for labels in ([t for t in near if getattr(t, "vertical", False)], near):
            solved = _bind_row(ticks_x, labels, length_mm)
            if solved:
                ticks, offset = solved
                chains.append(OrdinateChain(
                    ticks=ticks, scale=scale, row_y=row_y,
                    label_offset_pt=round(offset, 2),
                ))
                break

    chains.sort(key=lambda c: (-len(c.ticks), c.row_y))
    return chains


def member_band(lines, scale: float, target_mm: float, view_bbox,
                tol_mm: float = 1.5):
    """The pair of long parallels a known section dimension apart, in one view."""
    x0v, y0v, x1v, y1v = view_bbox
    # Bucketed only to group collinear fragments; the y that comes back is the
    # matched line's own coordinate. Returning the bucket instead puts the
    # centreline up to half a bucket out, which lands straight on every offset
    # measured from it.
    runs: dict[int, list[float]] = {}
    for L in lines:
        if abs(L.y0 - L.y1) > 0.4:
            continue
        y = (L.y0 + L.y1) / 2.0
        if not (y0v - 5 <= y <= y1v + 5):
            continue
        xa, xb = sorted((L.x0, L.x1))
        if xb < x0v - 5 or xa > x1v + 5:
            continue
        slot = runs.setdefault(round(y * 2), [0.0, y])
        slot[0] += xb - xa
    keys = sorted(runs)
    best = None
    for i, ka in enumerate(keys):
        wa, ya = runs[ka]
        for kb in keys[i + 1:]:
            wb, yb = runs[kb]
            if abs((yb - ya) / scale - target_mm) > tol_mm:
                continue
            weight = min(wa, wb)
            if best is None or weight > best[0]:
                best = (weight, ya, yb)
    return (best[1], best[2]) if best else None


def place_inclined_plates(assembly, chain: OrdinateChain, scale: float,
                          elevation_bbox, depth_mm: float, lines,
                          end_cut: dict | None = None,
                          tol_mm: float = 1.5) -> dict:
    """Place a plate drawn as a parallel pair of edges in the elevation.

    A cap welded to a raked cut is not axis aligned, so it has no rectangle to
    match and the rectangle-based pass skips it. What it does have is its two
    long faces, drawn as equal parallel lines the plate length long and its
    thickness apart - which fixes position *and* orientation together, including
    the rake, rather than squaring the plate off and calling it placed.
    """
    report: dict[str, dict] = {}
    main = assembly.main_part
    if main is None or chain is None or not elevation_bbox:
        return report
    band = member_band(lines, scale, depth_mm, elevation_bbox)
    if not band:
        return report
    c_elev = (band[0] + band[1]) / 2.0
    x0v, y0v, x1v, y1v = elevation_bbox

    cand = []
    for L in lines:
        dx, dy = L.x1 - L.x0, L.y1 - L.y0
        n = (dx * dx + dy * dy) ** 0.5
        if n < 1e-6:
            continue
        xm, ym = (L.x0 + L.x1) / 2.0, (L.y0 + L.y1) / 2.0
        if not (x0v - 5 <= xm <= x1v + 5 and y0v - 5 <= ym <= y1v + 5):
            continue
        # Direction normalised to a half-circle so opposing edges pair up.
        ux, uy = (dx / n, dy / n) if dx >= 0 else (-dx / n, -dy / n)
        cand.append((n / scale, ux, uy, xm, ym, L))

    for part in assembly.parts:
        if part is main or part.part_type != "PLATE":
            continue
        if part.placement_status.startswith("VALIDATED"):
            continue
        t = float(part.thickness_mm or 0.0)
        L_mm = float(part.manufacturing_length_mm or 0.0)
        if not (t and L_mm):
            continue
        # One instance only. With several the pairing is ambiguous - any face of
        # one instance pairs just as well with a face of another - and guessing
        # collapses the whole set onto a single wrong position.
        if (part.quantity_per_assembly or 1) != 1:
            continue
        edges = [c for c in cand if abs(c[0] - L_mm) <= tol_mm]
        hits = []
        for i, a in enumerate(edges):
            for b in edges[i + 1:]:
                if abs(a[1] * b[1] + a[2] * b[2]) < 0.999:      # not parallel
                    continue
                sx, sy = b[3] - a[3], b[4] - a[4]
                # Separation across the faces, not along them.
                gap = abs(sx * -a[2] + sy * a[1]) / scale
                if abs(gap - t) > tol_mm:
                    continue
                # An axis-aligned pair is the rectangle pass's business. If that
                # pass left the part behind, an upright pair here is a coincidence
                # of some other outline, not this plate.
                if abs(a[2]) < 0.035 or abs(a[1]) < 0.035:
                    continue
                hits.append((abs(gap - t), a, b))
        # Ambiguity is reported by staying out of the way, not resolved by
        # picking the closest fit.
        distinct = {(round(h[1][3], 1), round(h[1][4], 1),
                     round(h[2][3], 1), round(h[2][4], 1)) for h in hits}
        if len(distinct) != 1:
            continue
        _, a, b = hits[0]
        cx, cy = (a[3] + b[3]) / 2.0, (a[4] + b[4]) / 2.0
        x_mm, basis = chain.to_mm(cx)
        if x_mm is None:
            continue
        z_mm = (c_elev - cy) / scale
        # Page y runs down the sheet and model z runs up it, so the thickness
        # normal flips sign in z on the way into the model.
        nx, nz = -a[2], -a[1]
        norm = (nx * nx + nz * nz) ** 0.5 or 1.0
        nx, nz = nx / norm, nz / norm
        if nx < 0:
            nx, nz = -nx, -nz
        # The pair of faces gives the plate's *mid-thickness*, but the writer
        # sweeps the solid from the placement point along the thickness axis.
        # Handing it the middle pushes the plate half a thickness outboard -
        # 5 mm past the printed envelope on C1 - so step back to the inner face.
        x_mm -= nx * t / 2.0
        z_mm -= nz * t / 2.0
        if end_cut is not None:
            # A cap is welded flat onto the end of the member, so its inner face
            # *is* the cut plane. Measured off two drawn edges it lands within a
            # fraction of a millimetre of that, but a fraction is still a gap, and
            # a gap is what the weld rules and any clash check will report. Snap
            # the orientation and seat the face on the plane so the two agree
            # exactly, and record how far it moved.
            cn = end_cut["normal"]
            gap = ((x_mm - end_cut["x_at_centre"]) * cn[0] + z_mm * cn[2])
            x_mm -= gap * cn[0]
            z_mm -= gap * cn[2]
            nx, nz = cn[0], cn[2]
            seated = f"; seated on the end cut (moved {abs(gap):.2f} mm)"
            # A cap plate fits the extremity of the cross section, so it is
            # centred on it - the fabricator's rule, and the only thing that
            # fixes where it sits *in* the cut plane. Measured off the drawn face
            # pair, C11's came out 9.4 mm down the rake: hanging 16 mm below the
            # bottom flange and 4.4 mm short of the top.
            if fits_section_extremity(part, main):
                x_mm, z_mm = float(end_cut["x_at_centre"]), 0.0
                seated += "; centred on the section, which a cap plate fits"
        else:
            seated = ""
        part.instance_placements = [(round(x_mm, 2), 0.0, round(z_mm, 2))]
        part.instance_labels = [f"{part.part_mark}-01"]
        part.instance_axes = [((round(nx, 6), 0.0, round(nz, 6)), (0.0, 1.0, 0.0))]
        part.instance_notes = [
            f"x from ordinate chain ({basis}); orientation from the drawn face pair "
            f"({_incline_deg(nx, nz):.1f} deg off the member axis){seated}"
        ]
        part.placement_status = "VALIDATED_FROM_DRAWN_FACE_PAIR"
        part.nc_block_reasons = [
            r for r in (part.nc_block_reasons or [])
            if not r.startswith("PART_PLACEMENT_")
        ]
        report[part.part_mark] = {
            "instances": 1,
            "placements": part.instance_placements,
            "basis": [basis],
            "incline_deg": round(_incline_deg(nx, nz), 2),
        }
    return report


def _incline_deg(nx: float, nz: float) -> float:
    import math
    return abs(math.degrees(math.atan2(nz, nx)))


def _rects_in(rects, bbox, pad: float = 5.0):
    x0, y0, x1, y1 = bbox
    return [r for r in rects
            if x0 - pad <= r.x0 and r.x1 <= x1 + pad
            and y0 - pad <= r.y0 and r.y1 <= y1 + pad]


def _match(r, scale, a_mm, b_mm, tol_mm: float = 1.2) -> bool:
    """Does this rectangle measure a_mm across the page and b_mm down it?"""
    if not (a_mm and b_mm):
        return False
    return (abs((r.x1 - r.x0) / scale - a_mm) <= tol_mm
            and abs((r.y1 - r.y0) / scale - b_mm) <= tol_mm)


def place_plates(assembly, rects, chain: OrdinateChain, scale: float,
                 elevation_bbox, plan_bbox, depth_mm: float, width_mm: float,
                 lines, texts=()) -> dict:
    """Locate every unplaced plate from its own outlines in two views.

    The plan view enumerates the instances - a pair of stiffeners either side of
    the web shows as two rectangles at one station, which is the only place that
    count is visible - and supplies the across-member offset. The elevation
    supplies the offset through the depth. Along the member, neither view is
    measured: x comes from the ordinate chain.
    """
    report: dict[str, dict] = {}
    main = assembly.main_part
    if main is None or chain is None:
        return report

    member_length = float(main.manufacturing_length_mm or 0.0)
    elev = _rects_in(rects, elevation_bbox) if elevation_bbox else []
    plan = _rects_in(rects, plan_bbox) if plan_bbox else []
    band_elev = member_band(lines, scale, depth_mm, elevation_bbox) if elevation_bbox else None
    band_plan = member_band(lines, scale, width_mm, plan_bbox) if plan_bbox else None
    if not band_elev or not band_plan:
        return report
    c_elev = (band_elev[0] + band_elev[1]) / 2.0
    c_plan = (band_plan[0] + band_plan[1]) / 2.0

    for part in assembly.parts:
        if part is main or part.part_type != "PLATE":
            continue
        if part.placement_status.startswith("VALIDATED"):
            continue
        t = float(part.thickness_mm or 0.0)
        w = float(part.width_mm or 0.0)
        L = float(part.manufacturing_length_mm or 0.0)
        if not t:
            continue
        # Which way the plate is turned is read off the drawing, not assumed.
        # An end plate or stiffener has its thickness along the member and reads
        # t x w in plan; a plate fixed to the side of the section has its
        # thickness across the member and reads w x t. B22's F42 is the second
        # kind, and matching only the first left it at the origin.
        # ``lead`` is how far the placement point sits behind the outline's near
        # edge along the member. The writer sweeps the thickness *from* the
        # placement but centres the profile *on* it, so the two orientations do
        # not take the same anchor: thickness along the member is anchored at the
        # near face (lead 0), while thickness across it puts the plate's length
        # in the profile, which is centred - so the anchor is the middle. Reading
        # the near edge for both put B22's F42 solid at 606..746 where the drawing
        # says 676..816, half its own length out, and dragged its bolt stations
        # off the plate with it.
        for axis, ref, p_dims, e_dims, lead in (
            ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (t, w), (t, L), 0.0),
            ((0.0, 1.0, 0.0), (1.0, 0.0, 0.0), (w, t), (w, L), w / 2.0),
        ):
            p_rects = sorted((r for r in plan if _match(r, scale, *p_dims)),
                             key=lambda r: (r.x0, r.y0))
            e_rects = sorted((r for r in elev if _match(r, scale, *e_dims)),
                             key=lambda r: (r.x0, r.y0))
            if p_rects:
                break
        if not p_rects:
            continue
        # Two plates of the same size match the same outlines, so size alone
        # cannot say whose they are. The mark can: B35 labels six F46 across the
        # plan and its single F59 only in section B-B, so the plan's rectangles
        # are F46's and F59 must be placed from its own detail. Letting both
        # claim them gave the qty-1 plate three instances at the qty-7 plate's
        # stations.
        if _claimed_by_another(part, assembly, texts, plan_bbox, scale):
            continue
        owned = _rects_owned_by(part, assembly, texts, plan_bbox, p_rects, scale)
        if owned is not None:
            if not owned:
                continue
            p_rects = owned

        locs, labels, notes, axes, bases = [], [], [], [], []
        for i, pr in enumerate(p_rects):
            x_mm, basis = chain.to_mm(pr.x0)
            if x_mm is None:
                continue
            x_mm += lead
            y_mm = ((pr.y0 + pr.y1) / 2.0 - c_plan) / scale
            near = [e for e in e_rects if abs(e.x0 - pr.x0) <= 1.0]
            if near:
                z_mm = (c_elev - (near[0].y0 + near[0].y1) / 2.0) / scale
            else:
                z_mm = 0.0
            locs.append((round(x_mm, 2), round(y_mm, 2), round(z_mm, 2)))
            labels.append(f"{part.part_mark}-{i + 1:02d}")
            axes.append((axis, ref))
            notes.append(
                f"x from ordinate chain ({basis}); y from plan view; "
                f"z from elevation{'' if near else ' UNRESOLVED - centred'}"
            )
            bases.append(basis)
        if not locs:
            continue

        # Outlines the rectangle search missed, recovered from the part marks.
        # An identical pair of plates cannot be told apart by size - B35's F46
        # and F59 are both 10 x 170 x 286, so every rectangle matched both and
        # the qty-1 plate collected the qty-7 plate's stations. The mark says
        # which. It is drawn beside its plate at a fixed offset, so the offset is
        # solved against the outlines that *were* found and then used to place
        # the marks that have none.
        locs, labels, notes, axes, bases = _instances_from_marks(
            part, texts, plan_bbox, p_rects, locs, labels, notes, axes, bases,
            chain, scale, lead, axis, ref, member_length,
        )
        # Finding fewer outlines than the schedule counts means instances are
        # hidden, coincident or drawn only in a view this pass did not read. The
        # ones found may well be right, but the set is incomplete, so it is not
        # called validated - a part silently short of its own quantity is worse
        # than one still marked unresolved.
        qty = part.quantity_per_assembly
        complete = qty is None or len(locs) == qty
        if not complete and qty and len(locs) < qty:
            # Place the instances that were found and keep the rest. Dropping the
            # ones whose outline is not drawn would quietly shrink the assembly -
            # a part missing from a fabrication model is a worse error than one
            # sitting at the datum with its position openly unresolved.
            prior = list(part.instance_placements or [])
            for k in range(len(locs), qty):
                locs.append(prior[k] if k < len(prior) else (0.0, 0.0, 0.0))
                labels.append(f"{part.part_mark}-{k + 1:02d}")
                axes.append((axis, ref))
                notes.append("along-member position UNRESOLVED: no outline for "
                             "this instance in the elevation or plan")
        part.instance_placements = locs
        part.instance_labels = labels
        part.instance_notes = notes
        part.instance_axes = axes
        if complete:
            part.placement_status = "VALIDATED_FROM_ORDINATE_CHAIN"
            part.nc_block_reasons = [
                r for r in (part.nc_block_reasons or [])
                if not r.startswith("PART_PLACEMENT_")
            ]
        else:
            part.placement_status = "PARTIAL_FROM_ORDINATE_CHAIN"
        report[part.part_mark] = {
            "instances": len(locs),
            "placements": locs,
            "basis": sorted(set(bases)),
            "expected_qty": qty,
            "complete": complete,
        }
    return report


ANGLE_RE = __import__("re").compile(r"(\d+(?:[.,]\d+)?)\s*°")
END_CUT_SQUARE_TOL_DEG = 0.2


def end_cut_from_drawing(texts, length_mm: float, depth_mm: float,
                         lines=None, scale: float | None = None,
                         elevation_bbox=None, tol_mm: float = 1.0) -> dict | None:
    """Read a raked end off the drawing, two independent ways, and agree them.

    A shortened elevation cannot be measured, but the sheet states the cut twice
    over and both statements are exact:

      * the pair of end ordinates - C1 prints 5747 and 5785 against a 230 deep
        section, so the run is 38 over 230 and the cut is atan(38/230) off square;
      * the angle callout beside the cut - 80.5 deg to the member axis, which is
        the same 9.5 deg off square.

    Neither is trusted alone. Where both are present they must agree, and the
    disagreement between them is reported as the precision of the result: the
    ordinates are printed rounded, so they are worth about a tenth of a degree.
    """
    import math

    # Both ordinates have to lie *at the end*, not merely be large. A rake steep
    # enough to matter still runs less than about a section depth and a half, so
    # that is the window - without it C1's intermediate 3315 pairs with 5785 and
    # reports an 85 degree cut.
    reach = max(depth_mm * 1.5, tol_mm) if depth_mm else tol_mm
    ends = sorted({
        v for v in (_as_float(t.text) for t in texts)
        if v is not None and length_mm - reach <= v <= length_mm + tol_mm
    })
    by_ordinate = None
    if len(ends) >= 2 and depth_mm:
        run = ends[-1] - ends[0]
        if run > tol_mm:
            by_ordinate = math.degrees(math.atan2(run, depth_mm))

    by_angle = None
    for t in texts:
        m = ANGLE_RE.search(t.text)
        if not m:
            continue
        try:
            a = float(m.group(1).replace(",", "."))
        except ValueError:
            continue
        if 30.0 <= a < 90.0:
            by_angle = 90.0 - a
            break

    angle = by_ordinate if by_ordinate is not None else by_angle
    if angle is None or angle <= END_CUT_SQUARE_TOL_DEG:
        return None
    # A cut has to be bound to the drawn shape, never inferred from numerals
    # alone. Two values near the end of the member are not evidence of a rake -
    # on B22 the nearest pair are feature dimensions, 5498 and 5613, and reading
    # them as end ordinates invented a 40.8 degree mitre on a square-cut beam.
    # So the angle must be corroborated: either the sheet states it outright, or
    # the end is actually drawn on the slant.
    if by_ordinate is not None and by_angle is not None:
        if abs(by_ordinate - by_angle) > END_CUT_AGREE_TOL_DEG:
            return None
    elif not _end_is_drawn_raked(lines, angle, scale, depth_mm, elevation_bbox):
        return None
    run = math.tan(math.radians(angle)) * depth_mm
    nx, nz = depth_mm, -run
    n = math.hypot(nx, nz)
    parts = []
    if by_ordinate is not None:
        parts.append(f"end ordinates {ends[0]:g} and {ends[-1]:g} over depth {depth_mm:g}"
                     f" -> {by_ordinate:.3f} deg")
    if by_angle is not None:
        parts.append(f"angle callout -> {by_angle:.3f} deg")
    return {
        "end": "FINISH",
        "normal": (round(nx / n, 6), 0.0, round(nz / n, 6)),
        "x_at_centre": round(length_mm - run / 2.0, 3),
        "angle_deg": round(angle, 3),
        "agreement_deg": (round(abs(by_ordinate - by_angle), 3)
                          if (by_ordinate is not None and by_angle is not None) else None),
        "evidence": "; ".join(parts),
    }


def _as_float(raw: str):
    raw = raw.strip().replace(",", ".")
    try:
        return float(raw)
    except ValueError:
        return None


END_CUT_AGREE_TOL_DEG = 0.5


def _end_is_drawn_raked(lines, angle_deg: float, scale: float | None,
                        depth_mm: float, elevation_bbox=None,
                        tol_deg: float = 1.5) -> bool:
    """Is there actually a slanted edge at the member end, at this angle?

    The corroboration of last resort, and the one that keeps a cut tied to the
    drawing rather than to arithmetic on numerals. A genuine rake is a line: it
    runs at the derived angle off vertical and is about a section depth long
    measured along the slope. If nothing like that is drawn, the member is cut
    square whatever the nearby dimensions happen to read.
    """
    import math

    if not scale or not depth_mm:
        return False
    want = math.radians(angle_deg)
    want_len = depth_mm / max(math.cos(want), 1e-6)
    x0v, y0v, x1v, y1v = elevation_bbox or (-1e9, -1e9, 1e9, 1e9)
    for L in lines:
        dx, dy = L.x1 - L.x0, L.y1 - L.y0
        if abs(dx) < 0.4 or abs(dy) < 0.4:
            continue                                  # axis aligned: not a rake
        xm, ym = (L.x0 + L.x1) / 2.0, (L.y0 + L.y1) / 2.0
        if not (x0v - 5 <= xm <= x1v + 5 and y0v - 5 <= ym <= y1v + 5):
            continue
        got = math.degrees(math.atan2(abs(dx), abs(dy)))    # off vertical
        if abs(got - angle_deg) > tol_deg:
            continue
        if abs(math.hypot(dx, dy) / scale - want_len) <= max(3.0, want_len * 0.05):
            return True
    return False


FLANGE_EDGE_TOL_PT = 0.6
HOLE_DIA_RANGE_MM = (8.0, 60.0)


def flange_stations_from_elevation(lines, band, scale: float, tf: float, chain,
                                   pair_tol_mm: float = 1.5) -> dict:
    """Which flange each hole goes through, read off the elevation.

    A plan view sees both flanges square on and draws them on top of each other,
    so it cannot say whether a hole is through the top or the bottom - B22 has no
    view from underneath, and every one of its flange holes came out of the plan
    as a candidate. The elevation does say, plainly: the flange is edge-on there,
    so a hole through it is drawn as two short vertical lines spanning exactly
    that flange's thickness, a diameter apart. Which band they sit in is the
    answer.

    Returns ``{"o": [station_mm, ...], "u": [...]}``.
    """
    out: dict[str, list[float]] = {"o": [], "u": []}
    if not (band and scale and tf and chain):
        return out
    _x0, y_top, _x1, y_bot = band
    spans = {
        "o": (y_top, y_top + tf * scale),
        "u": (y_bot - tf * scale, y_bot),
    }
    for face, (lo, hi) in spans.items():
        edges = []
        for L in lines:
            if abs(L.x0 - L.x1) > 0.4:
                continue
            a, b = sorted((L.y0, L.y1))
            if abs(a - lo) <= FLANGE_EDGE_TOL_PT and abs(b - hi) <= FLANGE_EDGE_TOL_PT:
                edges.append(round((L.x0 + L.x1) / 2.0, 2))
        edges = sorted(set(edges))
        # Two edges a hole's width apart are one bore. Anything else on this band
        # is the section's own outline or a cut, and is left alone.
        used = set()
        for i, a in enumerate(edges):
            if a in used:
                continue
            for b in edges[i + 1:]:
                gap = (b - a) / scale
                if gap < HOLE_DIA_RANGE_MM[0]:
                    continue
                if gap > HOLE_DIA_RANGE_MM[1]:
                    break
                mm, _basis = chain.to_mm((a + b) / 2.0)
                if mm is not None:
                    out[face].append(round(mm, 2))
                used.add(a)
                used.add(b)
                break
    return out


def apply_flange_faces(holes, stations: dict, tol_mm: float = 2.5) -> int:
    """Set each flange hole's face from the station the elevation drew it at."""
    fixed = 0
    for h in holes:
        if h.face not in ("o", "u") or h.x_mm is None:
            continue
        hit = None
        for face, xs in stations.items():
            for x in xs:
                if abs(float(h.x_mm) - x) <= tol_mm:
                    hit = face
                    break
            if hit:
                break
        if hit is None or hit == h.face:
            continue
        h.face = hit
        h.block_reason = None
        if h.evidence:
            h.evidence.note = (
                (h.evidence.note or "")
                + "; flange decided by the edge-on pair in the elevation"
            ).strip("; ")
        fixed += 1
    return fixed


MARK_OFFSET_WINDOW_PT = 320.0
MARK_HIT_TOL_PT = 4.0


def _instances_from_marks(part, texts, plan_bbox, p_rects, locs, labels, notes,
                          axes, bases, chain, scale, lead, axis, ref,
                          member_length):
    """Add the instances whose outline was not found, located by their mark.

    Only ever *adds*, and only up to the scheduled quantity. The offset between
    a mark and its outline is solved from the pairs that did match rather than
    assumed, and a station is accepted only if it lands on the member - the same
    marks read with the offset one station out put B35's last plate at 12785 on
    an 11570 beam, which is how the sign was settled.
    """
    qty = part.quantity_per_assembly
    if not qty or len(locs) >= qty or not p_rects or plan_bbox is None:
        return locs, labels, notes, axes, bases
    mark = (part.part_mark or "").strip()
    if not mark:
        return locs, labels, notes, axes, bases


    # The marks spread wider than the box cut around the view's geometry - B35
    # labels its last F46 178 pt outside the plan bbox, and a tight window lost
    # that plate and left its two bolts on the member. The real guard is not a
    # page window but that the station lands on the member, checked below.
    marks = _marks_in(texts, mark, plan_bbox, pad_x=600.0, pad_y=200.0)
    if len(marks) < 2:
        return locs, labels, notes, axes, bases

    centres = sorted((r.x0 + r.x1) / 2.0 for r in p_rects)
    offsets = []
    for m in marks:
        near = min(centres, key=lambda c: abs(c - m))
        if abs(near - m) <= MARK_OFFSET_WINDOW_PT:
            offsets.append(near - m)
    if len(offsets) < 2:
        return locs, labels, notes, axes, bases
    offsets.sort()
    offset = offsets[len(offsets) // 2]

    half = (p_rects[0].x1 - p_rects[0].x0) / 2.0
    known = {round(v[0], 1) for v in locs}
    added = 0
    for m in marks:
        if len(locs) + 0 >= qty:
            break
        page_c = m + offset
        if any(abs(page_c - c) <= MARK_HIT_TOL_PT for c in centres):
            continue                      # this one already has its outline
        x_mm, basis = chain.to_mm(page_c - half)
        if x_mm is None:
            continue
        x_mm += lead
        if not (-1.0 <= x_mm <= (member_length or 0.0) + 1.0):
            continue                      # off the end: the offset, not a plate
        if any(abs(x_mm - k) <= 2.0 for k in known):
            continue
        known.add(round(x_mm, 1))
        ref_loc = locs[0]
        locs.append((round(x_mm, 2), ref_loc[1], ref_loc[2]))
        labels.append(f"{part.part_mark}-{len(locs):02d}")
        axes.append((axis, ref))
        notes.append(
            f"x from ordinate chain ({basis}) via the part mark, its outline not "
            f"found in the plan; across and through the depth taken from the "
            f"instances that were drawn")
        bases.append(basis)
        added += 1
    if added:
        order = sorted(range(len(locs)), key=lambda i: locs[i][0])
        locs = [locs[i] for i in order]
        notes = [notes[i] for i in order]
        axes = [axes[i] for i in order]
        bases = [bases[i] for i in order]
        labels = [f"{part.part_mark}-{i + 1:02d}" for i in range(len(locs))]
    return locs, labels, notes, axes, bases


def _marks_in(texts, mark: str, bbox, pad_x: float = 120.0,
              pad_y: float = 200.0) -> list[float]:
    """Page x of every occurrence of this part mark inside a view."""
    if bbox is None or not mark:
        return []
    x0, y0, x1, y1 = bbox
    return sorted(
        t.cx for t in texts
        if t.text.strip() == mark
        and x0 - pad_x <= t.cx <= x1 + pad_x
        and y0 - pad_y <= t.cy <= y1 + pad_y
    )


def _same_size(a, b, tol: float = 1.2) -> bool:
    def dims(q):
        return (float(q.thickness_mm or 0.0), float(q.width_mm or 0.0),
                float(q.manufacturing_length_mm or 0.0))
    return all(abs(u - v) <= tol for u, v in zip(dims(a), dims(b)))


def _claimed_by_another(part, assembly, texts, plan_bbox, scale) -> bool:
    """Do this plate's outlines in the plan actually belong to a twin of it?

    Only ever fires when another plate is the same size *and* is marked in that
    view while this one is not. Where neither is marked, or both are, nothing is
    decided here and both go on to be placed as before - a rule that guesses
    between twins is worse than one that declines to.
    """
    mine = _marks_in(texts, part.part_mark, plan_bbox)
    if mine:
        return False
    for _asm, other in [(assembly, q) for q in assembly.parts]:
        if other is part or other.part_type != "PLATE":
            continue
        if not _same_size(part, other):
            continue
        if _marks_in(texts, other.part_mark, plan_bbox):
            return True
    return False


def _rects_owned_by(part, assembly, texts, plan_bbox, p_rects, scale):
    """Keep only the outlines this plate's own marks point at.

    Where twins are *both* marked in the view - B26 labels F46 and F59 across the
    same plan - declining to choose leaves each claiming all of them, and the
    qty-2 plate ends up with four instances. Each outline is therefore given to
    the nearest mark rather than to every part of that size. The mark-to-outline
    offset is one drawing convention, so it is solved once over all the twins
    together and then applied.

    Returns None when there is nothing to decide, and the caller keeps what it
    had.
    """
    if not p_rects or plan_bbox is None:
        return None
    family = [q for q in assembly.parts
              if q.part_type == "PLATE" and (q is part or _same_size(part, q))]
    if len(family) < 2:
        return None
    marks: list[tuple[str, float]] = []
    for q in family:
        for cx in _marks_in(texts, q.part_mark, plan_bbox, pad_x=600.0):
            marks.append((q.part_mark, cx))
    if not marks or len({m for m, _ in marks}) < 2:
        return None

    centres = [((r.x0 + r.x1) / 2.0, r) for r in p_rects]
    offs = []
    for c, _r in centres:
        near = min(marks, key=lambda m: abs(m[1] - c))
        offs.append(c - near[1])
    offs.sort()
    offset = offs[len(offs) // 2]

    mine = []
    for c, r in centres:
        owner = min(marks, key=lambda m: abs((m[1] + offset) - c))
        if owner[0] == part.part_mark:
            mine.append(r)
    return mine
