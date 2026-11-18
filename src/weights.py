"""What each piece weighs, and how confident anyone should be about it.

A trailer is filled by weight long before it is filled by space, so a load plan
is only as good as its masses. That makes this the wrong place to be
approximately right quietly.

Three sources, and each piece says which one it used:

* **catalogue** - a rolled section's published mass per metre. Best.
* **computed** - a plate's own outline area times its thickness times the
  density of steel. Exact, because the outline came off the drawing.
* **unknown** - the section did not resolve. The piece gets no mass and the
  load carrying it says so, rather than being quietly light.

A section whose catalogue entry is marked ``confirm`` - on this job that is the
GOST 250x250x18 - carries its mass *and* the doubt with it, all the way up to
the load. A load half of whose weight rests on an unconfirmed figure is not a
load anybody should be signing.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

_CAT = (Path(__file__).resolve().parent.parent
        / "catalogues" / "profiles" / "en_profiles.json")

#: Density of structural steel, kg/m3.
STEEL = 7850.0

#: ``L100*8..7528`` - leg, thickness, length.
ANGLE = re.compile(r"^L\s*(\d+)\s*\*\s*(\d+)\s*\.\.\s*(\d+)$")
#: ``BL10*330-429`` - thickness, width, length.
PLATE = re.compile(r"^BL\s*(\d+)\s*\*\s*(\d+)\s*-\s*(\d+)$")


@dataclass
class Mass:
    """One piece's mass, and where the number came from."""

    kg: float | None
    source: str                 # "catalogue" | "computed" | "unknown"
    detail: str = ""
    #: True where the figure rests on something a person still has to confirm.
    provisional: bool = False

    @property
    def known(self) -> bool:
        return self.kg is not None


def _catalogue() -> dict:
    return json.loads(_CAT.read_text(encoding="utf-8"))["L"]["sections"]


def angle_mass_per_m(leg: int, thickness: int) -> tuple[float | None, dict]:
    """The published mass per metre for an equal angle, and its entry."""
    hit = _catalogue().get(f"L{leg}/{thickness}")
    return (hit["mass_per_m"], hit) if hit else (None, {})


def of_part(part) -> Mass:
    """What one piece of this part weighs - a single piece, not the quantity."""
    d = (part.designation or "").strip()

    m = ANGLE.match(d)
    if m:
        leg, t, length = (int(g) for g in m.groups())
        per_m, entry = angle_mass_per_m(leg, t)
        if per_m is None:
            return Mass(None, "unknown",
                        f"{d} is not in the section catalogue, so this piece "
                        f"has no mass and neither has any load carrying it")
        kg = per_m * length / 1000.0
        return Mass(kg, "catalogue",
                    f"{per_m:g} kg/m x {length / 1000:.3f} m "
                    f"({entry.get('source', 'catalogue')})",
                    provisional=bool(entry.get("confirm")))

    # A plate is weighed from the outline that was read off the drawing, not
    # from its designation: the designation is the blank, and on a mitred
    # plate the difference is the corner. 1558 loses 39% of its blank.
    contour = next((c for c in (part.contours or []) if c.get("area_mm2")), None)
    t = part.thickness_mm
    if contour and t:
        kg = contour["area_mm2"] * t * 1e-9 * STEEL
        cut = ""
        pm = PLATE.match(d)
        if pm:
            gross = int(pm.group(2)) * int(pm.group(3))
            if gross and contour["area_mm2"] < gross * 0.995:
                cut = f", {100 * (gross - contour['area_mm2']) / gross:.0f}% cut away"
        return Mass(kg, "computed",
                    f"{contour['area_mm2']:.0f} mm2 x {t:g} mm thick{cut}")

    pm = PLATE.match(d)
    if pm:
        t, w, length = (int(g) for g in pm.groups())
        return Mass(t * w * length * 1e-9 * STEEL, "computed",
                    f"gross blank {w} x {length} x {t} thick - no outline was "
                    f"read, so this is the blank and not the finished piece")

    return Mass(None, "unknown", f"{d or 'no designation'} was not recognised")


def of_parts(parts) -> dict:
    """Every piece weighed, with the quantity applied, and what is missing."""
    rows, total, unknown, provisional = [], 0.0, [], []
    for p in parts:
        m = of_part(p)
        qty = p.quantity or 1
        rows.append({"part": p, "each": m, "qty": qty,
                     "total_kg": (m.kg * qty) if m.known else None})
        if m.known:
            total += m.kg * qty
            if m.provisional:
                provisional.append(p)
        else:
            unknown.append(p)
    return {"rows": rows, "total_kg": total,
            "unknown": unknown, "provisional": provisional}
