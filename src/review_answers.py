"""What a reviewer has answered, fed back into the reading.

A decision that does not change the next build is a note, not an answer. This
is the half that makes the review loop a loop: the reader is re-run *with* the
decisions rather than hand-edited afterwards, so the model stays a thing that
was derived from the drawing plus a record of what a person said about it.

Two kinds, and they are kept apart because the difference is the whole point:

* a **correction** settles one part on one sheet
* an **identification** teaches the issuer, and should end up in a rule file
  rather than here

Both are recorded the same way by the review page. What this module does is
apply them, and it applies only what it understands - an answer with no handler
is left in the file and reported, never silently dropped.

Nothing here invents. An answer says what a person decided; where a decision
needs a value the person had to type one, and where they declined the question
stays open.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

_DIR = Path(__file__).resolve().parent.parent / "rules" / "decisions"


@dataclass
class Decision:
    part: str
    question: str
    answered: str
    value: str | None = None
    teaches: bool = False
    author: str = "reviewer"
    at: str | None = None

    @property
    def argument(self) -> str | None:
        """The part after the colon, for answers that name something.

        ``assembly_holding:1557`` answers *and* says what it holds.
        """
        return self.answered.split(":", 1)[1] if ":" in self.answered else None

    @property
    def verb(self) -> str:
        return self.answered.split(":", 1)[0]


@dataclass
class Applied:
    """What was done with the answers, so the run can be audited."""

    used: list[str] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)

    def note(self, d: Decision, what: str) -> None:
        self.used.append(f"{d.part} {d.question} -> {d.answered}: {what}")


def load(sheet_id: str, directory: Path | None = None) -> list[Decision]:
    """Every answer recorded for a sheet, oldest first.

    Answers are appended rather than merged, so a reviewer who changed their
    mind has two rows. The later one wins, and both stay in the file - a
    changed mind should be visible, not overwritten.
    """
    path = (directory or _DIR) / f"{sheet_id}.yaml"
    if not path.is_file():
        return []
    rows = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    return [Decision(part=str(r.get("part")), question=r.get("question") or "",
                     answered=r.get("answered") or "", value=r.get("value"),
                     teaches=bool(r.get("teaches")),
                     author=r.get("author") or "reviewer", at=r.get("at"))
            for r in rows]


def latest(decisions: list[Decision]) -> dict[tuple[str, str], Decision]:
    """The answer that stands for each question, which is the last one given."""
    out: dict[tuple[str, str], Decision] = {}
    for d in decisions:
        out[(d.part, d.question)] = d
    return out


def apply(assembly, decisions: list[Decision], page=None,
          circles=None) -> Applied:
    """Settle what a reviewer has answered, on a freshly read assembly.

    ``page`` and ``circles`` are needed only for answers that are a place on
    the drawing rather than a choice - the reviewer pointed at a detail, and
    the outline has to be read from there.
    """
    done = Applied()
    if not decisions:
        return done
    have = {p.part_mark: p for p in assembly.parts}

    for (mark, question), d in latest(decisions).items():
        part = have.get(mark)
        if part is None:
            done.ignored.append(
                f"{mark} {question} -> {d.answered}: that mark is not on this "
                f"sheet any more, so the answer was not applied")
            continue

        if question == "HOLE":
            _settle_hole(part, d, done)
        # One code per cut, not one per part. Answers are keyed (part,
        # question), so a shared "CUT" code would let a reviewer who corrects
        # the second clip on a part silently discard their correction to the
        # first - and mark 560 has one clip on each leg.
        elif question == "CUT" or question.startswith("CUT:"):
            _settle_cut(part, d, done)
        elif question == "END" or question.startswith("END:"):
            _settle_end_cut(part, d, done)
        elif question == "MATERIAL":
            _settle_material(part, d, done)
        elif question == "MARK_MAY_BE_AN_ASSEMBLY":
            _settle_identity(part, have, d, done)
        elif question == "PLATE_OUTLINE_IS_THE_GROSS_BLANK":
            _settle_outline(part, d, done, page, circles)
        else:
            done.ignored.append(
                f"{mark} {question} -> {d.answered}: nothing here knows how to "
                f"apply that answer, so the question stays open")
    return done


def _clear(part, code: str) -> None:
    """Drop the reader's own complaint, now that it has been answered."""
    part.validation_messages = [m for m in part.validation_messages
                                if not m.startswith(code)]


def _settle_identity(part, have, d: Decision, done: Applied) -> None:
    if d.verb == "standalone_plate":
        _clear(part, "MARK_MAY_BE_AN_ASSEMBLY")
        part.validation_messages.append(
            f"STANDALONE_CONFIRMED_BY_REVIEWER: {part.part_mark} is an "
            f"assembly mark naming a single plate with nothing built onto it")
        done.note(d, "left as one plate, and not asked again")
        return

    if d.verb == "assembly_holding":
        child = have.get(d.argument or "")
        if child is None:
            done.ignored.append(
                f"{part.part_mark} is said to hold {d.argument}, which is not "
                f"on this sheet - the composition was not applied")
            return
        child.parent_mark = part.part_mark
        _clear(part, "MARK_MAY_BE_AN_ASSEMBLY")
        part.validation_messages.append(
            f"ASSEMBLY_COMPOSITION_CONFIRMED_BY_REVIEWER: {part.part_mark} "
            f"holds {d.argument} besides the material its own label names")
        done.note(d, f"nested {d.argument} under it")
        return

    if d.verb == "assembly_other":
        marks = [m.strip() for m in (d.value or "").replace(",", " ").split()]
        found = [m for m in marks if m in have]
        if not found:
            done.ignored.append(
                f"{part.part_mark} was called an assembly holding "
                f"{d.value!r}, none of which is on this sheet")
            return
        for m in found:
            have[m].parent_mark = part.part_mark
        _clear(part, "MARK_MAY_BE_AN_ASSEMBLY")
        part.validation_messages.append(
            f"ASSEMBLY_COMPOSITION_CONFIRMED_BY_REVIEWER: {part.part_mark} "
            f"holds {', '.join(found)}")
        done.note(d, f"nested {', '.join(found)} under it")
        return

    done.ignored.append(
        f"{part.part_mark} MARK_MAY_BE_AN_ASSEMBLY -> {d.answered}: "
        f"unrecognised answer")


def _settle_outline(part, d: Decision, done: Applied, page=None,
                    circles=None) -> None:
    if d.verb == "point_at_detail":
        _outline_from_region(part, d, done, page, circles)
        return

    if d.verb == "no_detail":
        _clear(part, "PLATE_OUTLINE_IS_THE_GROSS_BLANK")
        part.validation_messages.append(
            "SQUARE_CUT_CONFIRMED_BY_REVIEWER: no shape is drawn for this "
            "plate because there is none to draw - the designation's "
            "rectangle is the finished part")
        done.note(d, "outline accepted as the finished shape")
        return

    if d.verb == "drawn_elsewhere":
        _clear(part, "PLATE_OUTLINE_IS_THE_GROSS_BLANK")
        part.validation_messages.append(
            "OUTLINE_IS_ON_ANOTHER_DRAWING: this sheet does not carry the "
            "shape, so the outline here is the gross blank and the part must "
            "not be released for NC from this sheet")
        # The gate is not a matter of opinion: a part whose shape is elsewhere
        # cannot be cut from what is here.
        part.nc_block_reasons.append("OUTLINE_IS_ON_ANOTHER_DRAWING")
        done.note(d, "recorded as detailed elsewhere and blocked from NC")
        return

    if d.verb == "detail":
        done.ignored.append(
            f"{part.part_mark} was pointed at one of the offered details; "
            f"applying a chosen outline is not written yet, so the question "
            f"stays open")
        return

    done.ignored.append(
        f"{part.part_mark} PLATE_OUTLINE_IS_THE_GROSS_BLANK -> {d.answered}: "
        f"unrecognised answer")


#: How far the outline found in a pointed-at region may differ from the size
#: the designation states before the reviewer is told. Generous - a detail is
#: drawn to a scale and read back through it - but not silent.
REGION_TOL_MM = 12.0


def _outline_from_region(part, d: Decision, done: Applied, page, circles):
    """Read a plate's outline from the box a reviewer drew round its detail.

    The size is checked against the designation and reported either way. A
    reviewer can point at the wrong thing, and a tool that accepted whatever
    was in the box would replace a rectangle that is merely incomplete with a
    shape that is actively wrong.
    """
    from .eltel_sheet import _area, outline_in
    from .fabrication_schema import Contour, Hole, SourceEvidence

    if page is None:
        done.ignored.append(
            f"{part.part_mark} was pointed at a region, but the drawing was "
            f"not supplied to apply it - the question stays open")
        return
    try:
        region = [float(v) for v in (d.value or "").split(",")]
        assert len(region) == 4
    except (ValueError, AssertionError):
        done.ignored.append(
            f"{part.part_mark}: {d.value!r} is not a region on the page")
        return

    found = outline_in(page, circles or [], region)
    if found is None:
        done.ignored.append(
            f"{part.part_mark}: nothing closed is drawn inside the region "
            f"pointed at - the question stays open")
        return

    want_l = float(part.manufacturing_length_mm or 0)
    want_w = float(part.width_mm or 0)
    off = abs(found["width_mm"] - want_l) + abs(found["height_mm"] - want_w)
    ev = SourceEvidence(page=1, extraction_method="NATIVE_VECTOR",
                        confidence=1.0, ink=found["ink"],
                        raw_value=f"outline read from the region a reviewer "
                                  f"pointed at, {found['width_mm']:g} x "
                                  f"{found['height_mm']:g} mm")

    part.features.contours = [Contour(
        contour_id="C001", is_outer=True, closed=True, simple=True,
        points=[(round(x, 1), round(y, 1)) for x, y in found["corners"]],
        area_mm2=round(_area(found["corners"]), 1),
        status="OUTLINE_FROM_A_REGION_A_REVIEWER_POINTED_AT", evidence=ev)]

    if found["holes"]:
        part.features.holes = [
            Hole(feature_id=f"H{n:03d}", diameter_mm=float(h["diameter_mm"]),
                 x_mm=h["x_mm"], y_mm=h["y_mm"], face="v",
                 coordinate_status="PLATE_DETAIL_GEOMETRY",
                 evidence=SourceEvidence(
                     page=1, extraction_method="NATIVE_VECTOR", confidence=1.0,
                     ink=h.get("ink"),
                     raw_value=f"{h['x_mm']:g} across, {h['y_mm']:g} up from "
                               f"the base of the detail pointed at, "
                               f"D{h['diameter_mm']:g}"))
            for n, h in enumerate(sorted(found["holes"],
                                         key=lambda h: (h["x_mm"], h["y_mm"])), 1)]

    _clear(part, "PLATE_OUTLINE_IS_THE_GROSS_BLANK")
    part.validation_messages.append(
        f"OUTLINE_FROM_A_REGION_A_REVIEWER_POINTED_AT: "
        f"{found['width_mm']:g} x {found['height_mm']:g} mm, "
        f"{len(found['holes'])} holes")
    if off > REGION_TOL_MM:
        part.validation_messages.append(
            f"REGION_DOES_NOT_MATCH_THE_DESIGNATION: the label states "
            f"{want_l:g} x {want_w:g} and the outline pointed at measures "
            f"{found['width_mm']:g} x {found['height_mm']:g} - confirm this "
            f"is the right detail")
    done.note(d, f"outline read from the region: {found['width_mm']:g} x "
                 f"{found['height_mm']:g} mm, {len(found['holes'])} holes")


def _settle_hole(part, d: Decision, done: Applied) -> None:
    """Move, add or remove a hole, on a reviewer's say-so.

    This is a **correction**, not an identification: it settles one hole on one
    part and teaches nothing. That distinction is why it is handled apart from
    the questions - nothing here should ever look like a rule.

    Every change keeps what it replaced. A hole that was read at one station
    and moved to another carries both, because the reading is still evidence
    even when it was wrong, and the difference between them is how anyone later
    judges whether the reader is improving.
    """
    from .fabrication_schema import Hole, SourceEvidence

    verb = d.verb
    arg = d.argument or ""

    if verb == "move":
        feature_id, _, coords = arg.partition("@")
        hole = next((h for h in part.features.holes
                     if h.feature_id == feature_id), None)
        if hole is None:
            done.ignored.append(
                f"{part.part_mark} has no hole {feature_id!r} to move")
            return
        try:
            x, y = (float(v) for v in coords.split(","))
        except ValueError:
            done.ignored.append(
                f"{part.part_mark} {feature_id}: {coords!r} is not a position")
            return
        was = (hole.x_mm, hole.y_mm)
        hole.x_mm, hole.y_mm = round(x, 1), round(y, 1)
        hole.coordinate_status = "MOVED_BY_REVIEWER"
        note = (f"was read at {was[0]:g}, {was[1]:g}"
                if None not in was else "was not placed")
        if hole.evidence and hole.evidence.raw_value:
            note += f" from: {hole.evidence.raw_value}"
        hole.block_reason = None
        part.validation_messages.append(
            f"HOLE_MOVED_BY_REVIEWER: {feature_id} to {hole.x_mm:g}, "
            f"{hole.y_mm:g} - {note}")
        done.note(d, f"moved {feature_id} to {hole.x_mm:g}, {hole.y_mm:g}")
        return

    if verb == "add":
        try:
            face, x, y, dia = arg.split(",")
            x, y, dia = float(x), float(y), float(dia)
        except ValueError:
            done.ignored.append(
                f"{part.part_mark}: {arg!r} is not face,x,y,diameter")
            return
        n = len(part.features.holes) + 1
        part.features.holes.append(Hole(
            feature_id=f"R{n:03d}", diameter_mm=dia,
            x_mm=round(x, 1), y_mm=round(y, 1), face=face.strip() or "v",
            coordinate_status="ADDED_BY_REVIEWER",
            evidence=SourceEvidence(
                page=1, extraction_method="DERIVED", confidence=1.0,
                raw_value=f"added by {d.author}: not read from the drawing")))
        part.validation_messages.append(
            f"HOLE_ADDED_BY_REVIEWER: R{n:03d} D{dia:g} at {x:g}, {y:g} "
            f"on face {face.strip() or 'v'} - this hole is not read from the "
            f"sheet and carries no drawing evidence")
        done.note(d, f"added R{n:03d} D{dia:g} at {x:g}, {y:g}")
        return

    if verb == "remove":
        before = len(part.features.holes)
        part.features.holes = [h for h in part.features.holes
                               if h.feature_id != arg]
        if len(part.features.holes) == before:
            done.ignored.append(
                f"{part.part_mark} has no hole {arg!r} to remove")
            return
        part.validation_messages.append(
            f"HOLE_REMOVED_BY_REVIEWER: {arg} - the reader placed it and a "
            f"reviewer says it is not there")
        done.note(d, f"removed {arg}")
        return

    done.ignored.append(
        f"{part.part_mark} HOLE -> {d.answered}: unrecognised correction")


def _settle_cut(part, d: Decision, done: Applied) -> None:
    """Resize or remove a clipped corner, on a reviewer's say-so.

    A correction, like a hole correction: it settles one cut on one part and
    teaches nothing. The two verbs are the two ways the reader gets a clip
    wrong, and they are different mistakes.

    ``remove`` is for a cut that is not there at all. That has happened: an
    arrowhead on a dimension line is a small triangle touching an edge, and
    seven of them were read as clips before the rule was tightened. A reviewer
    is the last check on that, so removing one has to be possible.

    ``resize`` is for a cut that is real but measured wrong - read off a
    diagonal at 19.9 where the sheet prints 20. Keeping the figure that was
    read matters as much as replacing it: the difference between them is how
    anyone later judges whether the reader is improving.
    """
    from .fabrication_schema import corner_cut_id

    verb = d.verb
    arg = d.argument or ""
    cuts = part.features.corner_cuts
    ids = {corner_cut_id(part.part_mark, c, n): (n, c)
           for n, c in enumerate(cuts, 1)}

    if verb == "remove":
        hit = ids.get(arg)
        if hit is None:
            done.ignored.append(
                f"{part.part_mark} has no corner cut {arg!r} to remove")
            return
        n, cut = hit
        part.features.corner_cuts = [c for c in cuts if c is not cut]
        part.validation_messages.append(
            f"CORNER_CUT_REMOVED_BY_REVIEWER: {arg} - the reader read a "
            f"{cut.along_mm:g} x {cut.across_mm:g} clip on the "
            f"{cut.end.lower()} {cut.corner.lower()} and a reviewer says the "
            f"corner is square")
        done.note(d, f"removed the clip {arg}")
        return

    if verb == "resize":
        cut_id, _, legs = arg.partition("@")
        hit = ids.get(cut_id)
        if hit is None:
            done.ignored.append(
                f"{part.part_mark} has no corner cut {cut_id!r} to resize")
            return
        try:
            along, across = (float(v) for v in legs.split(","))
        except ValueError:
            done.ignored.append(
                f"{part.part_mark} {cut_id}: {legs!r} is not along,across")
            return
        if along <= 0 or across <= 0:
            done.ignored.append(
                f"{part.part_mark} {cut_id}: a clip of {along:g} x {across:g} "
                f"is not a clip - remove it instead")
            return
        _n, cut = hit
        was = (cut.along_mm, cut.across_mm)
        cut.along_mm, cut.across_mm = round(along, 1), round(across, 1)
        cut.source = "REVIEWER"
        part.validation_messages.append(
            f"CORNER_CUT_RESIZED_BY_REVIEWER: {cut_id} to {cut.along_mm:g} x "
            f"{cut.across_mm:g} - was read at {was[0]:g} x {was[1]:g}")
        done.note(d, f"resized {cut_id} to {cut.along_mm:g} x {cut.across_mm:g}")
        return

    done.ignored.append(
        f"{part.part_mark} CUT -> {d.answered}: unrecognised correction")


def _settle_end_cut(part, d: Decision, done: Applied) -> None:
    """Flip or re-angle a raked end, on a reviewer's say-so.

    ``flip`` is the important one, and it answers something the reader never
    established. The rake's size is read twice over - from the end ordinates
    and from the printed callout - and the two are required to agree. Its
    *direction* is read not at all: the normal is built with a fixed sign
    because the run is the difference of two sorted ordinates and is therefore
    always positive. So which flange carries the long side is a convention the
    model inherited, and until somebody looks at the sheet it is a coin toss
    that the IFC's clipping plane nonetheless obeys.

    ``rake`` re-angles it. Offered second and expected to be rare: unlike the
    direction, the angle has corroboration behind it.
    """
    import math

    verb = d.verb
    arg = d.argument or ""
    cuts = part.features.end_cuts
    ids = {f"{part.part_mark}-END-{c.end}-{n}": c
           for n, c in enumerate(cuts, 1)}

    if verb == "flip":
        cut = ids.get(arg)
        if cut is None:
            done.ignored.append(
                f"{part.part_mark} has no raked end {arg!r} to flip")
            return
        nx, ny, nz = cut.normal
        cut.normal = (nx, ny, -nz)
        cut.source = "REVIEWER"
        part.validation_messages.append(
            f"END_CUT_DIRECTION_SET_BY_REVIEWER: {arg} leans the other way - "
            f"the {cut.angle_deg:g} deg rake was read and agreed, but which "
            f"flange carries the long side was never read from the sheet")
        done.note(d, f"flipped {arg}")
        return

    if verb == "rake":
        cut_id, _, deg = arg.partition("@")
        cut = ids.get(cut_id)
        if cut is None:
            done.ignored.append(
                f"{part.part_mark} has no raked end {cut_id!r} to re-angle")
            return
        try:
            angle = float(deg)
        except ValueError:
            done.ignored.append(
                f"{part.part_mark} {cut_id}: {deg!r} is not an angle")
            return
        if not 0.0 <= angle < 90.0:
            done.ignored.append(
                f"{part.part_mark} {cut_id}: {angle:g} deg is not a rake off "
                f"square - 0 is a saw cut and 90 is no end at all")
            return
        was = cut.angle_deg
        cut.angle_deg = round(angle, 3)
        # The plane has to follow the angle, or the model says one thing and
        # cuts another.
        a = math.radians(cut.angle_deg)
        out = 1.0 if cut.end == "FINISH" else -1.0
        sign = -1.0 if (cut.normal[2] or 0.0) <= 0.0 else 1.0
        cut.normal = (out * math.cos(a), 0.0, sign * math.sin(a))
        cut.source = "REVIEWER"
        part.validation_messages.append(
            f"END_CUT_RE_ANGLED_BY_REVIEWER: {cut_id} to {cut.angle_deg:g} deg "
            f"off square - was read at {was:g} deg")
        done.note(d, f"re-angled {cut_id} to {cut.angle_deg:g} deg")
        return

    done.ignored.append(
        f"{part.part_mark} END -> {d.answered}: unrecognised correction")


def _settle_material(part, d: Decision, done: Applied) -> None:
    """State or correct the grade, or the thickness it is read at.

    A correction, not a rule: it settles one part. Both are offered because
    neither means much alone - a grade's yield strength falls as the product
    thickens, so S355 is 355 N/mm2 at 10 mm and 315 at 90, and a thickness
    nobody read leaves the grade unconfirmable.

    A grade outside EN 10025-2 is refused rather than recorded. The point of
    asking is to end up with something the standard knows.
    """
    from .fabrication_schema import MaterialDef
    from .materials import check

    verb, arg = d.verb, (d.argument or "").strip()

    if verb == "grade":
        v = check(arg, part.thickness_mm)
        if not v.known:
            done.ignored.append(
                f"{part.part_mark} MATERIAL -> {arg!r}: {v.summary}")
            return
        was = part.material.grade if part.material else None
        part.material = MaterialDef(grade=arg, raw_text=arg,
                                    standard=v.standard, resolved=True)
        part.validation_messages.append(
            f"MATERIAL_SET_BY_REVIEWER: {arg} ({v.standard})"
            + (f" - was {was}" if was else " - the sheet stated none"))
        done.note(d, f"grade {arg}")
        return

    if verb == "thickness":
        try:
            t = float(arg)
        except ValueError:
            done.ignored.append(f"{part.part_mark}: {arg!r} is not a thickness")
            return
        if not 0.0 < t <= 400.0:
            done.ignored.append(
                f"{part.part_mark}: {t:g} mm is not a plate thickness "
                f"EN 10025-2 tabulates")
            return
        was = part.thickness_mm
        part.thickness_mm = round(t, 2)
        part.validation_messages.append(
            f"THICKNESS_SET_BY_REVIEWER: {t:g} mm"
            + (f" - was {was:g}" if was else " - none was read"))
        done.note(d, f"thickness {t:g} mm")
        return

    done.ignored.append(
        f"{part.part_mark} MATERIAL -> {d.answered}: unrecognised correction")
