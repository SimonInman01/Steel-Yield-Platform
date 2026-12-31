"""A lattice-tower part sheet, as ELTEL draw one.

This is a different kind of drawing from the Tekla member sheets the rest of the
reader was built for. There is no schedule table and no single member: the sheet
*is* the part list, fifty-odd pieces each drawn as its own strip with its own
dimension chain, labelled ``N x Poz. nnnn`` with its section beneath. Note 1
sends the reader to assembly drawing 10008156 for where the pieces go, so this
sheet states what to make and not where it sits - and the model says so rather
than placing anything it was not told.

Everything here is read from what the sheet prints. The section and length come
from the part label, the hole diameters from the callouts, the hole stations
from the dimension chain, and each chain is required to close on the length its
own label states before any of it is used. A part whose chain does not close
keeps its profile and loses its holes, with the reason recorded - half a hole
pattern is worse than none, because the half looks finished.
"""

from __future__ import annotations

import re

from .fabrication_schema import (Assembly, Bend, Contour, CornerCut, Hole, Notch,
                                 ManufacturingFeatures, MaterialDef,
                                 Part, ProfileDef, SourceEvidence)
from .mark_rules import MarkConvention, find_marks, validate
from .vector_chains import build_chain, find_ticks, implied
from .vector_glyphs import find_glyphs, read_run, runs

#: The label reads ``(N x) , L100*7..7528`` or ``(N x) , BL10*330-429``.
ANGLE = re.compile(r"(?<!B)L\s*(\d+)\s+(\d+)\s+(\d+)(?:\s|$)")
PLATE = re.compile(r"B\s*L\s*(\d+)\s+(\d+)\s+(\d+)")
QTY = re.compile(r"\((\d+)\s*x")

#: How far a callout's leader may sit from the tick it points at.
LEADER_TOL = 2.0

#: A callout belongs to the chain below it, within this many points.
CALLOUT_REACH = 70.0


def _strings(page):
    from .vector_glyphs import VectorGlyphBook
    book = VectorGlyphBook.load("eltel_pl")
    out = []
    for run in runs(find_glyphs(page)):
        text, _missing = read_run(run, book)
        out.append((run, text))
    return out


def _text_lines(strings, tol: float = 9.0):
    """The sheet's strings gathered into the lines they were set on.

    Clustered on y rather than bucketed: the characters of one label do not
    share a baseline exactly - on "4 x Poz. 1551" the 4 sits at 245.4, the P at
    246.1 and the o and z at 251.9 - so a fixed bucket cuts a label in half.
    """
    lanes: list[dict] = []
    for run, text in sorted(strings, key=lambda p: p[0][0].y0):
        y = run[0].y0
        for lane in lanes:
            if abs(lane["y"] - y) <= tol:
                lane["items"].append((run[0].x0, text))
                break
        else:
            lanes.append({"y": y, "items": [(run[0].x0, text)]})
    return [(lane["y"], sorted(lane["items"])) for lane in lanes]


def part_labels(strings) -> list[dict]:
    """Every part label on the sheet, with the section it names.

    The sheet writes these two ways and both are read here. A member carries its
    section beside the mark - ``(2x), L200*20..9020`` - while a plate detail puts
    the mark on one line and the designation on the next:

        4 x Poz. 1551
        BL20*180-209

    Labels are gathered around the ``x`` of the quantity rather than by
    clustering whole lines: several labels sit side by side at the same height,
    and a line-based grouping merges them and loses most of the sheet.
    """
    found: list[dict] = []
    for run, text in strings:
        if text != "x":
            continue
        y, x0 = run[0].y0, run[0].x0
        # The characters of one label do not share a baseline exactly - on
        # "4 x Poz. 1551" the 4 sits at 245.4, the P at 246.1 and the x at
        # 251.9, a spread of six and a half points. A tighter window cut every
        # plate label in half and left the plates out of the part list.
        beside = sorted((r[0].x0, t) for r, t in strings
                        if abs(r[0].y0 - y) < 8.5 and -60 < r[0].x0 - x0 < 170)
        joined = " ".join(t for _x, t in beside if t)
        qty = QTY.search(joined) or re.search(r"(\d+)\s+x", joined)
        if not qty:
            continue
        poz = re.search(r"z\s+(\d{3,4})", joined)

        text_all, plate, angle = joined, PLATE.search(joined), ANGLE.search(joined)
        if not (plate or angle):
            # A plate detail: the designation is on the next line down, under
            # the mark. Kept to a narrow column so a neighbouring plate's
            # designation cannot be picked up instead.
            below = sorted((r[0].y0, r[0].x0, t) for r, t in strings
                           if t and 6 <= r[0].y0 - y < 48 and abs(r[0].x0 - x0) < 130)
            if below:
                # The designation is the line with the most characters on it,
                # not the first line encountered. Taking the first, a stray
                # dimension sitting a little above set the datum and the band
                # then cut the designation in half: on 00007663 a "40" at
                # y=1370 pushed the B of BL6*62-130 out of reach, and the plate
                # was read as an impossible angle with a 6 mm leg 62 mm thick.
                #
                # The band has to allow for oblique text too. Characters of one
                # designation do not share a baseline - here the B sits 4.4 pt
                # below the figures it comes in front of.
                lines: list[list] = []
                for yy, xx, t in below:
                    for ln in lines:
                        if abs(ln[0][0] - yy) <= 7.0:
                            ln.append((yy, xx, t))
                            break
                    else:
                        lines.append([(yy, xx, t)])
                pick = max(lines, key=lambda ln: sum(len(t) for _y, _x, t in ln))
                # Left to right, not top to bottom: sorting on y puts the B of
                # BL after the figures it belongs in front of.
                cand = " ".join(t for _y, _x, t in sorted(
                    pick, key=lambda r: r[1]))
                plate, angle = PLATE.search(cand), ANGLE.search(cand)
                if plate or angle:
                    text_all = f"{joined} / {cand}"

        rec = {"qty": int(qty.group(1)), "y": y, "x0": x0, "raw": text_all,
               "poz": poz.group(1) if poz else None,
               "ink": (min(bx for bx, _t in beside), y - 2.0,
                       max(bx for bx, _t in beside) + 40.0, y + 34.0)}
        if plate:
            t, w, length = (int(g) for g in plate.groups())
            rec.update(kind="PLATE", thickness=t, width=w, length=length,
                       designation=f"BL{t}*{w}-{length}")
        elif angle:
            leg, t, length = (int(g) for g in angle.groups())
            rec.update(kind="ANGLE", leg=leg, thickness=t, length=length,
                       designation=f"L{leg}*{t}..{length}")
        else:
            continue
        found.append(rec)
    return found


#: How far left of a part label its own assembly balloon may sit, and how far
#: off its baseline. Measured on 00007662: the balloon sits immediately left of
#: the quantity, on the same line.
BALLOON_LEFT, BALLOON_LANE = 210.0, 20.0


def marks_on(strings, issuer: str = "eltel_pl"):
    """Every assembly and part mark on the sheet, by the stated convention.

    Returns ``(marks, check)``. The check is not decoration: nothing may be
    renamed from a convention that does not hold on the sheet it is applied to.
    """
    conv = MarkConvention.load(issuer)
    if conv is None:
        return [], None
    runs = [(t, min(g.x0 for g in r), min(g.y0 for g in r),
             max(g.x1 for g in r), max(g.y1 for g in r))
            for r, t in strings if t]
    marks = find_marks(runs, conv)
    return marks, validate(marks, conv)


def assembly_for(rec, marks) -> str | None:
    """The ballooned assembly mark a part label belongs to.

    The balloon sits immediately left of the quantity and on its line - "552"
    then "(2x". Nearest wins, and only within reach: a label with no balloon
    beside it gets none rather than the nearest one somewhere else on the sheet.
    """
    y, x0 = rec["y"], rec["x0"]
    near = [m for m in marks if m["kind"] == "ASSEMBLY"
            and abs((m["ink"][1] + m["ink"][3]) / 2 - y) <= BALLOON_LANE
            and 0 < x0 - m["ink"][0] < BALLOON_LEFT]
    if not near:
        return None
    return min(near, key=lambda m: x0 - m["ink"][0])["mark"]


def chains_on(page, strings) -> list:
    """Every dimension chain on the sheet, each already checked against itself."""
    paths = page.get_drawings()
    values = [((r[0].x0 + r[-1].x1) / 2, (r[0].y0 + r[0].y1) / 2, t)
              for r, t in strings if t]
    seen, out = set(), []
    for p in paths:
        rect = p["rect"]
        # The short bracing angles are dimensioned in about 70 points - their
        # detailing is sparse because their holes are in one leg. A wider floor
        # simply loses them.
        if rect.height >= 1.2 or rect.width <= 40:
            continue
        key = (round(rect.y0, 1), round(rect.x0), round(rect.x1))
        if key in seen:
            continue
        seen.add(key)
        ticks = find_ticks(paths, rect.y0, rect.x0, rect.x1)
        # Three ticks is two segments, which is the shortest chain that can
        # close on anything. The short bracing angles are detailed sparsely -
        # confirmed by the fabricator, because their holes are in one leg - so
        # a high threshold simply loses them.
        if len(ticks) < 3:
            continue
        chain = build_chain(ticks, values, rect.y0)
        if chain.mm_per_pt:
            out.append((rect, ticks, chain))
    return out


def holes_on(page, strings, rect, ticks, chain) -> tuple[list[dict], list[str]]:
    """The holes a chain carries, from the callouts that point at its ticks.

    A callout names a diameter and its leader says which tick it belongs to;
    the chain says how far along the member that tick is. Two callouts claiming
    one tick is not resolved by choosing - both are dropped and reported, the
    same rule the chain itself follows.
    """
    paths = page.get_drawings()
    calls = [((r[0].x0 + r[0].x1) / 2, max(g.y1 for g in r), t)
             for r, t in strings
             if t and t.startswith("Ø") and t[1:].isdigit()
             and rect.x0 <= (r[0].x0 + r[0].x1) / 2 <= rect.x1
             and rect.y0 - CALLOUT_REACH < max(g.y1 for g in r) < rect.y0]
    leaders = [(p["rect"].x0 + p["rect"].x1) / 2 for p in paths
               if p["rect"].width < 1.2 and p["rect"].height > 12
               and p["rect"].y0 < rect.y0 < p["rect"].y1 + 2]

    station, at = 0, {ticks[0]: 0}
    for seg, tick in zip(chain.segments, ticks[1:]):
        station += seg.value if seg.value is not None else 0
        at[tick] = station

    claimed: dict[float, list[str]] = {}
    for cx, _cy, text in calls:
        near = [v for v in leaders if abs(v - cx) < 6.0]
        if not near:
            continue
        lead = min(near, key=lambda v: abs(v - cx))
        tick = min(ticks, key=lambda t: abs(t - lead))
        if abs(tick - lead) <= LEADER_TOL:
            claimed.setdefault(tick, []).append(text)

    holes, notes = [], []
    for tick, found in sorted(claimed.items()):
        if len(found) > 1:
            notes.append(f"HOLE_CALLOUTS_SHARE_A_POINT at station {at[tick]}: "
                         f"{', '.join(found)} - none placed")
            continue
        holes.append({"x_mm": float(at[tick]),
                      "diameter_mm": float(found[0][1:])})
    return holes, notes


#: Clearance between pieces when the part list is laid out to be looked at.
RACK_GAP_MM = 150.0


def lay_out(assembly) -> None:
    """Place every piece on a nominal rack so the part list can be seen.

    This sheet is a part list. Note 1 puts the erection positions on drawing
    10008156, so there is no real position to write and the honest coordinate
    for every piece is "unknown". The writer takes that literally and correctly:
    an instance left at the origin gets no solid, because on an assembly the
    origin is the baseplate and steel drawn there would sit through the base
    detail.

    That rule is right for an assembly and wrong for a part list, where the
    reader wants to see and measure the pieces rather than find them in space.
    So each piece is laid parallel along X from a common datum and stacked
    across Y - a rack, the way a part list is read.

    The layout is presentation and is labelled as such on every instance. It is
    not an erection position and must never be mistaken for one, which is why
    it is written here in the open and not quietly inside the writer.
    """
    y = 0.0
    for part in sorted(assembly.parts,
                       key=lambda p: -(p.manufacturing_length_mm or 0)):
        leg = (part.profile.depth_mm if part.profile else 0) or 100.0
        placements, notes = [], []
        for _n in range(len(part.instance_placements) or 1):
            y += leg + RACK_GAP_MM
            placements.append((0.0, y, 0.0))
            notes.append("nominal rack position for viewing - the erection "
                         "position is on assembly drawing 10008156")
        part.instance_placements = placements
        part.instance_notes = notes
        part.placement_xyz = placements[0]
        part.placement_status = "LAID_OUT_FOR_VIEWING_NOT_ERECTION"


#: A hole centre must sit on a tick of its own chain. The two are independent -
#: the tick comes from the dimension line, the circle from the part outline - so
#: agreement between them is a real check. Measured on 00007662 they agreed to
#: a hundredth of a point.
HOLE_ON_TICK_TOL = 0.5


#: A hole centre must clear the edge of the leg by at least this much of its
#: own radius. A gauge of nought puts the hole on the heel, which is not a hole.
EDGE_CLEAR = 1.4


def contour_levels(paths, rect, reach: float = 130.0) -> list[tuple[float, float]]:
    """The horizontal ink above a chain, gathered into levels by how much there is.

    A strip is a broken view, so its outline is drawn in segments and not as one
    long stroke. Asking for a single line 300 points wide found none of them and
    settled on the hole centreline instead, which put every gauge at nought.
    Summing the ink at each level finds the contour however many pieces it is
    drawn in.
    """
    ink: dict[float, float] = {}
    for p in paths:
        r = p["rect"]
        if r.height >= 1.2 or r.width < 4:
            continue
        if not (rect.y0 - reach < r.y0 < rect.y0 - 4):
            continue
        if r.x1 < rect.x0 - 10 or r.x0 > rect.x1 + 10:
            continue
        key = next((k for k in ink if abs(k - r.y0) <= 0.6), round(r.y0, 2))
        ink[key] = ink.get(key, 0.0) + r.width
    return sorted(ink.items(), key=lambda kv: -kv[1])


# Telling an assembly mark from a part mark is not yet done here, and is left
# undone rather than guessed. The fabricator's own words: the three-digit /
# four-digit split is a trend their drawing office follows and not a rule to
# rely on, so it has to be derived from the sheet and validated. The obvious
# evidence is the balloon - an assembly mark is drawn in a rounded oval and a
# part mark in a rectangular box - but the outline is not recoverable as one
# enclosing path, and a first attempt keyed on nearby numerals instead reported
# dimension values as the children of assemblies. A classifier that wrong is
# worse than none, because it would put real parts inside assemblies that do
# not contain them.
#
# What is known and recorded on the sheet: 576 is split into 1556 and 1558, and
# 578 stands alone.


#: Which marks a reviewer has said are assemblies, and what they hold.
#:
#: This is an answer, not a reading, and it is kept here in the open so it can
#: never be mistaken for one. The sheet does carry the evidence - an assembly
#: mark is set in a rounded balloon and a part mark in a rectangular box, both
#: at a larger size than the body text - but that classifier is not written yet,
#: and a wrong one is worse than none because it puts real parts inside
#: assemblies that do not contain them.
#:
#: The parent keeps the material its own label names. On 576 that is the main
#: plate, BL10*330-429, which the sheet prints under the mark itself.
CONFIRMED_COMPOSITION: dict[str, tuple[str, ...]] = {
    "576": ("1556", "1558"),
}


def apply_composition(assembly, report) -> None:
    """Nest the children a reviewer has named under their parent.

    Only marks that are actually on the sheet are nested, and a named child
    that is not there is reported rather than passed over - a composition that
    half applies is the kind of thing that looks finished.
    """
    have = {p.part_mark: p for p in assembly.parts}
    for parent, children in CONFIRMED_COMPOSITION.items():
        if parent not in have:
            continue
        for mark in children:
            child = have.get(mark)
            if child is None:
                report["refused"].append(
                    f"{parent} is said to hold {mark}, which is not on this sheet")
                continue
            child.parent_mark = parent
        have[parent].validation_messages.append(
            f"ASSEMBLY_COMPOSITION_CONFIRMED_BY_REVIEWER: {parent} holds "
            f"{', '.join(children)} besides the material its own label names")


def _reach_for(leg_mm: float, scale: float, floor: float = 130.0) -> float:
    """How far above a chain its own part can extend, on the page.

    A fixed number of points assumes one scale. The plate details are drawn at
    1:5, so a 200 mm plate is 113 points deep and its top edge sits further
    above the chain than any 1:15 strip - 578's edge was beyond 130 points and
    the search stopped short, settling on the hole centreline instead and
    finding no heel at all.
    """
    if not scale:
        return floor
    return max(floor, leg_mm / scale * 1.6 + 60.0)


def heel_of(paths, rect, circles, leg_mm: float, scale: float,
            reach: float | None = None) -> float | None:
    """The angle's heel - what a backmark is measured from - chosen by test.

    Confirmed by the fabricator: on mark 552 the backmarks are 70 and 70, so 70
    and 140 from the heel. The heel cannot simply be the topmost stroke: on some
    strips that is a dimension line starting clear of the steel, which put every
    gauge 8 mm out, and on a broken view the contour is in segments and the
    search settled on the hole centreline instead.

    So the candidates are the levels carrying real horizontal ink, and the heel
    is the one that leaves every hole inside the leg with a genuine edge
    distance. A gauge of nought says the datum is wrong, not that a hole is
    centred on the heel.
    """
    reach = reach if reach is not None else _reach_for(leg_mm, scale)
    holes = [c for c in circles if rect.x0 - 4 <= c.cx <= rect.x1 + 4
             and rect.y0 - reach < c.cy < rect.y0]
    if not holes or not scale:
        return None
    best = None
    for level, _ink in contour_levels(paths, rect, reach):
        inside = [c for c in holes
                  if level - 0.5 <= c.cy <= level + leg_mm / scale + 0.5]
        if not inside:
            continue
        ok = all(EDGE_CLEAR * c.r <= (c.cy - level) <= leg_mm / scale - EDGE_CLEAR * c.r
                 for c in inside)
        if ok and (best is None or len(inside) > best[1]):
            best = (level, len(inside))
    return best[0] if best else None


def holes_from_circles(circles, paths, rect, ticks, chain, leg_mm: float):
    """Holes taken from the drawn circles, placed by the chain that checks them.

    The circle gives both coordinates and the diameter at once, which the
    callouts cannot: a callout names a size and points at a station, but says
    nothing about how far across the leg the hole sits. So the geometry places
    the hole and the printed chain audits it - a circle whose centre does not
    land on a tick of the chain is not a hole this chain describes, and is left
    out rather than snapped to the nearest one.
    """
    scale = chain.mm_per_pt
    reach = _reach_for(leg_mm, scale) if scale else 130.0
    heel = heel_of(paths, rect, circles, leg_mm, scale, reach)
    if scale is None or heel is None:
        return [], ["NO_HEEL_FOUND: gauge cannot be measured"]

    # An unread segment counted as zero shifts every station after it. On Poz
    # 557 the leading segment went unread and the whole part came out 35 mm
    # short, with the first hole sitting at station 0 - hard against the end of
    # the member with no edge distance, which is what gave it away. The chain
    # closes on the part length only when the implied values are included, so
    # closure is what licenses using them.
    station, at, blind = 0, {ticks[0]: 0}, False
    for i, (seg, tick) in enumerate(zip(chain.segments, ticks[1:])):
        if seg.value is not None:
            station += seg.value
        else:
            guess = implied(chain, i)
            if guess is None:
                blind = True
                break
            station += guess
        at[tick] = station

    out, notes, off = [], [], 0
    if blind:
        return [], ["CHAIN_HAS_AN_UNMEASURABLE_GAP: stations after it would be "
                    "wrong by the size of the gap - no holes placed"]
    for c in circles:
        if not (rect.x0 - 4 <= c.cx <= rect.x1 + 4):
            continue
        if not (rect.y0 - reach < c.cy < rect.y0):
            continue
        gauge = (c.cy - heel) * scale
        if not (0.0 < gauge < leg_mm + 2.0):
            continue                       # not inside this leg
        tick = min(ticks, key=lambda t: abs(t - c.cx))
        if abs(c.cx - tick) > HOLE_ON_TICK_TOL:
            off += 1
            continue
        # A hole hard against either end has no edge distance and is not a
        # hole; it is a station that has drifted.
        end = max(at.values())
        if at[tick] < EDGE_CLEAR * c.r * scale or at[tick] > end - EDGE_CLEAR * c.r * scale:
            notes.append(f"HOLE_AT_THE_VERY_END: station {at[tick]:g} leaves no "
                         f"edge distance - not placed")
            continue
        out.append({"x_mm": float(at[tick]), "y_mm": round(gauge, 1),
                    "diameter_mm": round(c.r * scale * 2),
                    # Where the circle is drawn, so a reviewer can be shown the
                    # ink this hole was read from and not just the number.
                    "ink": (c.cx - c.r, c.cy - c.r, c.cx + c.r, c.cy + c.r)})
    if off:
        notes.append(f"CIRCLES_OFF_THE_CHAIN: {off} circles inside the leg do not "
                     f"sit on a tick of its chain - not placed")
    return out, notes


#: The plate details are drawn at the second scale in the title block.
PLATE_SCALE_MM_PER_PT = 5.0 / 2.835


def plate_details(page, circles):
    """Each plate detail: its outline, and the holes drawn inside it.

    A plate detail states everything needed and states it in one place - the
    closed outline is the finished shape including any corner chamfer, and the
    circles inside it are the holes. Both are exact vector geometry, so the
    plate needs no chain at all.

    Checked against the fabricator's own figures for plate 1551: three holes,
    two at 26 and one at 22, at 40/140, 77/81 and 163/30 from the long side and
    the base. Read this way they come out at 40.0/140.0, 77.3/80.9 and
    163.0/30.3 - and the outline at 208.5 x 179.6 against a designation of
    BL20*180-209.

    The datum is the outline's own bottom-left corner, with the gauge measured
    up from the base, which is how the sheet dimensions them.
    """
    sc = PLATE_SCALE_MM_PER_PT
    out = []
    for path in page.get_drawings():
        r = path["rect"]
        if not (20 < r.width < 400 and 20 < r.height < 400):
            continue
        pts = path_corners(path)
        if len(pts) < 4:
            continue
        inside = [c for c in circles
                  if r.x0 - 1 <= c.cx <= r.x1 + 1 and r.y0 - 1 <= c.cy <= r.y1 + 1]
        # Deduplicate the polygon: an exported outline repeats each vertex where
        # two segments meet, which doubles every corner of the contour.
        corners, seen = [], set()
        for x, y in pts:
            key = (round(x, 2), round(y, 2))
            if key in seen:
                continue
            seen.add(key)
            corners.append(((x - r.x0) * sc, (r.y1 - y) * sc))
        holes = [{"x_mm": round((c.cx - r.x0) * sc, 1),
                  "y_mm": round((r.y1 - c.cy) * sc, 1),
                  "diameter_mm": round(c.r * sc * 2),
                  "ink": (c.cx - c.r, c.cy - c.r, c.cx + c.r, c.cy + c.r)}
                 for c in inside]
        out.append({"x0": r.x0, "y0": r.y0, "x1": r.x1, "y1": r.y1,
                    "ink": (r.x0, r.y0, r.x1, r.y1),
                    "width_mm": round(r.width * sc, 1),
                    "height_mm": round(r.height * sc, 1),
                    "corners": corners, "holes": holes})
    return out


def path_corners(path) -> list[tuple[float, float]]:
    """Every corner of a drawn path, whatever primitive it was drawn with.

    A CAD export does not draw one kind of thing. A contour comes back as a
    run of ``Point`` from line segments, or as a single ``Rect``, or as a
    ``Quad`` - and a Quad is what this issuer uses for a plate's outer
    outline. Collecting only Points, three of the four main plates on 00007662
    yielded no corners at all and were skipped as if nothing were drawn there,
    which is why 576, 577 and 578 were reported as having no detail while
    their outlines sat plainly on the sheet at exactly their stated size.
    """
    out: list[tuple[float, float]] = []
    for item in path["items"]:
        for q in item[1:]:
            if hasattr(q, "x"):                       # Point
                out.append((q.x, q.y))
            elif hasattr(q, "ul"):                    # Quad
                out.extend((c.x, c.y) for c in (q.ul, q.ur, q.lr, q.ll))
            elif hasattr(q, "x0"):                    # Rect
                out.extend([(q.x0, q.y0), (q.x1, q.y0),
                            (q.x1, q.y1), (q.x0, q.y1)])
    return out


def outline_in(page, circles, region, sc: float = PLATE_SCALE_MM_PER_PT):
    """The plate outline a reviewer has pointed at, read from that region.

    A shortlist can only offer what :func:`plate_details` found, and a plate is
    asked about precisely because it found nothing. So a reviewer draws a box
    round the detail and the outline is read from inside it - same extraction,
    told where to look.

    The largest closed path inside the box is the outline; smaller paths inside
    it are hatching, dimension arrows and the figures. Circles inside it are the
    holes. Nothing is scaled to fit a designation: if what is in the box is not
    the size the label states, the caller is told, because a reviewer pointing
    at the wrong thing must not be silently accommodated.
    """
    x0, y0, x1, y1 = region
    best = None
    for path in page.get_drawings():
        r = path["rect"]
        if not (x0 - 2 <= r.x0 and r.x1 <= x1 + 2
                and y0 - 2 <= r.y0 and r.y1 <= y1 + 2):
            continue
        if r.width < 8 or r.height < 8:
            continue
        pts = path_corners(path)
        if len(pts) < 4:
            continue
        area = r.width * r.height
        if best is None or area > best[0]:
            best = (area, r, pts)
    if best is None:
        return None

    _a, r, pts = best
    corners, seen = [], set()
    for x, y in pts:
        key = (round(x, 2), round(y, 2))
        if key in seen:
            continue
        seen.add(key)
        corners.append(((x - r.x0) * sc, (r.y1 - y) * sc))
    inside = [c for c in circles
              if r.x0 - 1 <= c.cx <= r.x1 + 1 and r.y0 - 1 <= c.cy <= r.y1 + 1]
    return {"x0": r.x0, "y0": r.y0, "x1": r.x1, "y1": r.y1,
            "ink": (r.x0, r.y0, r.x1, r.y1),
            "width_mm": round(r.width * sc, 1),
            "height_mm": round(r.height * sc, 1),
            "corners": corners,
            "holes": [{"x_mm": round((c.cx - r.x0) * sc, 1),
                       "y_mm": round((r.y1 - c.cy) * sc, 1),
                       "diameter_mm": round(c.r * sc * 2),
                       "ink": (c.cx - c.r, c.cy - c.r, c.cx + c.r, c.cy + c.r)}
                      for c in inside]}


def _area(corners) -> float:
    """The polygon's own area, by the shoelace formula.

    What the plate actually is, not what its bounding box would be. On a
    chamfered plate the difference is the corner, and the difference is the
    point - a bounding box overstates the material and the nett weight with it.
    """
    n = len(corners)
    if n < 3:
        return 0.0
    total = 0.0
    for i in range(n):
        x0, y0 = corners[i]
        x1, y1 = corners[(i + 1) % n]
        total += x0 * y1 - x1 * y0
    return abs(total) / 2.0


ANGLE_EDGE_TOL_PT = 1.2
ANGLE_END_TOL_PT = 2.0


def _angle_edges(paths, x0, x1, y_top, y_bot):
    """Contour strokes lying on the leg view's own boundary."""
    out = []
    for pa in paths:
        for it in pa["items"]:
            if it[0] != "l":
                continue
            a, b = it[1], it[2]
            if not all(x0 - 6 <= v.x <= x1 + 6 for v in (a, b)):
                continue
            if not all(y_top - ANGLE_EDGE_TOL_PT <= v.y <= y_bot + ANGLE_EDGE_TOL_PT
                       for v in (a, b)):
                continue
            if abs(a.x - b.x) < 0.3 and abs(a.y - b.y) < 0.3:
                continue
            out.append(((a.x, a.y), (b.x, b.y)))
    return out


def _drawn_leg_band(paths, x0, x1, heel, leg_mm, scale, reach_pt=4.0):
    """The leg view's own two long edges, found rather than computed.

    ``heel`` is the heel *line* - the fold where the two legs meet, which is
    what a gauge is measured from. It is not the edge of the drawn leg: the
    back of the angle lies one leg thickness outside it. So ``heel`` plus a
    leg overshoots the toe by that thickness, and on mark 555 that put the
    band 1.33 pt out of place - enough that the 20 x 20 clip's upper endpoint,
    sitting on the drawn back edge, fell outside the band and the whole end
    was refused as unreadable.

    Seven millimetres on an L100*7, and the sheet draws it. So the band is
    taken from the drawing: the two long horizontals a leg apart that the
    contour is made of, which is the same test ``second_leg_view`` uses to
    find a view in the first place. Falls back to the computed band when the
    edges are not both drawn, which is the case the old code always assumed.
    """
    want = leg_mm / scale if scale else 0.0
    if not want:
        return heel, heel + want
    lo, hi = heel - want - reach_pt, heel + want + reach_pt
    rows: dict[float, float] = {}
    for pa in paths:
        r = pa["rect"]
        if r.height >= 1.2 or r.width < (x1 - x0) * 0.2:
            continue
        if not (lo <= r.y0 <= hi) or r.x1 < x0 - 6 or r.x0 > x1 + 6:
            continue
        key = next((q for q in rows if abs(q - r.y0) <= 0.6), round(r.y0, 2))
        rows[key] = rows.get(key, 0.0) + r.width
    best = None
    ys = sorted(rows)
    for i, a in enumerate(ys):
        for b in ys[i + 1:]:
            if abs((b - a) - want) > 1.0:
                continue
            # Prefer the pair that is drawn the longest, and among equals the
            # one nearest where the heel says the leg is.
            weight = (min(rows[a], rows[b]), -abs(a - heel))
            if best is None or weight > best[0]:
                best = (weight, a, b)
    if best is None:
        return heel, heel + want
    return best[1], best[2]


def _angle_end(segs, x_end, y_top, y_bot, scale):
    """Is this end of the leg square, or clipped - and by how much?

    A square end is one vertical the full depth of the leg. A clipped one is a
    short vertical with a diagonal running back to the long edge, and that
    diagonal's two legs are the cut: on mark 560 they measure 19.9 x 19.9 mm
    against a printed 20.
    """
    near = [s for s in segs
            if min(abs(s[0][0] - x_end), abs(s[1][0] - x_end)) <= ANGLE_END_TOL_PT]
    verts = [s for s in near if abs(s[0][0] - s[1][0]) < 0.3]
    diags = [s for s in near
             if abs(s[0][0] - s[1][0]) > 0.3 and abs(s[0][1] - s[1][1]) > 0.3]
    leg_pt = y_bot - y_top
    full = [v for v in verts if abs(abs(v[0][1] - v[1][1]) - leg_pt) <= 1.5]
    if full and not diags:
        return {"kind": "SQUARE", "cuts": []}
    cuts = []
    for d in diags:
        # A clip joins a long edge to the end of the leg. A dimension arrowhead
        # is also a short diagonal sitting in the same place, and on the second
        # leg view of mark 560 three of them were being read as cuts of 16x4,
        # 9x7 and 9x2 mm in place of the one real 50 x 50. Requiring the stroke
        # to actually land on an edge at one end and on the end line at the
        # other is what separates them.
        # One end of the stroke on a long edge and the *other* on the end line.
        # Testing the two independently let a single endpoint satisfy both, and
        # a balloon leader touching the corner then read as a 10 x 40 mm cut on
        # a 65 mm leg.
        def on_edge(v):
            return abs(v[1] - y_top) <= 1.0 or abs(v[1] - y_bot) <= 1.0

        def on_end(v):
            return abs(v[0] - x_end) <= ANGLE_END_TOL_PT

        a, b = d
        if not ((on_edge(a) and on_end(b)) or (on_edge(b) and on_end(a))):
            continue
        ys = [d[0][1], d[1][1]]
        cuts.append({
            "corner": "HEEL" if min(ys) - y_top < y_bot - max(ys) else "TOE",
            "along_mm": round(abs(d[0][0] - d[1][0]) * scale, 1),
            "across_mm": round(abs(d[0][1] - d[1][1]) * scale, 1),
        })
    return {"kind": "CLIPPED" if cuts else "UNREAD", "cuts": cuts}


class _Span:
    """Just the x-range angle_outline needs, for a view found without a chain."""

    __slots__ = ("x0", "x1")

    def __init__(self, x0: float, x1: float) -> None:
        self.x0 = x0
        self.x1 = x1


def second_leg_view(paths, label_ink, leg_mm: float, scale: float,
                    reach_pt: float = 140.0, tol_mm: float = 3.0):
    """The other leg of an angle, drawn under its part label.

    An angle is detailed twice, one view per leg, and only the view carrying the
    holes has a dimension chain to find it by. The other is found by the label
    instead - it is drawn directly beneath it - and is confirmed the same way
    the first is: two long parallels exactly a leg apart. On mark 560 that view
    holds a 50 x 50 clip, which is larger than anything on the leg that does
    have a chain.

    Returns ``(y_top, y_bottom, x0, x1)`` or None.
    """
    if not (label_ink and scale and leg_mm):
        return None
    lx0, _ly0, lx1, ly1 = label_ink
    rows: dict[float, list] = {}
    for pa in paths:
        r = pa["rect"]
        if r.height >= 1.2 or r.width < 30:
            continue
        if not (ly1 - 4 < r.y0 < ly1 + reach_pt):
            continue
        if r.x1 < lx0 - 240 or r.x0 > lx1 + 240:
            continue
        key = next((q for q in rows if abs(q - r.y0) <= 0.6), round(r.y0, 2))
        slot = rows.setdefault(key, [0.0, 1e9, -1e9])
        slot[0] += r.width
        slot[1] = min(slot[1], r.x0)
        slot[2] = max(slot[2], r.x1)
    best = None
    ys = sorted(rows)
    for i, a in enumerate(ys):
        for b in ys[i + 1:]:
            if abs((b - a) * scale - leg_mm) > tol_mm:
                continue
            weight = min(rows[a][0], rows[b][0])
            if best is None or weight > best[0]:
                best = (weight, a, b)
    if best is None:
        return None
    _w, y_top, y_bot = best
    return (y_top, y_bot,
            min(rows[y_top][1], rows[y_bot][1]),
            max(rows[y_top][2], rows[y_bot][2]))


def angle_outline(paths, rect, heel: float, leg_mm: float, scale: float,
                  length_mm: float):
    """The drawn outline of the leg a chain dimensions, with its corner cuts.

    The angles are detailed on these sheets exactly as the plates are, and were
    being read for their holes alone - so every clipped corner on them went
    unrecorded. The leg view gives the ends; it cannot give the length, because
    the view is broken, so the scheduled length sets the long dimension and only
    the end profiles come from the geometry.

    Returns ``(corners, cuts)`` in the part frame: x along the member from the
    start, y across the leg from the heel.
    """
    if not (scale and leg_mm and length_mm):
        return [], []
    # The band the strokes are searched in is the one the sheet draws, not the
    # one the heel line implies - they differ by the leg thickness, and that
    # was enough to lose mark 555's clip entirely.
    y_top, y_bot = _drawn_leg_band(paths, rect.x0, rect.x1, heel, leg_mm, scale)
    heel = y_top
    segs = _angle_edges(paths, rect.x0, rect.x1, heel, y_bot)
    if not segs:
        return [], []
    # The ends are the chain's own tick span. Nothing drawn can be used for
    # this: the view is broken, so no stroke runs the length of the part - the
    # longest horizontal on the drilled leg is the hole centreline, and at the
    # edge levels a dimension line reaches past the steel into the balloon
    # beside it. Taking either walked the end off the part and read an
    # arrowhead as a cut. The chain closes on the part, so its span is the part,
    # and the second leg view is drawn directly beneath the first at the same
    # stations.
    x_lo, x_hi = sorted((rect.x0, rect.x1))
    ends = {
        "START": _angle_end(segs, x_lo, heel, y_bot, scale),
        "FINISH": _angle_end(segs, x_hi, heel, y_bot, scale),
    }
    # An end the strokes do not describe is not a square end. Letting UNREAD
    # fall through to the default corner draws a right angle the drawing never
    # showed, and a plain rectangle is indistinguishable from a real one - so
    # the outline is refused instead and the end is named in the report.
    unread = [e for e, s in ends.items() if s["kind"] == "UNREAD"]
    if unread:
        return [], [{"end": e, "corner": "UNREAD", "along_mm": 0.0,
                     "across_mm": 0.0} for e in unread]

    cuts = []
    for end, shape in ends.items():
        for c in shape["cuts"]:
            cuts.append({"end": end, **c})

    def clip(end, corner):
        for c in cuts:
            if c["end"] == end and c["corner"] == corner:
                return c
        return None

    # Walked heel edge first, then up the finish end, back along the toe.
    corners = []
    c = clip("START", "HEEL")
    corners.append((c["along_mm"], 0.0) if c else (0.0, 0.0))
    c = clip("FINISH", "HEEL")
    if c:
        corners += [(length_mm - c["along_mm"], 0.0), (length_mm, c["across_mm"])]
    else:
        corners.append((length_mm, 0.0))
    c = clip("FINISH", "TOE")
    if c:
        corners += [(length_mm, leg_mm - c["across_mm"]),
                    (length_mm - c["along_mm"], leg_mm)]
    else:
        corners.append((length_mm, leg_mm))
    c = clip("START", "TOE")
    if c:
        corners += [(c["along_mm"], leg_mm), (0.0, leg_mm - c["across_mm"])]
    else:
        corners.append((0.0, leg_mm))
    c = clip("START", "HEEL")
    if c:
        corners.append((0.0, c["across_mm"]))
    return [(round(a, 1), round(b, 1)) for a, b in corners], cuts


def _turned(d: dict) -> dict:
    """The same detail seen with the part lying along its own length.

    A detail is drawn whichever way round it fits on the sheet. 319 is a
    400 x 601 plate drawn 600.6 wide by 399.9 tall; 1302 is 145 x 104 drawn
    104.2 by 144.7. Matched on the drawn figures alone neither is found, and
    both were reported to the reviewer as "no detail drawn for this plate" -
    nine corners and seventeen holes sitting plainly on the sheet.

    Turned a quarter, not flipped. A mirrored plate is a *different part* -
    left hand against right hand - and a chamfer put on the opposite corner
    is one that will not go on. ``(x, y) -> (y, W - x)`` is a true rotation
    and keeps the handedness; transposing would not.

    Which end becomes the datum is a convention the drawing does not state
    once the detail is turned, and the other quarter turn describes the same
    piece of steel read from the opposite corner.
    """
    w = float(d["width_mm"])
    turn = lambda x, y: (y, w - x)                         # noqa: E731
    out = dict(d)
    out["width_mm"], out["height_mm"] = d["height_mm"], d["width_mm"]
    out["corners"] = [turn(x, y) for x, y in d["corners"]]
    out["holes"] = [dict(h, x_mm=round(h["y_mm"], 1),
                         y_mm=round(w - h["x_mm"], 1)) for h in d["holes"]]
    out["turned"] = True
    return out


def _detail_for(details, width_mm: float, length_mm: float, tol: float = 4.0):
    """The drawn detail whose outline is the size this designation states.

    Tried both ways round, because the sheet draws a detail whichever way it
    fits and the designation always states length first.
    """
    best = None
    for d in details:
        fit = abs(d["width_mm"] - length_mm) + abs(d["height_mm"] - width_mm)
        if fit <= tol * 2 and (best is None or fit < best[0]):
            best = (fit, d)
        spun = abs(d["height_mm"] - length_mm) + abs(d["width_mm"] - width_mm)
        if spun <= tol * 2 and (best is None or spun < best[0]):
            best = (spun, _turned(d))
    return best[1] if best else None


def _circles_near(circles, found) -> int:
    """How many holes are drawn on the views a part's chains belong to.

    The distinction the fabricator drew: an elevation needs no chain when there
    is nothing to dimension. A part with no circles and no chain is complete,
    not unread - and reporting it as a failure buries the parts that really did
    lose something.
    """
    total = 0
    for rect, _ticks, _chain in found:
        total += sum(1 for c in circles
                     if rect.x0 - 4 <= c.cx <= rect.x1 + 4
                     and rect.y0 - 130 < c.cy < rect.y0)
    return total


def build(page, assembly_mark: str, material: str = "S355J2",
          decisions=None) -> tuple[Assembly, dict]:
    """The sheet as an assembly of parts, with everything it refused recorded.

    ``decisions`` are the answers a reviewer has already given, applied after
    the reading rather than folded into it. The sheet is read the same way
    every time and what a person said about it is a separate, visible layer -
    so the model stays derived from the drawing plus a record, and never
    becomes a thing that was hand-edited into shape.
    """
    from .pdf_vector import extract
    strings = _strings(page)
    circles = extract(page).circles
    labels = part_labels(strings)
    chains = chains_on(page, strings)
    details = plate_details(page, circles)

    # A chain belongs to whichever part has the length it closes on. The chain
    # identifies its own part; nothing is matched by position on the sheet.
    totals = []
    for rect, ticks, chain in chains:
        total = sum(s.value for s in chain.segments if s.value is not None)
        total += sum(implied(chain, i) or 0 for i in chain.unread)
        totals.append((total, len(chain.segments), rect, ticks, chain))

    def chains_for(length_mm: int):
        """Every chain that closes on this length.

        Matched with the allowance the segments earn rather than exactly. Each
        is printed to the nearest millimetre, so a run of them misses the total
        by the rounding: L100*7..7528 sums to 7527 over seventeen segments, and
        an exact match left that part without holes while the chain that
        described it sat there closing.
        """
        out = []
        for total, count, rect, ticks, chain in totals:
            if abs(total - length_mm) <= 0.5 * count + 0.5:
                out.append((abs(total - length_mm), rect, ticks, chain))
        return [(rect, ticks, chain) for _d, rect, ticks, chain in sorted(
            out, key=lambda t: t[0])]

    # The marking convention a reviewer stated, checked against this sheet
    # before any of it is used. A convention that does not hold renames every
    # part with confident nonsense, so it is refused rather than applied.
    marks, mark_check = marks_on(strings)
    use_marks = bool(mark_check and mark_check.holds)

    report = {"labels": len(labels), "chains": len(chains),
              "parts": 0, "holes": 0, "refused": [], "merged": [],
              "marks": mark_check}
    if mark_check and not mark_check.holds:
        report["refused"].extend(mark_check.notes)
    assembly = Assembly(assembly_mark=assembly_mark, quantity=1)

    # One row per piece. A plate is labelled twice on this sheet - once beside
    # its detail and once in the part list - and taken at face value that makes
    # two of everything. Keyed on the Poz where the sheet gives one, because
    # that is the drawing's own identifier for a piece; two labels with the same
    # Poz and the same section are one part described twice.
    # A Poz is the drawing's own name for a piece, so two of them are two
    # pieces however alike they look. Keyed on the section alone, Poz 150 and
    # Poz 151 - a handed pair, both "2 x BL8*401-190" - collapsed into one
    # and 151 left the model entirely. A left hand and a right hand share
    # every dimension they have; the Poz is the only thing that tells them
    # apart, which is exactly why the sheet prints it.
    by_poz: dict[str, dict] = {}
    bare: list[dict] = []
    for rec in labels:
        poz = rec.get("poz")
        if poz is None:
            bare.append(rec)
        elif poz in by_poz:
            report["merged"].append(
                f"Poz {poz} labelled twice - one piece, not two")
        else:
            by_poz[poz] = rec

    # A label with no Poz is the part list's own row for a piece detailed
    # elsewhere. It merges into that piece only when there is exactly one it
    # could be; where two Poz share a section, which of them it describes is
    # not something the sheet says, so it is kept and reported instead.
    for rec in bare:
        same = [r for r in by_poz.values()
                if r["designation"] == rec["designation"]
                and r["qty"] == rec["qty"]]
        if len(same) == 1:
            report["merged"].append(
                f"{rec['designation']} x{rec['qty']} labelled twice - kept "
                f"Poz {same[0]['poz']}")
            continue
        if len(same) > 1:
            report["refused"].append(
                f"SECTION_LABEL_IS_AMBIGUOUS: a row for {rec['designation']} "
                f"x{rec['qty']} with no Poz could be any of "
                f"{', '.join(sorted(r['poz'] for r in same))}")
        by_poz[f"__bare_{len(by_poz)}_{rec['designation']}"] = rec
    labels = list(by_poz.values())

    for rec in labels:
        # The label's own ink, so selecting a part on the sheet and selecting
        # it in the model are the same act.
        ev = SourceEvidence(page=1, extraction_method="NATIVE_VECTOR",
                            confidence=1.0, raw_value=rec["raw"],
                            ink=rec.get("ink"))
        is_plate = rec["kind"] == "PLATE"
        profile = ProfileDef(
            designation=rec["designation"], raw_text=rec["raw"],
            family="PLT" if is_plate else "L",
            ifc_profile_class="IfcRectangleProfileDef" if is_plate
            else "IfcLShapeProfileDef",
            dstv_code="B" if is_plate else "L", resolved=True,
            thickness_mm=float(rec["thickness"]),
            width_mm=float(rec.get("width") or rec.get("leg") or 0),
            depth_mm=float(rec.get("leg") or rec.get("width") or 0),
            evidence=ev)
        part = Part(
            # The Poz is the sheet's own name for the piece. Two pieces sharing
            # one Poz while differing is a real defect - confirmed on this
            # drawing, where two members are both marked 552 and carry
            # different plates - and naming parts by their section instead
            # would hide it behind a designation that happens to differ.
            part_mark=rec.get("poz") or rec["designation"],
            assembly_mark=assembly_mark,
            part_type="PLATE" if is_plate else "SECONDARY_MEMBER",
            ifc_class="IfcPlate" if is_plate else "IfcMember",
            profile=profile,
            # Note 2 states the grade for the whole sheet.
            material=MaterialDef(grade=material, raw_text=f"Materiał: {material}",
                                 density_kg_m3=7850.0, resolved=True, evidence=ev),
            quantity_per_assembly=rec["qty"],
            manufacturing_length_mm=float(rec["length"]),
            thickness_mm=float(rec["thickness"]),
            features=ManufacturingFeatures(), evidence=ev)

        # Note 1 sends the reader elsewhere for where these sit, so every
        # instance is a piece to make and not a piece placed.
        if is_plate:
            w, length = float(rec["width"]), float(rec["length"])
            part.width_mm = w
            # A plate states everything in its own detail: the closed outline is
            # the finished shape, chamfer and all, and the circles inside it are
            # the holes. Both are exact geometry, so a plate needs no chain -
            # which matters here, because the chains are shared between parts
            # and the member route was reading a plate's holes off one of them.
            #
            # Verified against the fabricator's figures for plate 1551: three
            # holes, two at 26 and one at 22, at 40/140, 77/81 and 163/30.
            detail = _detail_for(details, w, length)
            if detail is not None:
                part.features.contours.append(Contour(
                    contour_id="C001", is_outer=True, closed=True, simple=True,
                    points=[(round(x, 1), round(y, 1)) for x, y in detail["corners"]],
                    area_mm2=round(_area(detail["corners"]), 1),
                    status="OUTLINE_FROM_THE_PLATE_DETAIL", evidence=ev))
                for n, h in enumerate(sorted(detail["holes"],
                                             key=lambda h: (h["x_mm"], h["y_mm"])), 1):
                    part.features.holes.append(Hole(
                        feature_id=f"H{n:03d}", diameter_mm=float(h["diameter_mm"]),
                        x_mm=h["x_mm"], y_mm=h["y_mm"], face="v",
                        coordinate_status="PLATE_DETAIL_GEOMETRY",
                        evidence=SourceEvidence(
                            page=1, extraction_method="NATIVE_VECTOR", confidence=1.0,
                            raw_value=f"{h['x_mm']:g} across, {h['y_mm']:g} up from "
                                      f"the base of the plate detail, "
                                      f"D{h['diameter_mm']:g}",
                            ink=h.get("ink"))))
                # The outline already holds the clipped corners - 1557 runs
                # (0,100) (0,90) (90,0), which is a 90 x 90 clip - but until
                # they are named they are vertices in a point list: not
                # counted, not written as features, not correctable. Promoting
                # them measures nothing new; the outline it reads has already
                # been checked against the gross blank by area.
                from .geometry_reconstruct import (corner_features_from_outline,
                                           notches_from_outline)
                for c in corner_features_from_outline(
                        detail["corners"], length, w):
                    end, which = c["end"], c["corner"]
                    along, across = c["along_mm"], c["across_mm"]
                    part.features.corner_cuts.append(CornerCut(
                        end=end, corner=which, along_mm=along, across_mm=across,
                        kind=c["kind"], radius_mm=c["radius_mm"],
                        face="PLATE",
                        evidence=SourceEvidence(
                            page=1, extraction_method="NATIVE_VECTOR",
                            confidence=1.0,
                            raw_value=(
                                f"the outline turns the {end.lower()} "
                                f"{which.lower()} corner on a "
                                f"{c['radius_mm']:g} mm radius"
                                if c["kind"] == "RADIUS" else
                                f"the outline crosses the {end.lower()} "
                                f"{which.lower()} corner {along:g} mm "
                                f"along by {across:g} mm across"),
                            note="named from the plate detail's own outline, "
                                 "not measured separately",
                            ink=ev.ink if ev else None)))
                # A bite out of an edge, as opposed to a corner cut off one.
                for nch in notches_from_outline(detail["corners"], length, w):
                    part.features.notch_features.append(Notch(
                        edge=nch["edge"], start_mm=nch["start_mm"],
                        length_mm=nch["length_mm"], depth_mm=nch["depth_mm"],
                        radius_mm=nch["radius_mm"], face="PLATE",
                        evidence=SourceEvidence(
                            page=1, extraction_method="NATIVE_VECTOR",
                            confidence=1.0,
                            raw_value=(f"the outline leaves the "
                                       f"{nch['edge'].lower()} edge at "
                                       f"{nch['start_mm']:g} and returns to it "
                                       f"{nch['length_mm']:g} mm later, "
                                       f"{nch['depth_mm']:g} mm in"
                                       + (f", curving through it on a "
                                          f"{nch['radius_mm']:g} mm radius"
                                          if nch.get("radius_mm") else "")),
                            note="named from the plate detail's own outline, "
                                 "not measured separately",
                            ink=ev.ink if ev else None)))
                report["plate_cuts"] = (report.get("plate_cuts", 0)
                                        + len(part.features.corner_cuts))
                report["notches"] = (report.get("notches", 0)
                                     + len(part.features.notch_features))
                gross = w * length
                nett = _area(detail["corners"])
                part.validation_messages.append(
                    f"PLATE_READ_FROM_ITS_DETAIL: outline {nett:.0f} mm2 against a "
                    f"gross blank of {gross:.0f} mm2 "
                    f"({100 * (gross - nett) / gross:.1f}% cut away)")
            else:
                # No detail found, so the designation's rectangle is all there
                # is - the gross blank, and said to be the blank.
                part.features.contours.append(Contour(
                    contour_id="C001", is_outer=True, closed=True, simple=True,
                    points=[(0.0, 0.0), (length, 0.0), (length, w), (0.0, w)],
                    area_mm2=w * length, status="GROSS_BLANK_FROM_DESIGNATION",
                    evidence=ev))
                part.validation_messages.append(
                    "PLATE_OUTLINE_IS_THE_GROSS_BLANK: no plate detail matched this "
                    "designation; corner mitres and holes are not read")

            # Folded or not, read off the plate's own edge view. A bend is
            # not a cut and nothing in the outline shows it: the blank is the
            # full developed length and the forming happens after the plate
            # leaves the cutting machine. A bent plate described as flat is
            # cut to the right size and folded nowhere.
            from .plate_bends import beside as bends_beside

            folded = bends_beside(
                page, rec, PLATE_SCALE_MM_PER_PT,
                thickness_mm=float(rec["thickness"]),
                dimensions_mm=(w, length))
            part.validation_messages.append(folded["why"])
            for n, bend in enumerate(folded.get("bends") or [], 1):
                part.features.bend_features.append(Bend(
                    bend_id=f"{part.part_mark}-BEND-{n}",
                    at_mm=round(bend["after_mm"], 2),
                    angle_deg=round(bend["angle_deg"], 2),
                    leg_mm=[round(g["length_mm"], 2)
                            for g in folded.get("legs") or []],
                    developed_mm=folded.get("developed_mm"),
                    along=("LENGTH"
                           if folded.get("matches_dimension") == length
                           else "WIDTH"
                           if folded.get("matches_dimension") == w
                           else "UNKNOWN"),
                    face="PLATE", source="DRAWING",
                    evidence=SourceEvidence(
                        page=1, extraction_method="NATIVE_VECTOR",
                        confidence=1.0,
                        raw_value=(f"the edge view turns "
                                   f"{bend['angle_deg']:g} degrees "
                                   f"{bend['after_mm']:g} mm along; the legs "
                                   f"add to {folded.get('developed_mm')} mm "
                                   f"and the strip measures "
                                   f"{folded.get('thickness_mm')} mm thick"),
                        note="read from the plate seen on edge, not from a "
                             "bend line drawn across its face",
                        ink=ev.ink if ev else None)))
            part.features.bends = len(part.features.bend_features)
            report["bends"] = (report.get("bends", 0)
                               + len(part.features.bend_features))

        # The strip's own ballooned assembly mark, where it has one. The sheet
        # number is the drawing, not the assembly - 00007662 is the drawing and
        # 552 is a thing that gets built - so naming every piece after the
        # drawing loses the level the fabricator actually works at.
        if use_marks and mark_check:
            if part.part_mark in mark_check.assemblies:
                part.mark_kind = "ASSEMBLY"
            elif part.part_mark in mark_check.parts:
                part.mark_kind = "PART"
            elif rec.get("poz"):
                # A Poz the mark sweep did not classify - read from the label
                # rather than from a balloon. Four digits is a part.
                part.mark_kind = "PART" if len(rec["poz"]) == 4 else "ASSEMBLY"

        owner = assembly_for(rec, marks) if use_marks else None
        if owner:
            part.assembly_mark = owner
            # The piece carries no mark of its own and is known by the
            # assembly it is. That is still an assembly mark, and calling it
            # "unmarked" in a viewer hides the only identifier the shop has.
            if not part.mark_kind:
                part.mark_kind = "ASSEMBLY"
            part.validation_messages.append(
                f"ASSEMBLY_MARK_FROM_ITS_BALLOON: {owner}")
        elif rec.get("poz") is None:
            # Only a gap when the piece has no name of its own either. A plate
            # is marked by its Poz beside its detail and carries no balloon,
            # which is the sheet being normal rather than the reader failing -
            # and reporting it as a question buries the twelve that are real.
            part.validation_messages.append(
                "NO_MARK_OF_ITS_OWN: this piece is named by its section, "
                "having neither a Poz nor an assembly balloon beside it")

        part.instance_placements = [(0.0, 0.0, 0.0)] * rec["qty"]
        part.instance_labels = [f"{part.part_mark}-{n+1:02d}"
                                for n in range(rec["qty"])]
        part.instance_notes = ["position is on assembly drawing 10008156"] * rec["qty"]
        part.placement_status = "UNRESOLVED_ON_THIS_SHEET"

        # A plate whose own detail was found is already read from it. One that
        # was not still has its drilling chain on the sheet - 576 carries
        # 45|57|57|110|58|57|45 over six holes - so the chain route stands as
        # the fallback rather than the plate being left blank.
        needs_chain = not is_plate or not part.features.holes

        # Several chains can close on one length, and only one of them
        # describes this part. On 00007663 ten chains total 9020: the strip's
        # own drilling chain of thirty-six segments, and nine shorter ones -
        # overall dimensions and other views. Taking the first and stopping
        # cost assembly 601 all six of its holes.
        #
        # Which chain is the part's is not a matter of position on the sheet.
        # A chain describes a part when the part's drawn circles land on its
        # ticks, so every candidate is tried and the one that places holes is
        # the one that was describing it. Where none does, the part keeps its
        # profile and the reason is recorded.
        best = None
        for rect, ticks, chain in (chains_for(rec["length"]) if needs_chain else []):
            if chain.disagreeing:
                report["refused"].append(
                    f"{rec['designation']}: {len(chain.disagreeing)} chain "
                    f"segments disagree with the chain's own scale")
                continue
            # The drawn circles carry both coordinates and the diameter; the
            # chain places and audits them. A callout alone can only give a
            # size and a station, never the gauge across the leg, so a hole
            # read from callouts can never be cut.
            leg = float(rec.get("width") or rec.get("leg") or 0)
            holes, notes = holes_from_circles(circles, page.get_drawings(),
                                              rect, ticks, chain, leg)
            if best is None or len(holes) > len(best[0]):
                best = (holes, notes, rect, ticks, chain)
            if not holes:
                continue          # this chain is not the one describing it
            holes, notes = best[0], best[1]
            for n, h in enumerate(holes, 1):
                part.features.holes.append(Hole(
                    feature_id=f"H{n:03d}", diameter_mm=h["diameter_mm"],
                    x_mm=h["x_mm"], y_mm=h["y_mm"],
                    # Confirmed by the fabricator: on a main angle carrying no
                    # other part the holes are in one leg only, and the backmark
                    # is measured from the heel - 70 and 140 on mark 552.
                    face="v", coordinate_status="CHAIN_STATION_AND_HEEL_GAUGE",
                    evidence=SourceEvidence(
                        page=1, extraction_method="NATIVE_VECTOR", confidence=1.0,
                        raw_value=f"station {h['x_mm']:g} from the chain closing "
                                  f"on {rec['length']}, D{h['diameter_mm']:g} callout",
                        ink=h.get("ink"))))
            part.validation_messages.extend(notes)
            report["holes"] += len(holes)
            # The same view that carries the holes carries the leg's outline,
            # and it was being read for the holes alone. Every clipped corner on
            # every angle went unrecorded that way - 20 x 20 on mark 560, drawn
            # and dimensioned on the sheet.
            sheet_paths = page.get_drawings()
            heel_y = heel_of(sheet_paths, rect, circles, leg, chain.mm_per_pt)
            if heel_y is not None:
                corners, cuts = angle_outline(
                    sheet_paths, rect, heel_y, leg, chain.mm_per_pt,
                    float(rec["length"]))
                if corners:
                    part.features.contours.append(Contour(
                        contour_id=f"{part.part_mark}-OUT",
                        points=corners, is_outer=True, closed=True, simple=True,
                        status="VALIDATED",
                        evidence=SourceEvidence(
                            page=1, extraction_method="NATIVE_VECTOR",
                            raw_value=(f"leg view of the chain closing on "
                                       f"{rec['length']}; ends read from the "
                                       f"drawn contour, length from the schedule"),
                            note=("the view is broken, so only the end profiles "
                                  "are measured"))))
                    for c in cuts:
                        part.features.corner_cuts.append(CornerCut(
                            end=c["end"], corner=c["corner"],
                            along_mm=c["along_mm"], across_mm=c["across_mm"],
                            face="DRILLED_LEG",
                            evidence=SourceEvidence(
                                page=1, extraction_method="NATIVE_VECTOR",
                                raw_value=(f"diagonal joining the leg edge to the "
                                           f"{c['end'].lower()} end"),
                                note="read from the leg view the chain dimensions")))
                elif cuts:
                    part.validation_messages.append(
                        "ANGLE_END_NOT_READ: "
                        + ", ".join(sorted(c["end"] for c in cuts))
                        + " - the contour strokes there do not describe the end, "
                          "so no outline is claimed for this angle")
                    report["angle_ends_unread"] = (
                        report.get("angle_ends_unread", 0) + len(cuts))

            # The other leg, found by the label rather than by a chain. Reading
            # only the leg that carries the holes missed the larger cut on both
            # sheets: mark 560 is clipped 20 x 20 on the drilled leg and
            # 50 x 50 on the other.
            second = second_leg_view(sheet_paths, rec.get("ink"), leg,
                                     chain.mm_per_pt)
            if second:
                y_top, y_bot, sx0, sx1 = second
                corners2, cuts2 = angle_outline(
                    sheet_paths, rect, y_top, leg, chain.mm_per_pt,
                    float(rec["length"]))
                if corners2:
                    part.features.contours.append(Contour(
                        contour_id=f"{part.part_mark}-LEG2",
                        points=corners2, is_outer=False, closed=True, simple=True,
                        status="VALIDATED",
                        evidence=SourceEvidence(
                            page=1, extraction_method="NATIVE_VECTOR",
                            raw_value="the second leg view, found under the part label",
                            note="the view is broken, so only the end profiles "
                                 "are measured")))
                    for c in cuts2:
                        part.features.corner_cuts.append(CornerCut(
                            end=c["end"], corner=c["corner"],
                            along_mm=c["along_mm"], across_mm=c["across_mm"],
                            face="SECOND_LEG",
                            evidence=SourceEvidence(
                                page=1, extraction_method="NATIVE_VECTOR",
                                raw_value=(f"diagonal joining the leg edge to the "
                                           f"{c['end'].lower()} end"),
                                note="read from the leg view found under the part label")))
                    report["angle_cuts"] = report.get("angle_cuts", 0) + len(cuts2)
                    report["angle_cuts"] = report.get("angle_cuts", 0) + len(cuts)
                    report["angle_outlines"] = report.get("angle_outlines", 0) + 1
            break
        else:
            # Every candidate chain was tried and none placed a hole. Report
            # what the closest one said rather than only that nothing worked.
            if best is not None:
                part.validation_messages.extend(best[1])
            # An elevation needs no chain when it has no detail to dimension.
            # Confirmed by the fabricator, and it matters: a part drawn plain
            # because it is plain was being reported as a failure to read.
            # Only ink that is there and unplaced is a gap.
            drawn = (0 if part.features.holes
                     else _circles_near(circles, chains_for(rec["length"])))
            if drawn:
                part.validation_messages.append(
                    f"HOLES_DRAWN_BUT_NOT_PLACED: {drawn} circles sit on this "
                    f"part's views and no chain closes on its length")
            elif not part.features.holes:
                part.validation_messages.append(
                    "NO_HOLES_DRAWN: this part is detailed plain, so there is "
                    "nothing to dimension and no chain to read")

        assembly.parts.append(part)
        report["parts"] += 1

    apply_composition(assembly, report)

    # A mark the convention calls an assembly, modelled as a single part.
    #
    # This has to be asked before anything about the piece's shape. An
    # assembly's main plate is drawn in the assembly view, not as an isolated
    # detail, so "no plate detail matched this designation" is the expected
    # state for one and a defect for a standalone plate. Asked the other way
    # round the reviewer is answering a question about geometry before anyone
    # has established what kind of thing it is.
    if use_marks and mark_check:
        for part in assembly.parts:
            if part.part_mark not in mark_check.assemblies:
                continue
            if part.parent_mark or CONFIRMED_COMPOSITION.get(part.part_mark):
                continue                  # already settled by a reviewer
            part.validation_messages.append(
                f"MARK_MAY_BE_AN_ASSEMBLY: {part.part_mark} has "
                f"{len(part.part_mark)} digits, which this issuer's stated "
                f"convention calls an assembly, but it is modelled as a "
                f"single part")

    # What a reviewer has already answered, applied last so it can settle
    # anything the reading raised.
    if decisions:
        from .review_answers import apply as apply_decisions
        done = apply_decisions(assembly, decisions, page=page, circles=circles)
        report["decisions"] = done
        report["refused"].extend(done.ignored)
    return assembly, report
