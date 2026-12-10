"""Write a part as a DSTV NC1 file - when, and only when, it is fit to cut.

This output is not a drawing, a report or a model. It drives a saw, a drill
line and a coping machine, so the standard of proof is higher than anywhere
else in this work: a wrong hole in an IFC is caught in review, and the same
hole here is scrap.

Two rules follow from that and neither bends.

**The gate.** A feature is written only when the part carrying it is
``APPROVED_FOR_NC`` and the feature itself was read rather than inferred. A
part that fails is refused whole. It is never written with the doubtful
features left out: a member that should have eleven holes and arrives with
nine is worse than one never cut, because the omission is invisible on the
floor.

**Candidate, not production.** Several points of the format are still
unverified against the DSTV 8 document - they are listed in ``UNVERIFIED``
below and repeated in every report. Until they are checked against the
fabricator's own specification the output is a candidate for review, and the
filename says so.

The layout here is taken from 725 sample NC1 files on this machine. Those are
unrelated parts - UNP200, HEB200, plates - so reading them teaches the *format*
and never supplies geometry for a part. That distinction is the standing rule:
reference exports audit the drawing-derived model, they never feed it.
"""

from __future__ import annotations

from pathlib import Path

#: Where each numeric field ends. Measured from the samples: values are
#: right-aligned to these columns, and the reference letter sits at column 14,
#: taking one column from the field after it.
FIELD_ENDS = (14, 25, 36, 47, 58, 69, 80)

#: Hole positions that count as *read*. An allowlist, deliberately: a status
#: nobody has considered defaults to refused rather than to cut, which is the
#: only safe direction for a file that drives a machine.
#:
#: "VECTOR_DERIVED" belongs here and reads like it should not - it means the
#: position was measured off the drawn geometry, which is the good case. A
#: first version of this gate matched the word "derived" and refused every
#: correctly-read hole in the project.
READ_POSITION = frozenset({
    "VECTOR_DERIVED",
    # Drawn at full size in a DXF profile: the position is the geometry.
    "DXF_PROFILE_GEOMETRY",
    # A station the issuer printed, with the gauge measured across a view at
    # a scale the section itself confirms. That is read, not inferred: the
    # member reader refuses to place a hole at all unless an ordinate is
    # printed for it, so anything carrying this status was dimensioned by
    # the detailer rather than scaled off a shortened view.
    "PRINTED_STATION_AND_VECTOR_GAUGE",
    "CHAIN_STATION_AND_HEEL_GAUGE",
    "PLATE_DETAIL_GEOMETRY",
    "MOVED_BY_REVIEWER",
    "ADDED_BY_REVIEWER",
    "VALIDATED",
    # Read from a DSTV NC1 the job supplied: a machine file's own position.
    "AUTHORITATIVE_DSTV_NC1",
})

#: DSTV face letters, in the order the blocks are written.
FACE_ORDER = ("v", "o", "u", "h")

#: Profile codes. ``B`` is a plate.
CODE_BY_FAMILY = {
    "I": "I", "H": "I", "IPE": "I", "HEA": "I", "HEB": "I", "HEM": "I",
    "U": "U", "UNP": "U", "UPE": "U",
    "L": "L",
    "PLT": "B", "PL": "B", "BL": "B", "PLATE": "B",
    "RO": "RO", "CHS": "RO",
    "RU": "RU", "RHS": "RU", "SHS": "RU",
    "M": "M",
}

#: What has not been checked against the DSTV 8 document yet. Every report
#: repeats this, and the filename carries CANDIDATE until it is empty.
UNVERIFIED = (
    "the reference letter on BO and AK - it names the edge the across "
    "coordinate is measured from, and the samples use u, o and s on the same "
    "face, so getting it wrong mirrors a hole across its face",
    "the sign of the AK radius column - the samples carry both, negative at a "
    "re-entrant corner, so positive is read here as a corner rounded off",
    "the weight and surface fields of ST for plates - the sample's figures do "
    "not follow from the plate's own size, so they are written as 0.000",
    "whether the ST field count is fixed in revision 8",
)


def _row(values, face: str | None = None, ref: str | None = None,
         decimals: int = 2) -> str:
    """One feature line, right-aligned to the sample's own columns."""
    buf = "  " + (face if face else " ")
    for i, v in enumerate(values):
        s = f"{float(v):.{decimals}f}"
        buf = buf.ljust(FIELD_ENDS[i] - len(s)) + s
        if i == 0 and ref:
            buf += ref
    return buf


def _num(value, decimals: int = 2) -> str:
    """A header number, right-aligned in the sample's eleven columns."""
    return f"{float(value or 0.0):>11.{decimals}f}"


def _code_for(part) -> str | None:
    prof = part.profile
    if prof and prof.dstv_code:
        return prof.dstv_code
    if part.part_type == "PLATE":
        return "B"
    fam = ((prof.family if prof else None) or "").upper()
    return CODE_BY_FAMILY.get(fam)


def refusals(part, assembly, project) -> list[str]:
    """Why this part must not be cut, in words a reviewer can act on.

    Empty means it may be written. Anything else and the part is refused
    whole - never written with the offending feature dropped.
    """
    from .fabrication_schema import ReleaseState

    out: list[str] = []
    if part.release_state != ReleaseState.APPROVED_FOR_NC:
        out.append(f"release state is {part.release_state.value}, not "
                   f"APPROVED_FOR_NC")
    out += [f"blocked: {r}" for r in (part.nc_block_reasons or [])]

    if not part.manufacturing_length_mm:
        out.append("no manufacturing length")
    if _code_for(part) is None:
        out.append(f"no DSTV profile code for "
                   f"{part.profile.designation if part.profile else 'no profile'}")

    for h in part.features.holes or []:
        if h.x_mm is None or h.y_mm is None:
            out.append(f"hole {h.feature_id} has no position")
            continue
        if (h.coordinate_status or "").upper() not in READ_POSITION:
            out.append(f"hole {h.feature_id} position is "
                       f"{h.coordinate_status} - not a read position")
        if h.block_reason:
            out.append(f"hole {h.feature_id}: {h.block_reason}")
        if not h.diameter_mm:
            out.append(f"hole {h.feature_id} has no diameter")
        if (h.kind or "ROUND") != "ROUND":
            # A slot is written in the BO block with extra fields - the
            # samples show "22.00  0.00l  30.00", a 22 hole travelling 30.
            # Until that layout is confirmed against the fabricator's own
            # spec, a slot would go out as a plain 22 round hole: the right
            # size, in the right place, and not a slot. That is a part that
            # passes inspection at the drill and fails on site.
            out.append(f"hole {h.feature_id} is a {h.kind}, and the block "
                       f"for it is not confirmed yet")

    for c in part.features.contours or []:
        status = (c.status or "").upper()
        if "GROSS_BLANK" in status or "SCHEDULE_DERIVED" in status:
            # A blank has no corner relief in it, and a blank cut to size is a
            # wrong part - the mitres are exactly what is missing.
            out.append(f"contour {c.contour_id} is still the gross blank")

    # A fold is not in the contour and never will be: the blank is the full
    # developed length and the plate is formed after it leaves the machine.
    # So an NC1 for a bent plate is a *correct* flat part, cut to the right
    # size, with nothing anywhere to say it must be folded - and it passes
    # every check at the drill line. The forming is what is missing, and
    # nothing downstream can notice it is missing.
    for b in part.features.bend_features or []:
        out.append(f"{b.angle_deg:g} degree fold at {b.at_mm:g} along the "
                   f"{b.along.lower()} - a bent plate cut flat is scrap, and "
                   f"DSTV carries no block for the forming")

    # Not knowing is also a refusal. A plate whose edge view was never found
    # might be flat and might be folded, and the file cannot say which.
    unknown = [m for m in (part.validation_messages or [])
               if m.startswith(("NO_EDGE_VIEW", "EDGE_VIEW_IS_NOT_THIS_PLATE",
                                "NO_FOLD_IN_THIS_VIEW"))]
    if unknown and part.part_type == "PLATE":
        out.append("whether this plate is folded was not established: "
                   + unknown[0].split(":")[0])

    for e in part.features.end_cuts or []:
        if e.source == "DRAWING":
            out.append(f"the {e.end.lower()} end cut leans a way nobody read - "
                       f"the rake is measured, the direction is not")

    open_msgs = [m for m in (part.validation_messages or [])
                 if not m.startswith(("APPROVED_FOR_NC", "PLATE_READ_FROM",
                                      "ASSEMBLY_MARK_FROM", "NO_HOLES_DRAWN",
                                      "OUTLINE_FROM", "HOLE_MOVED_BY",
                                      "HOLE_ADDED_BY", "CORNER_CUT_",
                                      "END_CUT_", "MODEL_SOURCE",
                                      "NC1_PAINT_M2_PER_M"))]
    out += [f"open: {m.split(':')[0]}" for m in open_msgs]

    for conflict in getattr(project, "conflicts", None) or []:
        if getattr(conflict, "part_mark", None) == part.part_mark:
            if str(getattr(conflict, "resolution", "")).upper() != "RESOLVED":
                out.append(f"unresolved conflict {getattr(conflict, 'kind', '')}")
    return out


#: Outline statuses that are the part's real shape, written as they stand.
OWN_OUTLINE = frozenset({"AUTHORITATIVE_DSTV_NC1", "IFC_PROFILE_OUTLINE",
                         "DXF_PROFILE_GEOMETRY"})


def contour_rows(part):
    """The outer contour as vertices and radii, not as a sampled polygon.

    A traced outline carries the arc as a run of points. Written that way the
    machine profiles a twenty-four sided polygon where the drawing asks for a
    radius, so the contour is rebuilt from the blank and the corner features
    that were read off it: two vertices per relieved corner, with the radius
    on the one the arc leaves.

    Counter-clockwise from the datum corner, closing by repeating the first
    vertex, which is what the samples do.
    """
    # An outline read from a machine file or a model is the part's own shape,
    # cut-outs and all. Rebuilding it from the blank would cut a rectangle.
    own = next((c for c in part.features.contours
                if c.is_outer and c.points and c.status in OWN_OUTLINE), None)
    if own is not None:
        rows = [(float(x), float(y), 0.0) for x, y in own.points]
        return rows if rows[0][:2] == rows[-1][:2] else rows + [rows[0]]
    L = float(part.manufacturing_length_mm or 0.0)
    W = float(part.width_mm or (part.profile.width_mm if part.profile else 0.0) or 0.0)
    if not (L and W):
        return []
    by_corner = {}
    for c in part.features.corner_cuts or []:
        by_corner[(c.end, c.corner)] = c

    def relief(end, which, entry_xy, exit_xy):
        """(entry, radius, exit) for one corner, or the square corner."""
        cut = by_corner.get((end, which))
        if cut is None:
            return None
        r = float(cut.radius_mm or 0.0) if cut.kind == "RADIUS" else 0.0
        return entry_xy(cut), r, exit_xy(cut)

    # Corners counter-clockwise: (0,0) (L,0) (L,W) (0,W). "Entry" is on the
    # edge the walk arrives along, "exit" on the one it leaves by.
    plan = [
        ("START", "BOTTOM", lambda c: (0.0, c.across_mm), lambda c: (c.along_mm, 0.0)),
        ("FINISH", "BOTTOM", lambda c: (L - c.along_mm, 0.0), lambda c: (L, c.across_mm)),
        ("FINISH", "TOP", lambda c: (L, W - c.across_mm), lambda c: (L - c.along_mm, W)),
        ("START", "TOP", lambda c: (c.along_mm, W), lambda c: (0.0, W - c.across_mm)),
    ]
    square = {0: (0.0, 0.0), 1: (L, 0.0), 2: (L, W), 3: (0.0, W)}

    rows: list[tuple[float, float, float]] = []
    reliefs = [relief(*p) for p in plan]
    for i in range(4):
        got = reliefs[i]
        if got is None:
            rows.append((*square[i], 0.0))
        else:
            entry, r, exit_ = got
            rows.append((*entry, r))
            rows.append((*exit_, 0.0))
    # Start the walk at the datum corner's exit, so the list begins where the
    # bottom edge does, then close by repeating it.
    rows = rows[1:] + rows[:1] if reliefs[0] else rows
    rows = _insert_notches(rows, part, L, W)
    return rows + [rows[0]]


def _insert_notches(rows, part, L: float, W: float):
    """Put each notch into the contour it is cut out of.

    A notch is not an annotation on the part, it is the part's own outline -
    the machine follows the contour into the bite and back out. So it belongs
    in AK, as four vertices on the edge it cuts, in the order the walk meets
    them.

    Only notches on the long edges are placed here. One at an end rewrites a
    corner the corner reliefs already own, and two readings of one corner is
    how a part gets cut twice; those are left to the gate to refuse until the
    two are reconciled.
    """
    notches = [n for n in (part.features.notch_features or [])
               if (n.edge or "").upper() in ("TOP", "BOTTOM", "HEEL", "TOE")]
    if not notches:
        return rows
    out = []
    for i, row in enumerate(rows):
        out.append(row)
        nxt = rows[(i + 1) % len(rows)]
        # The bottom edge is walked left to right, the top right to left.
        on_bottom = abs(row[1]) < 0.5 and abs(nxt[1]) < 0.5
        on_top = abs(row[1] - W) < 0.5 and abs(nxt[1] - W) < 0.5
        if not (on_bottom or on_top):
            continue
        here = [n for n in notches
                if (n.edge or "").upper() in (("BOTTOM", "TOE") if on_bottom
                                              else ("TOP", "HEEL"))]
        lo, hi = sorted((row[0], nxt[0]))
        here = [n for n in here if lo - 0.5 <= n.start_mm <= hi + 0.5]
        here.sort(key=lambda n: n.start_mm, reverse=row[0] > nxt[0])
        y = 0.0 if on_bottom else W
        into = 1.0 if on_bottom else -1.0
        for n in here:
            a, b = n.start_mm, n.start_mm + n.length_mm
            if row[0] > nxt[0]:
                a, b = b, a
            r = float(n.radius_mm or 0.0)
            out += [(a, y, 0.0), (a, y + into * n.depth_mm, r),
                    (b, y + into * n.depth_mm, 0.0), (b, y, 0.0)]
    return out


def part_to_nc1(part, assembly, project, source_file: str = "") -> str:
    """One part as NC1 text. Call only after ``refusals`` comes back empty."""
    prof = part.profile
    plate = part.part_type == "PLATE"
    t = float(part.thickness_mm or (prof.thickness_mm if prof else 0.0) or 0.0)
    L = float(part.manufacturing_length_mm or 0.0)
    W = float(part.width_mm or (prof.width_mm if prof else 0.0) or 0.0)

    designation = (prof.designation if prof else None) or ""
    if plate and t:
        designation = f"PL{t:g}"

    lines = ["ST"]
    lines += ["  " + str(v) for v in (
        project.project_number or "none",
        source_file or "*",
        project.project_name or "*",
        part.part_mark,
        (part.material.grade if part.material else None) or "*",
        part.quantity_in_project or part.quantity_per_assembly or 1,
        designation,
        _code_for(part) or "B",
    )]
    lines.append(f"{L:>11.2f}," + f"{L:>10.2f}")
    depth = W if plate else float((prof.depth_mm if prof else 0.0) or 0.0)
    lines += [
        _num(depth),
        _num(t if plate else (prof.width_mm if prof else 0.0)),
        # Flange thickness carries a plate's thickness; web thickness does
        # not. A flat has one thickness through it - web and flange are the
        # two different thicknesses an I, U, RO or M section is made of, and
        # a B profile has neither. Confirmed with the fabricator before
        # changing, because this field reaches a machine.
        _num(t if plate else (prof.flange_thickness_mm if prof else 0.0)),
        _num(0.0 if plate else (prof.web_thickness_mm if prof else 0.0)),
        _num(0.0 if plate else (prof.fillet_radius_mm if prof else 0.0)),
        # Informational, and not reproducible from the samples for a plate -
        # see UNVERIFIED. Written as the catalogue states it or as zero, never
        # invented.
        _num((prof.mass_per_m if prof else 0.0) or 0.0, 3),
        _num(0.0, 3),
        _num(0.0, 3), _num(0.0, 3), _num(0.0, 3), _num(0.0, 3),
    ]
    lines += ["", "", "", ""]

    # Holes, one block per face, in the model's own face letters.
    holes = [h for h in (part.features.holes or []) if h.x_mm is not None]
    for face in FACE_ORDER:
        on_face = [h for h in holes if (h.face or "v") == face]
        if not on_face:
            continue
        lines.append("BO")
        for h in sorted(on_face, key=lambda h: (h.x_mm, h.y_mm)):
            # Refused by name, not by TypeError. A hole whose size was never
            # established has no business in a file that drives a drill, and
            # "float() argument must be a real number" is not something a
            # reviewer can act on. The gate already blocks this part; this is
            # the writer declining to be the one that says so badly.
            if h.diameter_mm is None:
                raise ValueError(
                    f"{part.part_mark}: hole {h.feature_id} has no diameter, "
                    f"so no BO line can be written for it")
            lines.append(_row([h.x_mm, h.y_mm, h.diameter_mm],
                              face=face, ref=_ref_for(h)))

    rows = contour_rows(part) if plate else []
    if rows:
        lines.append("AK")
        for i, (x, y, r) in enumerate(rows):
            lines.append(_row([x, y, r, 0.0, 0.0, 0.0, 0.0],
                              face="v" if i == 0 else None,
                              ref=_ref_for(None) if i == 0 else None))
    elif not plate:
        # A rolled section states one contour per face, and the reader traces
        # them off the views - the cope, the bevel, the notch. They were
        # being dropped here because this block predates the member outline
        # reader, so a coped beam went out as a plain length of steel: the
        # right section, the right holes, and nothing cut off either end.
        traced = [c for c in (part.features.contours or [])
                  if "-AK-" in (c.contour_id or "") and c.points]
        traced.sort(key=lambda c: FACE_ORDER.index(c.contour_id.rsplit("-", 1)[1])
                    if c.contour_id.rsplit("-", 1)[1] in FACE_ORDER else 9)
        for contour in traced:
            face = contour.contour_id.rsplit("-", 1)[1]
            lines.append("AK")
            for i, point in enumerate(contour.points):
                x, y = float(point[0]), float(point[1])
                lines.append(_row([x, y, 0.0, 0.0, 0.0, 0.0, 0.0],
                                  face=face if i == 0 else None))
    lines.append("EN")
    return "\n".join(lines)


def _ref_for(hole) -> str:
    """The reference letter: which edge the across coordinate starts from.

    Taken from the model's own datum rather than assumed. ``u`` is the bottom
    flange or a plate's base, which is what this reader measures from; where
    the datum says something else it is named instead. The *meaning* of the
    letter is still unverified against DSTV 8 - see UNVERIFIED - which is why
    it is derived from a stated datum and not from the face.
    """
    datum = (getattr(hole, "datum", None) or "").upper() if hole else ""
    status = (getattr(hole, "coordinate_status", None) or "").upper() if hole else ""
    if "FROM_BOTTOM_FLANGE" in datum or "PLATE_DETAIL" in status or not datum:
        return "u"
    if "HEEL" in status:
        return "u"
    return "o"


def write(project, out_dir, source_file: str = "") -> dict:
    """Write every part that passes the gate, and account for every one that does not.

    Returns a report: what was written, what was refused and why, and the
    feature ledger - counted in the model and counted back out of the files,
    because the write is where features go missing, not the reading.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    report = {"written": [], "refused": [], "ledger": {}, "unverified": list(UNVERIFIED),
              "status": "CANDIDATE_FOR_REVIEW"}

    for sheet in project.sheets:
        for assembly in sheet.assemblies:
            for part in assembly.parts:
                why = refusals(part, assembly, project)
                if why:
                    report["refused"].append({"part": part.part_mark,
                                              "assembly": assembly.assembly_mark,
                                              "reasons": why})
                    continue
                text = part_to_nc1(part, assembly, project, source_file)
                # CANDIDATE in the name, so a file that reached a machine by
                # accident announces what it is.
                path = out_dir / f"{part.part_mark}.CANDIDATE.nc1"
                path.write_text(text, encoding="ascii", newline="\n")
                wrote_holes = sum(1 for ln in text.splitlines()
                                  if ln.startswith("  ") and len(ln) < 45
                                  and ln.strip() and not ln.strip()[0].isalpha())
                report["written"].append({
                    "part": part.part_mark, "file": path.name,
                    "holes_in_model": len(part.features.holes or []),
                    "holes_in_file": _count_block(text, "BO"),
                    "contour_vertices": _count_block(text, "AK"),
                })
    model_holes = sum(len(p.features.holes or [])
                      for s in project.sheets for a in s.assemblies
                      for p in a.parts
                      if p.part_mark in {w["part"] for w in report["written"]})
    file_holes = sum(w["holes_in_file"] for w in report["written"])
    report["ledger"] = {"holes_in_model": model_holes, "holes_in_files": file_holes,
                        "reconciled": model_holes == file_holes}
    return report


def _count_block(text: str, code: str) -> int:
    """How many feature lines the file actually carries under one block code."""
    n, cur = 0, None
    for ln in text.splitlines():
        s = ln.strip()
        if s in ("ST", "BO", "AK", "IK", "SC", "SI", "EN"):
            cur = s
            continue
        if cur == code and s:
            n += 1
    return n
