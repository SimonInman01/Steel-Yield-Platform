"""Turning what the reader refused into a question a person can answer.

A validation message is written for the reader's own audit - it says what went
wrong in the reader's terms. On its own it is useless to a reviewer:

    PLATE_OUTLINE_IS_THE_GROSS_BLANK: no plate detail matched this designation

That states a fact and asks nothing. It does not say what it means for the
part, what the possibilities are, or which one the reviewer is being asked to
pick. Shown as-is it is a complaint, not a question.

So every message is translated here into three things:

* **what happened**, in the words a fabricator uses
* **what it costs** - what is wrong with the part as it stands
* **the options**, each one concrete and each one leading to a different model

An option is never "fix it". A reviewer can only answer a question they can
see the alternatives to.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Option:
    """One answer a reviewer can give, and what it would do."""

    key: str
    label: str
    detail: str = ""
    #: A box on the sheet this option refers to, so it can be shown.
    ink: tuple | None = None
    #: True where choosing this teaches a rule rather than only fixing a part.
    teaches: bool = False
    #: True where the answer is a place on the drawing rather than a choice.
    #: The reviewer drags a box round it and that box is the answer.
    picks_region: bool = False


@dataclass
class Question:
    """One thing the reader could not settle, put to a person."""

    part_mark: str
    code: str
    heading: str
    happened: str
    costs: str
    options: list[Option] = field(default_factory=list)
    raw: str = ""


#: How close a drawn detail must be to a designation to be worth offering.
#: Wide, deliberately: this is a shortlist for a person to look at, not a match.
OFFER_TOL_MM = 60.0


def _plate_candidates(part, details) -> list[Option]:
    """Details drawn on the sheet that could belong to this plate.

    Ranked by how close they are to the size the designation states, and
    offered with their measured size so the reviewer compares like with like.
    Nothing is pre-selected: on 576 the closest candidate by size turns out to
    belong to 1556, and a tool that guessed would have said so confidently.
    """
    want_l = float(part.length_mm or 0)
    want_w = float(part.width_mm or part.profile_width_mm or 0)
    scored = []
    for d in details:
        fit = abs(d["width_mm"] - want_l) + abs(d["height_mm"] - want_w)
        scored.append((fit, d))
    scored.sort(key=lambda t: t[0])

    out = []
    for fit, d in scored[:4]:
        if fit > OFFER_TOL_MM * 4:
            break
        out.append(Option(
            key=f"detail:{d['ink'][0]:.0f},{d['ink'][1]:.0f}",
            label=f"{d['width_mm']:.0f} x {d['height_mm']:.0f} mm, "
                  f"{d['holes']} holes",
            detail=f"drawn on the sheet; the designation states "
                   f"{want_l:.0f} x {want_w:.0f}",
            ink=tuple(d["ink"])))
    return out


def _for_gross_blank(part, details, raw: str) -> Question:
    want_l = float(part.length_mm or 0)
    want_w = float(part.width_mm or part.profile_width_mm or 0)
    q = Question(
        part_mark=part.part_mark, code="PLATE_OUTLINE_IS_THE_GROSS_BLANK",
        heading="Is a shape drawn for this plate?",
        happened=(
            f"The label states {part.designation}, so the plate is "
            f"{want_l:.0f} long and {want_w:.0f} wide. No detail drawn on the "
            f"sheet is that size, so the outline in the model is a plain "
            f"rectangle of those two figures."),
        costs=(
            "Any corner mitre or chamfer is missing, and the plate would be "
            "cut square. The nett area and weight are overstated by whatever "
            "was cut away."),
        raw=raw)
    q.options = _plate_candidates(part, details)
    for o in q.options:
        o.detail += " - choose this if it is this plate's detail"
    # The shortlist is only as good as what the extractor found. On 1558 it
    # found nothing near the right size while a detail sits plainly on the
    # sheet - so the reviewer has to be able to point at it rather than pick
    # from a list that does not contain it.
    q.options.append(Option(
        key="point_at_detail",
        label="Show me where it is on the drawing",
        detail="Drag a box round the detail on the sheet below. The outline "
               "is then read from there.",
        picks_region=True))
    q.options.append(Option(
        key="no_detail",
        label="No detail is drawn for this plate",
        detail="The designation's rectangle is the whole shape. The plate is "
               "square-cut and the model is already right.",
        teaches=True))
    q.options.append(Option(
        key="drawn_elsewhere",
        label="Its shape is on another drawing",
        detail="Record that this sheet does not carry it, so it is not "
               "reported again and is not released for NC from here."))
    return q


def _for_unmeasurable_chain(part, raw: str) -> Question:
    return Question(
        part_mark=part.part_mark, code="CHAIN_HAS_AN_UNMEASURABLE_GAP",
        heading="A gap in the dimension chain has no value",
        happened=("One gap between two ticks carries no printed figure and is "
                  "too small to imply a value from."),
        costs=("Every station after that gap would be wrong by the size of "
               "it, so no holes were placed on this part at all."),
        options=[
            Option(key="type_value", label="Type the missing dimension",
                   detail="What the gap should read, in mm."),
            Option(key="no_gap", label="There is no gap - the ticks are one point",
                   detail="Two ticks drawn on the same point. Fold them "
                          "together and the chain closes.", teaches=True)],
        raw=raw)


def _for_off_chain(part, raw: str) -> Question:
    return Question(
        part_mark=part.part_mark, code="CIRCLES_OFF_THE_CHAIN",
        heading="Holes are drawn that no dimension points at",
        happened=("Circles sit inside the leg of this part but their centres "
                  "do not land on any tick of its dimension chain."),
        costs=("Those holes are not in the model. The part would be cut short "
               "of holes that are plainly drawn."),
        options=[
            Option(key="identify_tick",
                   label="Show me which mark is a dimension tick",
                   detail="If the chain's ticks are drawn differently on this "
                          "sheet, naming one teaches every future sheet.",
                   teaches=True),
            Option(key="place_by_geometry",
                   label="Place them where they are drawn",
                   detail="Use the circle positions and record that they were "
                          "not confirmed by a printed dimension."),
            Option(key="not_holes", label="They are not holes",
                   detail="Centre marks or another feature.", teaches=True)],
        raw=raw)


def _for_shared_point(part, raw: str) -> Question:
    return Question(
        part_mark=part.part_mark, code="HOLE_CALLOUTS_SHARE_A_POINT",
        heading="Two hole sizes claim the same position",
        happened="Two diameter callouts point at one tick of the chain.",
        costs="Neither was used, so that position has no hole in the model.",
        options=[Option(key="pick_diameter", label="Say which diameter it is"),
                 Option(key="two_holes", label="They are two holes, not one",
                        detail="Both are real and sit at positions the chain "
                               "does not separate.")],
        raw=raw)


def _for_scale_disagreement(part, raw: str) -> Question:
    return Question(
        part_mark=part.part_mark, code="CHAIN_SEGMENTS_DISAGREE",
        heading="A printed dimension does not fit the space it is drawn over",
        happened=("A segment's printed value disagrees with the length its "
                  "own tick spacing spans, beyond what rounding explains."),
        costs=("The chain was refused, so the part kept its profile and lost "
               "its holes."),
        options=[
            Option(key="value_is_right",
                   label="The printed value is correct",
                   detail="The view is shortened there. Accept the value and "
                          "exclude the segment from the scale."),
            Option(key="retype",
                   label="The value was misread - type it",
                   detail="Correcting the glyph shape as well fixes it "
                          "everywhere that shape appears.", teaches=True)],
        raw=raw)


def _for_no_mark(part, raw: str) -> Question:
    return Question(
        part_mark=part.part_mark, code="NO_MARK_OF_ITS_OWN",
        heading="This piece has no mark, only a section",
        happened=("Neither a Poz nor an assembly balloon sits beside this "
                  "label, so the piece is named by its section."),
        costs=("Two pieces of the same section cannot be told apart, and the "
               "duplicate-mark check cannot see them."),
        options=[
            Option(key="identify_mark", label="Point at its mark on the sheet",
                   detail="Teaches how this issuer marks a piece.", teaches=True),
            Option(key="type_mark", label="Type the mark"),
            Option(key="unmarked", label="The piece is genuinely unmarked",
                   detail="Some sheets mark by section alone.", teaches=True)],
        raw=raw)


def _for_maybe_assembly(part, siblings, raw: str) -> Question:
    """Is this mark a thing that gets built, or a piece that gets cut?

    Asked before anything about the piece's shape, because the answer changes
    what the other questions even mean. An assembly's main plate is drawn in
    the assembly view and not as an isolated detail, so "no detail matched this
    designation" is the expected state for an assembly and a defect for a
    standalone plate. Asked the other way round - and it was - the reviewer is
    being asked about geometry before anyone has established what kind of thing
    they are looking at.
    """
    q = Question(
        part_mark=part.part_mark, code="MARK_MAY_BE_AN_ASSEMBLY",
        heading=f"Does {part.part_mark} hold other parts?",
        happened=(
            f"{part.part_mark} has {len(part.part_mark)} digits. By the "
            f"marking convention recorded for this issuer that makes it an "
            f"assembly mark - a thing that gets built - and "
            f"{part.designation} beside it would be the material it is built "
            f"from rather than a plate to be cut on its own. "
            f"This asks only what sits under {part.part_mark}. Nothing sits "
            f"above it either way: every mark on this sheet is top level, so "
            f"an assembly mark naming a single plate is perfectly normal."),
        costs=(
            "Modelled flat it has no parts under it, and nothing on the sheet "
            "says which pieces belong together. Every other question about "
            "this mark depends on the answer to this one."),
        raw=raw)

    # A sub-plate of an assembly is the same length as the assembly. Checked,
    # not assumed: 576 is 429 long and so is 1556, 577 is 372 and so is 1557 -
    # which is the pair the fabricator pointed at.
    same = [b for b in siblings
            if b.part_mark != part.part_mark
            and b.length_mm is not None
            and part.length_mm is not None
            and abs(b.length_mm - part.length_mm) < 0.5]
    for b in same:
        q.options.append(Option(
            key=f"assembly_holding:{b.part_mark}",
            label=f"An assembly holding {b.part_mark}",
            detail=f"{b.designation} - the same {b.length_mm:g} mm length, so "
                   f"it sits along this one",
            teaches=True))
    q.options.append(Option(
        key="assembly_other",
        label="Yes - it holds something else",
        detail="Type the marks it holds, separated by spaces.", teaches=True))
    q.options.append(Option(
        key="standalone_plate",
        label="No - nothing is built onto it",
        detail="An assembly mark naming a single plate. Its shape should then "
               "be detailed somewhere, so the outline question still stands.",
        teaches=True))
    return q


#: A question that has to be answered before the others on the same part make
#: sense. Identity before geometry.
BLOCKS_THE_REST = "MARK_MAY_BE_AN_ASSEMBLY"


_HANDLERS = {
    "MARK_MAY_BE_AN_ASSEMBLY": _for_maybe_assembly,
    "PLATE_OUTLINE_IS_THE_GROSS_BLANK": _for_gross_blank,
    "CHAIN_HAS_AN_UNMEASURABLE_GAP": _for_unmeasurable_chain,
    "CIRCLES_OFF_THE_CHAIN": _for_off_chain,
    "HOLE_CALLOUTS_SHARE_A_POINT": _for_shared_point,
    "NO_MARK_OF_ITS_OWN": _for_no_mark,
    "HOLES_DRAWN_BUT_NOT_PLACED": _for_off_chain,
    "HOLE_AT_THE_VERY_END": _for_off_chain,
}


def questions_for(part, details=None, siblings=None) -> list[Question]:
    """Every open question on one part, each with its options.

    Where one question decides what the others mean, only that one is asked.
    Handing a reviewer a question about a plate's outline next to a question
    about whether the thing is a plate at all invites them to answer the
    second first and then find the answer no longer applies.
    """
    out = []
    for raw in part.open_questions:
        code = raw.split(":", 1)[0].strip()
        fn = _HANDLERS.get(code)
        if fn is None:
            out.append(Question(
                part_mark=part.part_mark, code=code,
                heading="Something the reader could not settle",
                happened=raw, costs="",
                options=[Option(key="acknowledge", label="Noted - leave as it is")],
                raw=raw))
        elif fn is _for_gross_blank:
            out.append(fn(part, details or [], raw))
        elif fn is _for_maybe_assembly:
            out.append(fn(part, siblings or [], raw))
        else:
            out.append(fn(part, raw))

    blocking = [q for q in out if q.code == BLOCKS_THE_REST]
    return blocking if blocking else out


def as_dict(q: Question) -> dict:
    return {"part": q.part_mark, "code": q.code, "heading": q.heading,
            "happened": q.happened, "costs": q.costs, "raw": q.raw,
            "options": [{"key": o.key, "label": o.label, "detail": o.detail,
                         "ink": list(o.ink) if o.ink else None,
                         "teaches": o.teaches, "picks_region": o.picks_region}
                        for o in q.options]}
