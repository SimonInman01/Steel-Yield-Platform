"""Check a stated steel grade, and what it means at the stated thickness.

A drawing states a grade and a thickness. Both can be misread, and one of
them changes what the other means: a grade's yield strength is not a single
number, it falls as the product gets thicker, so "S355" on a 90 mm plate is
315 N/mm2 and not 355.

So this answers three questions a reviewer actually has:

    is this a grade anybody issues
    is this thickness inside the standard's range for it
    what is the yield strength at that thickness

It is reference data, not tuning, and it is deliberately narrow: the non-alloy
structural steels of EN 10025-2, which is what these drawings are issued in
("Platen en profielen S235JR volgens NEN-EN 10025-2"). A grade outside it is
reported as unrecognised rather than guessed at - a reader that quietly
accepts anything is no check at all.

Nothing here infers a grade. It checks one that was read, and where a drawing
says nothing a reviewer is asked rather than a default being applied.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

#: Yield strength in N/mm2 by product thickness, as EN 10025-2 tabulates it:
#: (greatest thickness in mm, ReH). The steps are the standard's, not ours.
_S235 = [(16, 235), (40, 225), (63, 215), (80, 215), (100, 215), (150, 195),
         (200, 185), (250, 175), (400, 165)]
_S275 = [(16, 275), (40, 265), (63, 255), (80, 245), (100, 235), (150, 225),
         (200, 215), (250, 205), (400, 195)]
_S355 = [(16, 355), (40, 345), (63, 335), (80, 325), (100, 315), (150, 295),
         (200, 285), (250, 275), (400, 265)]
_S450 = [(16, 450), (40, 430), (63, 410), (80, 390), (100, 380)]

#: Impact test temperature in degrees Celsius, by quality designator.
_IMPACT = {"JR": 20, "J0": 0, "J2": -20, "K2": -20}

GRADES: dict[str, dict] = {
    "S235": {"yield": _S235, "standard": "EN 10025-2",
             "qualities": ("JR", "J0", "J2")},
    "S275": {"yield": _S275, "standard": "EN 10025-2",
             "qualities": ("JR", "J0", "J2")},
    "S355": {"yield": _S355, "standard": "EN 10025-2",
             "qualities": ("JR", "J0", "J2", "K2")},
    "S450": {"yield": _S450, "standard": "EN 10025-2", "qualities": ("J0",)},
}

#: Delivery condition suffixes. +AR as rolled, +N normalised, +M thermo
#: mechanically rolled.
DELIVERY = ("+AR", "+N", "+M")

#: S355-JR, S355J2+N, S275, s355 j2 - all the same grade written differently.
_GRADE_RE = re.compile(
    r"^\s*(S\d{3})\s*[-\s]?\s*(JR|J0|J2|K2)?\s*(\+AR|\+N|\+M)?\s*$",
    re.IGNORECASE)


@dataclass
class Verdict:
    """What is known about a stated grade at a stated thickness."""

    grade: str | None = None
    quality: str | None = None
    delivery: str | None = None
    standard: str | None = None
    yield_mpa: int | None = None
    impact_c: int | None = None
    known: bool = False
    problems: list[str] = field(default_factory=list)

    @property
    def summary(self) -> str:
        if not self.known:
            return "; ".join(self.problems) or "not a grade this knows"
        bits = [f"{self.standard}"]
        if self.yield_mpa:
            bits.append(f"yield {self.yield_mpa} N/mm2 at this thickness")
        if self.impact_c is not None:
            bits.append(f"impact tested at {self.impact_c:+d} C")
        out = ", ".join(bits)
        return out + ("; " + "; ".join(self.problems) if self.problems else "")


def parse(text: str | None) -> tuple[str, str | None, str | None] | None:
    """Split a written grade into (grade, quality, delivery), or None."""
    m = _GRADE_RE.match(text or "")
    if not m:
        return None
    grade = m.group(1).upper()
    quality = m.group(2).upper() if m.group(2) else None
    delivery = m.group(3).upper() if m.group(3) else None
    return grade, quality, delivery


def check(text: str | None, thickness_mm: float | None = None) -> Verdict:
    """Confirm a grade, and say what it is at this thickness."""
    got = parse(text)
    if got is None:
        return Verdict(problems=[
            f"{text!r} is not a grade this recognises" if text
            else "no grade stated on the drawing"])
    grade, quality, delivery = got
    spec = GRADES.get(grade)
    if spec is None:
        return Verdict(grade=grade, quality=quality, delivery=delivery,
                       problems=[f"{grade} is not in EN 10025-2"])

    v = Verdict(grade=grade, quality=quality, delivery=delivery,
                standard=spec["standard"], known=True)
    if quality and quality not in spec["qualities"]:
        v.problems.append(
            f"{grade} is not issued as {quality} - "
            f"{', '.join(spec['qualities'])} are")
    if quality:
        v.impact_c = _IMPACT.get(quality)
    if delivery and delivery not in DELIVERY:
        v.problems.append(f"{delivery} is not a delivery condition")

    if thickness_mm:
        steps = spec["yield"]
        if thickness_mm > steps[-1][0]:
            v.problems.append(
                f"{thickness_mm:g} mm is thicker than {grade} is tabulated "
                f"to ({steps[-1][0]} mm)")
        else:
            v.yield_mpa = next(y for t, y in steps if thickness_mm <= t)
    return v


def suggestions(text: str | None) -> list[str]:
    """Full designations close to what was written, for a reviewer to pick."""
    got = parse(text)
    base = got[0] if got else None
    out = []
    for grade, spec in GRADES.items():
        if base and grade != base:
            continue
        out += [f"{grade}{q}" for q in spec["qualities"]]
    return out or [f"{g}{q}" for g, s in GRADES.items() for q in s["qualities"]]
