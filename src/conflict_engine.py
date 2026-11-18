"""Stage 6 - conflict detection and resolution.

Two numbers only conflict when they describe the *same* semantic measurement.
Different measurements that happen to differ (member length vs assembly envelope)
are reconciled, not averaged. Conflicts are resolved strictly by the authority
hierarchy; values are never averaged and OCR confidence is never authority.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

from .fabrication_schema import (
    AUTHORITY_RANK,
    Assembly,
    Conflict,
    ProfileDef,
    Resolution,
)

MASS_TOL_REL = 0.02          # schedule masses are rounded to 0.1 kg
LENGTH_TOL_MM = 0.5

#: A plate thickness is a stock size and is exact; a length is printed rounded to
#: the millimetre. The excess is the difference of two such lengths, so a reading
#: built from exact plate thicknesses may still miss it by half a millimetre from
#: each - which is precisely B8, B10 and B12, all wanting 19 mm against two 10 mm
#: plates. Nothing wider is granted: two plates cannot explain 18 or 22.
ROUNDED_LENGTH_TOL_MM = 1.0

# A general note is scoped. "Plates and sections S235JR, hollow sections S355J2H"
# must not be read as applying S355J2H to an IPE. Hollow patterns are tested first
# so a compound word such as "kokerprofielen" cannot be captured as "profielen".
_SCOPE_PATTERNS: tuple[tuple[str, str], ...] = (
    ("HOLLOW", r"\b(?:koker\w*|buis\w*|hollow\w*|tube\w*|rhs|shs|chs)\b"),
    ("OPEN", r"\b(?:plat\w*|profiel\w*|plate\w*|section\w*|flat\w*|beam\w*)\b"),
)
_GRADE_RE = re.compile(r"\bS\s?(?:235|275|355|420|460)[A-Z0-9]{0,4}\b")
_HOLLOW_FAMILIES = {"RHS", "SHS", "CHS", "TUBE", "HOL", "COLDFORMED", "HOTFINISHED"}


def part_material_scope(profile: ProfileDef | None) -> str | None:
    """Which clause of a scoped material note governs this part."""
    if profile is None or not profile.family:
        return None
    fam = profile.family.upper()
    if fam in _HOLLOW_FAMILIES:
        return "HOLLOW"
    return "OPEN"


def parse_scoped_note_grades(notes: list[str]) -> list[tuple[str, str | None, str]]:
    """Return ``(grade, scope, note_text)`` for every grade mentioned in the notes.

    Notes are read in document order and the scope carries forward across spans, so
    a continuation line that names a grade without repeating its scope still binds
    to the clause it belongs to. A grade with no preceding scope gets ``None`` and
    is treated as unscoped.
    """
    out: list[tuple[str, str | None, str]] = []
    current: str | None = None

    for note in notes:
        if not _GRADE_RE.search(note) and not any(
            re.search(p, note, re.IGNORECASE) for _s, p in _SCOPE_PATTERNS
        ):
            continue

        markers: list[tuple[int, int, str]] = []
        for scope, pattern in _SCOPE_PATTERNS:
            for m in re.finditer(pattern, note, re.IGNORECASE):
                markers.append((m.start(), m.end(), scope))
        # Drop a marker that falls inside another marker's word span.
        kept = [
            mk for mk in markers
            if not any(o is not mk and o[0] <= mk[0] and mk[1] <= o[1] and
                       (o[1] - o[0]) > (mk[1] - mk[0]) for o in markers)
        ]
        kept.sort()

        for gm in _GRADE_RE.finditer(note):
            preceding = [mk for mk in kept if mk[0] < gm.start()]
            scope = preceding[-1][2] if preceding else current
            out.append((gm.group(0).replace(" ", ""), scope, note))
        if kept:
            current = kept[-1][2]
    return out


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def resolve_by_authority(conflict_id: str, semantic_key: str, description: str,
                         candidates: list[dict]) -> Conflict:
    """Pick the highest-authority candidate. Equal authority -> REQUIRES_REVIEW."""
    ranked = sorted(candidates, key=lambda c: AUTHORITY_RANK.get(c["authority"], 99))
    best = ranked[0]
    tie = len(ranked) > 1 and AUTHORITY_RANK.get(ranked[1]["authority"], 99) == AUTHORITY_RANK.get(best["authority"], 99)

    c = Conflict(
        conflict_id=conflict_id,
        semantic_key=semantic_key,
        description=description,
        candidates=candidates,
        timestamp=_now(),
    )
    if tie:
        c.resolution = Resolution.REQUIRES_REVIEW
        c.rule_applied = "EQUAL_AUTHORITY_NO_AUTOMATIC_RESOLUTION"
        c.blocks_nc = True
    else:
        c.resolution = Resolution.RESOLVED_BY_RULE
        c.resolved_value = best["value"]
        c.rule_applied = (
            f"AUTHORITY_HIERARCHY: {best['authority']}"
            f"(rank {AUTHORITY_RANK.get(best['authority'], 99)}) governs over "
            + ", ".join(f"{o['authority']}(rank {AUTHORITY_RANK.get(o['authority'], 99)})" for o in ranked[1:])
        )
        c.blocks_nc = False
    return c


def check_material_note_vs_schedule(assembly: Assembly,
                                    note_grades: list[tuple[str, str | None, str]]) -> list[Conflict]:
    """A general note must not silently override a per-part schedule grade.

    Only the clause whose scope covers the part is compared, so a hollow-section
    grade is never held against a rolled I section or a plate.
    """
    out: list[Conflict] = []
    n = 0
    for part in assembly.parts:
        if not part.material:
            continue
        scope = part_material_scope(part.profile)
        seen: set[str] = set()
        for grade, note_scope, note_text in note_grades:
            if note_scope is not None and scope is not None and note_scope != scope:
                continue
            if grade.upper() == part.material.grade.upper() or grade.upper() in seen:
                continue
            seen.add(grade.upper())
            n += 1
            out.append(resolve_by_authority(
                conflict_id=f"CONF-MAT-{assembly.assembly_mark}-{part.part_mark}-{n:02d}",
                semantic_key=f"{part.part_mark}|material_grade",
                description=(
                    f"Part {part.part_mark} ({part.profile.designation if part.profile else '?'}) "
                    f"is scheduled as {part.material.grade}, but the general note clause scoped to "
                    f"{note_scope or 'UNSCOPED'} sections states {grade}."
                ),
                candidates=[
                    {"authority": "SCHEDULE", "value": part.material.grade,
                     "source": "part schedule row",
                     "evidence": part.material.evidence.source_object_ids},
                    {"authority": "GENERAL_NOTE", "value": grade,
                     "source": note_text,
                     "evidence": []},
                ],
            ))
    return out


def _nearest_end_plate_note(plates, excess: float) -> str:
    """How far the excess sits from the closest end-plate reading.

    A residual a millimetre or two off the plates is a different question from
    one nothing explains, and on this drawing set it is the common case: B8, B10
    and B12 all want 19 mm against two 10 mm plates.
    """
    best = None
    for i, a in enumerate(plates):
        ta = float(a.thickness_mm)
        for k in (1, 2):
            cand = (abs(k * ta - excess), k * ta,
                    f"{k} x {a.part_mark} @ {ta:g} mm")
            if best is None or cand[0] < best[0]:
                best = cand
        for b in plates[i + 1:]:
            tb = float(b.thickness_mm)
            cand = (abs(ta + tb - excess), ta + tb,
                    f"{a.part_mark} @ {ta:g} mm + {b.part_mark} @ {tb:g} mm")
            if best is None or cand[0] < best[0]:
                best = cand
    if best is None:
        return ""
    gap, total, how = best
    if gap > 5.0:
        return ""
    over = "over" if total > excess else "short of"
    return (f" The closest end-plate reading is {how} = {total:g} mm, "
            f"{gap:g} mm {over} the residual - a drawing question, not a "
            f"missing part.")


def _printed_envelope_breakdown(texts, member: float, envelope: float
                                ) -> tuple[list[float], str] | None:
    """The envelope broken down as the sheet itself prints it.

    Inferring the breakdown from the schedule asks which plates *could* account
    for the excess. The sheet usually answers it outright: B13 prints
    ``10 | 5795 | 10`` under an assembly length of 5815, and the whole C family
    prints ``20 | 5785 | 12`` under 5817 - a 20 mm plate at one end and a 12 mm
    one at the other, which no subset of that schedule's plates reproduces,
    because the 12 mm part is not in it.

    A run is accepted only where exactly one of its segments is the member
    itself. That is the chain describing this member end to end, rather than a
    row of numerals that happens to add up.
    """
    rows: dict[tuple, list[tuple[float, float]]] = {}
    for t in texts:
        raw = (getattr(t, "text", "") or "").strip().replace(",", ".")
        if not re.fullmatch(r"\d+(\.\d+)?", raw):
            continue
        key = (bool(getattr(t, "vertical", False)),
               round(getattr(t, "cy", 0.0) / 14.0))
        rows.setdefault(key, []).append((getattr(t, "cx", 0.0), float(raw)))

    for row in rows.values():
        values = [v for _x, v in sorted(row)]
        # A member has two ends, so the run is two or three segments. Two is
        # enough here where it is not enough for a hole chain, because one of
        # them has to be the member's own length - two numerals summing to the
        # envelope, one of which is the member, is not a coincidence. SP8 prints
        # exactly that: 288 | 7 under an assembly length of 295.
        for i in range(len(values)):
            for j in range(i + 1, min(i + 2, len(values) - 1) + 1):
                run = values[i:j + 1]
                if abs(sum(run) - envelope) > ROUNDED_LENGTH_TOL_MM:
                    continue
                body = [k for k, v in enumerate(run)
                        if abs(v - member) <= ROUNDED_LENGTH_TOL_MM]
                if len(body) != 1:
                    continue
                ends = [v for k, v in enumerate(run) if k != body[0]]
                where = "one at each end" if len(ends) == 2 else "at one end"
                return ends, (" + ".join(f"{v:g} mm" for v in ends) + f" ({where})")
    return None


def _shape_of(part) -> tuple:
    """What a mark promises the shop: the piece it will make.

    Deliberately the *made* thing and not the whole record - the profile, the
    length, the plate size and every hole. Two rows differing only in a note or
    an evidence id are one part described twice; two differing in a hole are two
    parts.
    """
    prof = part.profile.designation if part.profile else None
    holes = tuple(sorted(
        (round(h.x_mm, 1) if h.x_mm is not None else None,
         round(h.y_mm, 1) if h.y_mm is not None else None,
         round(h.diameter_mm, 1) if h.diameter_mm is not None else None)
        for h in part.features.holes))
    return (prof,
            round(part.manufacturing_length_mm, 1)
            if part.manufacturing_length_mm is not None else None,
            round(part.thickness_mm, 1) if part.thickness_mm is not None else None,
            round(part.width_mm, 1) if part.width_mm is not None else None,
            holes)


def _differ(a: tuple, b: tuple) -> list[str]:
    names = ("profile", "length", "thickness", "width", "holes")
    out = []
    for name, x, y in zip(names, a, b):
        if x == y:
            continue
        if name == "holes":
            out.append(f"holes ({len(x)} vs {len(y)}, and not in the same places)"
                       if len(x) != len(y) else
                       f"holes ({len(x)} each, but not the same ones)")
        else:
            out.append(f"{name} ({x} vs {y})")
    return out


def check_duplicate_marks(project) -> list[Conflict]:
    """One mark, one part. Two pieces wearing the same mark is a conflict.

    A mark is an instruction to the shop: make this many of *this* piece. If two
    rows share a mark and describe different steel, whoever reads it makes some
    number of one of them and none of the other, and the error is only found on
    site when the second one will not fit.

    Reported by the fabricator on drawing 00007662, where two pieces are both
    marked 552 while carrying different plates - 1552 on one and 1553 on the
    other - and so are drilled differently. Their words: not typical detailing,
    and normally the second would be given a unique mark.

    This is not resolvable by rule. Nothing on the sheet says which piece the
    mark means, so it is raised for review and it blocks release: making the
    wrong one is worse than making neither.
    """
    seen: dict[str, list] = {}
    for _asm, part in project.all_parts():
        mark = (part.part_mark or "").strip()
        if mark:
            seen.setdefault(mark, []).append(part)

    out: list[Conflict] = []
    for mark, parts in sorted(seen.items()):
        if len(parts) < 2:
            continue
        shapes = [(_shape_of(p), p) for p in parts]
        first = shapes[0][0]
        clashing = [(sh, p) for sh, p in shapes[1:] if sh != first]
        if not clashing:
            continue                      # the same piece listed twice
        why = "; ".join(_differ(first, clashing[0][0])) or "differing geometry"
        out.append(Conflict(
            conflict_id=f"CONF-MARK-{mark}",
            semantic_key=f"{mark}|duplicate_mark",
            description=(
                f"{len(parts)} parts are marked {mark}, and they are not the same "
                f"piece - they differ in {why}. A mark tells the shop to make so "
                f"many of one piece, so the shop would make some number of one of "
                f"these and none of the other. Normally the second would carry its "
                f"own mark."
            ),
            candidates=[
                {"authority": "DRAWING", "value": str(sh),
                 "source": f"part row {n + 1} marked {mark}"}
                for n, (sh, _p) in enumerate(shapes)
            ],
            resolution=Resolution.REQUIRES_REVIEW,
            rule_applied="ONE_MARK_ONE_PART",
            blocks_nc=True,
        ))
        for _sh, part in parts and shapes:
            part.validation_messages.append(
                f"DUPLICATE_MARK: {len(parts)} parts are marked {mark} and differ "
                f"in {why}")
    return out


def reconcile_assembly_length(assembly: Assembly, texts=()
                              ) -> tuple[Conflict | None, list[str]]:
    """Member manufacturing length vs assembly envelope length.

    These are different measurements. If the envelope equals the member length
    plus proven end-plate thicknesses, it is a reconciliation, not a conflict.

    What the sheet prints is tried first and the schedule second. A printed chain
    states the breakdown; a schedule only offers thicknesses to choose among, and
    choosing is where a reading goes wrong.
    """
    msgs: list[str] = []
    main = assembly.main_part
    if not main or main.manufacturing_length_mm is None or assembly.overall_length_mm is None:
        return None, msgs

    member = main.manufacturing_length_mm
    envelope = assembly.overall_length_mm
    if abs(envelope - member) <= LENGTH_TOL_MM:
        msgs.append(f"Assembly envelope equals member length ({member:g} mm); no end additions.")
        return None, msgs

    # Only plates on the member ends extend the envelope; cleats, stiffeners and
    # gussets sit within it. Summing every plate in the assembly overstates the
    # addition badly once an assembly carries more than two end plates, so the
    # correct question is which *subset* accounts for the excess.
    excess = envelope - member
    plates = [
        p for p in assembly.parts
        if p.part_type == "PLATE" and p.thickness_mm and p is not main
    ]

    # What the sheet prints, before anything is inferred from the schedule.
    printed = _printed_envelope_breakdown(texts, member, envelope)
    if printed:
        ends, how = printed
        msgs.append(
            f"Length reconciliation PASS: {member:g} + {sum(ends):g} = "
            f"{envelope:g} mm, printed on the sheet as {how}. Member "
            f"manufacturing length and assembly envelope length are distinct "
            f"measurements - stored separately, never averaged."
        )
        return None, msgs
    explanations: list[tuple[float, str]] = []
    for p in plates:
        t = float(p.thickness_mm)
        qty = p.quantity_per_assembly or 0
        for k in (1, 2):
            if k <= max(qty, 1) and abs(k * t - excess) <= ROUNDED_LENGTH_TOL_MM:
                ends = "both ends" if k == 2 else "one end"
                explanations.append((k * t, f"{k} x {p.part_mark} @ {t:g} mm ({ends})"))

    # The two ends need not carry the same plate: B24 is 10 mm at one end and
    # 8 mm at the other, C13 a 20 mm base plate under a 12 mm cap. Searching one
    # mark at a time missed every mixed pair - seventeen of the thirty-two on
    # the MERK set.
    for i, a in enumerate(plates):
        for b in plates[i + 1:]:
            ta, tb = float(a.thickness_mm), float(b.thickness_mm)
            if abs(ta + tb - excess) <= ROUNDED_LENGTH_TOL_MM:
                explanations.append((
                    ta + tb,
                    f"{a.part_mark} @ {ta:g} mm + {b.part_mark} @ {tb:g} mm "
                    f"(one at each end)"))
    # Two plate types of equal thickness explain the excess identically; that is
    # one physical reading, not an ambiguity worth blocking on.
    distinct = {round(v, 3) for v, _ in explanations}

    if explanations and len(distinct) == 1:
        total, how = explanations[0]
        # The thickness is what the reconciliation turns on; which mark supplies
        # it is a different question and not one this answers. B8 carries seven
        # plate marks all at 10 mm, and naming every pairing of them printed
        # twenty-two readings of a single physical fact.
        readings = sorted({h for _v, h in explanations})
        thicknesses = sorted({round(float(p.thickness_mm), 3) for p in plates
                              if any(p.part_mark in h for h in readings)})
        if len(readings) > 2 and len(thicknesses) == 1:
            alt = (f"a {thicknesses[0]:g} mm plate at each end; the schedule "
                   f"offers {len(set(m for m in (p.part_mark for p in plates) if m))} "
                   f"marks at that thickness, and which two are the end plates is "
                   f"not decided here")
        else:
            alt = "; ".join(readings)
        drift = ("" if abs(total - excess) <= LENGTH_TOL_MM else
                 f" The two lengths are printed rounded, so the reading is "
                 f"{abs(total - excess):g} mm off the residual.")
        msgs.append(
            f"Length reconciliation PASS: {member:g} + {total:g} = {envelope:g} mm, "
            f"accounted for by {alt}.{drift} Member manufacturing length and assembly "
            f"envelope length are distinct measurements - stored separately, never "
            f"averaged. Plates not on the member ends do not extend the envelope."
        )
        return None, msgs

    return Conflict(
        conflict_id=f"CONF-LEN-{assembly.assembly_mark}",
        semantic_key=f"{assembly.assembly_mark}|length_reconciliation",
        description=(
            f"Assembly envelope {envelope:g} mm exceeds main member {member:g} mm by "
            f"{excess:g} mm, and no plate in the assembly accounts for that at one or "
            f"both ends (thicknesses available: "
            f"{', '.join(f'{p.part_mark}@{p.thickness_mm:g}' for p in plates) or 'none'})."
            + _nearest_end_plate_note(plates, excess)
            + (f" Ambiguous readings: {'; '.join(h for _v, h in explanations)}."
               if explanations else "")
        ),
        candidates=[
            {"authority": "SCHEDULE", "value": member, "source": "main member manufacturing length"},
            {"authority": "SCHEDULE", "value": envelope, "source": "assembly overall length"},
        ],
        resolution=Resolution.REQUIRES_REVIEW,
        rule_applied="LENGTH_CHAIN_RESIDUAL_NONZERO",
        timestamp=_now(),
        blocks_nc=True,
    ), msgs


def check_mass(assembly: Assembly) -> list[str]:
    """Cross-validate schedule masses against catalogue/geometry-derived masses."""
    msgs: list[str] = []
    for part in assembly.parts:
        if part.mass_kg is None or part.mass_kg_computed is None:
            continue
        ref = max(part.mass_kg, 1e-9)
        rel = abs(part.mass_kg_computed - part.mass_kg) / ref
        verdict = "PASS" if rel <= MASS_TOL_REL else "REVIEW"
        msgs.append(
            f"Mass check {part.part_mark}: schedule {part.mass_kg:g} kg vs computed "
            f"{part.mass_kg_computed:.2f} kg ({rel * 100:.2f}% delta) -> {verdict}"
        )
        if verdict == "REVIEW":
            part.validation_messages.append(
                f"MASS_MISMATCH schedule={part.mass_kg:g} computed={part.mass_kg_computed:.2f}"
            )
    if assembly.total_mass_kg is not None and assembly.total_mass_kg_computed is not None:
        ref = max(assembly.total_mass_kg, 1e-9)
        rel = abs(assembly.total_mass_kg_computed - assembly.total_mass_kg) / ref
        msgs.append(
            f"Mass check {assembly.assembly_mark} total: schedule {assembly.total_mass_kg:g} kg vs "
            f"computed {assembly.total_mass_kg_computed:.2f} kg ({rel * 100:.2f}% delta) -> "
            f"{'PASS' if rel <= MASS_TOL_REL else 'REVIEW'}"
        )
    return msgs
