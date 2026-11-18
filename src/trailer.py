"""Putting the steel on trailers.

Steel does not travel as loose pieces. It travels as **bundles** - pieces of
one section and much the same length, strapped together - and a load is built
from bundles, so that is what this plans with.

Two limits decide a load and they are not the same limit:

* **weight** - what the trailer is allowed to carry
* **length** - what fits on the bed at all

For lattice tower steel the long members are what bite. A 9020 mm angle fits a
13.6 m bed with room to spare; a 14 m one does not fit at all and no amount of
rearranging helps. Those are reported as over-length rather than packed,
because a load plan that quietly puts a piece somewhere it cannot go is worse
than one that says it cannot.

Everything here is **nominal**. It is a planning aid, not a lashing
calculation: it does not decide restraint, axle loading or centre of gravity,
and it says so on its face. Those are the loader's, and getting them wrong is
not the kind of mistake a drawing reader should be making quietly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .weights import of_part

#: A standard articulated flatbed. Stated here in the open so it can be
#: argued with - every one of these is a default, not a fact about this job.
BED_LENGTH_MM = 13600.0
BED_WIDTH_MM = 2480.0
PAYLOAD_KG = 24000.0

#: Pieces within this much of each other in length go in one bundle. Steel is
#: bundled by length because a bundle is only as useful as its shortest piece.
BUNDLE_LENGTH_TOL_MM = 250.0

#: How wide a bundle is allowed to get before another layer is started.
BUNDLE_MAX_WIDTH_MM = 600.0

#: Air left between bundles in a lane, as a loader would leave it.
LANE_GAP_MM = 40.0

#: The most a single bundle may weigh. A bundle has to be lifted by one crane
#: and held by its straps, so it is not an accounting unit that can grow
#: without limit - thirty 9 m angles came to sixteen tonnes in one bundle,
#: which is not a thing anybody slings.
MAX_BUNDLE_KG = 5000.0

#: And the most pieces in one, however light they are.
MAX_BUNDLE_PIECES = 60

ANGLE = re.compile(r"^L\s*(\d+)\s*\*\s*(\d+)\s*\.\.")
PLATE = re.compile(r"^BL\s*(\d+)\s*\*\s*(\d+)\s*-")


def section_of(designation: str | None) -> str:
    """The section a designation names, without its length.

    ``L60*5..1716`` and ``L60*5..1718`` are the same section cut to lengths two
    millimetres apart, and belong in one bundle. Keyed on the whole
    designation - which carries the length - they never group, and the length
    tolerance the bundler is built around does nothing at all.
    """
    d = (designation or "").strip()
    m = ANGLE.match(d)
    if m:
        return f"L{m.group(1)}*{m.group(2)}"
    m = PLATE.match(d)
    if m:
        return f"BL{m.group(1)}*{m.group(2)}"
    return d


def _section_width(part) -> float:
    """How wide one piece sits on the bed, in millimetres."""
    d = (part.designation or "").strip()
    m = ANGLE.match(d)
    if m:
        return float(m.group(1))                 # the leg
    m = PLATE.match(d)
    if m:
        return float(m.group(2))                 # the plate's width
    return float(part.profile_width_mm or part.width_mm or 100.0)


@dataclass
class Bundle:
    """Pieces of one section and much the same length, strapped together."""

    section: str
    length_mm: float
    pieces: int
    kg: float
    width_mm: float
    marks: list[str] = field(default_factory=list)
    provisional: bool = False

    @property
    def footprint_mm2(self) -> float:
        return self.length_mm * self.width_mm


@dataclass
class Load:
    """One trailer."""

    number: int
    bundles: list[Bundle] = field(default_factory=list)

    @property
    def kg(self) -> float:
        return sum(b.kg for b in self.bundles)

    @property
    def longest_mm(self) -> float:
        return max((b.length_mm for b in self.bundles), default=0.0)

    @property
    def pieces(self) -> int:
        return sum(b.pieces for b in self.bundles)

    @property
    def provisional(self) -> bool:
        return any(b.provisional for b in self.bundles)

    @property
    def deck_used_mm2(self) -> float:
        """Area the bundles cover. Useful for reporting waste, not for fitting."""
        return sum(b.footprint_mm2 for b in self.bundles)

    def width_used_mm(self, bed_length_mm: float) -> float:
        """How far across the bed the lanes reach - what actually binds.

        Area is the wrong measure and flatters the plan: bundles of different
        lengths sharing a lane leave the space past the shortest one unusable,
        so a trailer can be full across its width at two thirds of its area.
        """
        return self.placement(bed_length_mm)[1]

    def placement(self, bed_length_mm: float) -> tuple[list[dict], float]:
        """Where each bundle lies on the bed, and how wide the load ends up.

        Lanes running the length of the bed, longest bundle first - which is
        how long steel actually travels, and the only honest way to know
        whether a load fits. Summing footprint area instead says a trailer is
        full at 100% while the drawing of it shows bundles hanging off the
        side, because lanes waste the space at their ends and area accounting
        cannot see that.
        """
        lanes: list[dict] = []
        placed: list[dict] = []
        for b in sorted(self.bundles, key=lambda b: (-b.length_mm, -b.width_mm)):
            for lane in lanes:
                if lane["used"] + LANE_GAP_MM + b.length_mm <= bed_length_mm:
                    x = lane["used"] + LANE_GAP_MM
                    lane["used"] = x + b.length_mm
                    lane["width"] = max(lane["width"], b.width_mm)
                    placed.append({"b": b, "x": x, "lane": lane})
                    break
            else:
                lane = {"y": 0.0, "used": b.length_mm, "width": b.width_mm}
                lanes.append(lane)
                placed.append({"b": b, "x": 0.0, "lane": lane})
        y = 0.0
        for lane in lanes:
            lane["y"] = y
            y += lane["width"] + LANE_GAP_MM
        return placed, max(y - LANE_GAP_MM, 0.0)

    def fits(self, bed_length_mm: float, bed_width_mm: float) -> bool:
        return self.placement(bed_length_mm)[1] <= bed_width_mm


@dataclass
class Plan:
    loads: list[Load] = field(default_factory=list)
    over_length: list[Bundle] = field(default_factory=list)
    unweighed: list[str] = field(default_factory=list)
    bed_length_mm: float = BED_LENGTH_MM
    bed_width_mm: float = BED_WIDTH_MM
    payload_kg: float = PAYLOAD_KG

    @property
    def total_kg(self) -> float:
        return sum(l.kg for l in self.loads) + sum(b.kg for b in self.over_length)


def bundles_for(parts, tol: float = BUNDLE_LENGTH_TOL_MM) -> tuple[list[Bundle], list[str]]:
    """Gather pieces into bundles by section and length.

    Every instance of a quantity is a piece to load: four of a mark is four
    pieces on the trailer, not one line on a list.
    """
    groups: dict[tuple, Bundle] = {}
    unweighed: list[str] = []

    for part in sorted(parts, key=lambda p: -(p.length_mm or 0)):
        if part.parent_mark:
            continue          # travels inside its assembly, counted there
        mass = of_part(part)
        if not mass.known:
            unweighed.append(f"{part.identity} ({part.designation})")
            continue
        length = float(part.length_mm or 0)
        section = section_of(part.designation) or part.identity
        key = (section, round(length / tol))
        b = groups.get(key)
        if b is None:
            b = Bundle(section=section, length_mm=length, pieces=0, kg=0.0,
                       width_mm=_section_width(part))
            groups[key] = b
        b.pieces += part.quantity or 1
        b.kg += mass.kg * (part.quantity or 1)
        b.length_mm = max(b.length_mm, length)
        b.marks.append(part.identity)
        b.provisional = b.provisional or mass.provisional

    out: list[Bundle] = []
    for b in groups.values():
        piece_w = b.width_mm
        piece_kg = b.kg / max(b.pieces, 1)
        # Split a bundle that no crane would lift and no straps would hold.
        per = max(1, min(MAX_BUNDLE_PIECES,
                         int(MAX_BUNDLE_KG // max(piece_kg, 1e-6))))
        left = b.pieces
        while left > 0:
            take = min(per, left)
            across = max(1, int(BUNDLE_MAX_WIDTH_MM // max(piece_w, 1.0)))
            out.append(Bundle(
                section=b.section, length_mm=b.length_mm, pieces=take,
                kg=piece_kg * take, width_mm=min(take, across) * piece_w,
                marks=list(b.marks), provisional=b.provisional))
            left -= take
    return out, unweighed


def plan(parts, bed_length_mm: float = BED_LENGTH_MM,
         bed_width_mm: float = BED_WIDTH_MM,
         payload_kg: float = PAYLOAD_KG) -> Plan:
    """Assign bundles to trailers, heaviest first.

    Heaviest first because weight is what fills a trailer on steel of this
    kind, and a first-fit on the biggest items leaves the small stuff to
    top up rather than stranding it.
    """
    out = Plan(bed_length_mm=bed_length_mm, bed_width_mm=bed_width_mm,
               payload_kg=payload_kg)
    made, out.unweighed = bundles_for(parts)

    fits = []
    for b in made:
        (out.over_length if b.length_mm > bed_length_mm else fits).append(b)

    # Longest first rather than heaviest: on steel of this kind the trailer
    # runs out of room long before it runs out of payload - the first load
    # here fills the deck at 23% of its weight limit - and a 9 m bundle has
    # one place it can go while a 1.5 m one has many.
    for b in sorted(fits, key=lambda b: (-b.length_mm, -b.kg)):
        for load in out.loads:
            if load.kg + b.kg > payload_kg:
                continue
            load.bundles.append(b)
            if load.fits(bed_length_mm, bed_width_mm):
                break
            load.bundles.pop()          # it did not fit; try the next trailer
        else:
            out.loads.append(Load(number=len(out.loads) + 1, bundles=[b]))
    return out
