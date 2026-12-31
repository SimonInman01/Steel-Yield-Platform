"""Pick the reader a drawing actually needs, and say which one was used.

There is more than one kind of sheet in this work and they do not read the
same way. The Tekla MERK sheets carry real text and go through the ordinary
pipeline; the Polish SC34 sheets are drawn with outlined glyphs - no fonts, no
extractable text - and have their own reader.

Until this existed the application ran the pipeline on everything. An SC34
sheet came back with nothing, the part list was empty, and the window said
so in no way at all: thirty-three parts were on the sheet and the answer was
a blank page.

So the sheet is identified first, the right reader is used, and the choice is
reported. Where the identification is wrong the fallback catches it - a reader
that returns nothing is not accepted while another has not been tried - and
where *both* return nothing that is said out loud rather than shown as an
empty list.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

#: Below this many characters of extractable text, the sheet is drawn rather
#: than typed: the glyphs are outlines and there is nothing to read with
#: get_text.
#:
#: Measured rather than guessed. The SC34 sheets return exactly nothing - not
#: "almost nothing", zero - while the leanest typed sheet in the corpus,
#: F1001, returns 114 characters: a mark, a slot note and a dozen numbers.
#: A floor of 120 put F1001 on the wrong side of it and the sheet was read by
#: the fallback instead of first time.
TEXT_FLOOR = 10


@dataclass
class Reading:
    """What was read, by which reader, and whether it amounts to anything."""

    project: object | None
    diag: dict = field(default_factory=dict)
    reader: str = "none"
    parts: int = 0
    tried: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return self.parts == 0

    @property
    def why_empty(self) -> str:
        return (f"Nothing could be read from this drawing. Tried: "
                f"{', '.join(self.tried) or 'nothing'}. The sheet may be from "
                f"an issuer with no notation profile yet - the reader needs to "
                f"be taught its schedule headings and its words before it can "
                f"find any parts.")


def looks_outlined(pdf: Path) -> bool:
    """Whether the sheet's text is drawn as outlines rather than set in a font."""
    import pymupdf

    with pymupdf.open(pdf) as doc:
        return len(doc[0].get_text().strip()) < TEXT_FLOOR


def _count(project) -> int:
    return sum(len(a.parts) for s in project.sheets for a in s.assemblies)


def _eltel(pdf: Path):
    """The SC34 reader, wrapped so it returns a project like the pipeline does."""
    import hashlib

    import pymupdf

    from .eltel_sheet import build, lay_out
    from .fabrication_schema import (DrawingSheet, FabricationProject,
                                     Provenance)

    data = pdf.read_bytes()
    mark = "".join(c for c in pdf.stem if c.isdigit())[:8] or pdf.stem[:8]
    assembly, report = build(pymupdf.open(pdf)[0], mark)
    # This sheet is a part list: there is no erection position on it, so each
    # piece is laid on a nominal rack. Without it every instance sits at the
    # origin, which the writer correctly reads as "position unknown" and
    # writes without a solid.
    lay_out(assembly)
    sheet = DrawingSheet(
        sheet_id=mark,
        provenance=Provenance(source_file=pdf.name, source_path=str(pdf),
                              sha256=hashlib.sha256(data).hexdigest(),
                              file_size=len(data), page_count=1,
                              source_system="ELTEL"),
        assemblies=[assembly])
    return FabricationProject(sheets=[sheet]), {"eltel_report": report}


def _detail(pdf: Path):
    """A single-part detail sheet: no cutting list, the part is the drawing."""
    import hashlib

    import pymupdf

    from .fabrication_schema import (DrawingSheet, FabricationProject,
                                     Provenance)
    from .part_detail import build

    data = pdf.read_bytes()
    mark = pdf.stem.split(" -")[0].strip() or pdf.stem
    assembly, report = build(pymupdf.open(pdf)[0], mark)
    if assembly is None:
        raise ValueError(report.get("reason", "not a single-part detail"))
    sheet = DrawingSheet(
        sheet_id=mark,
        provenance=Provenance(source_file=pdf.name, source_path=str(pdf),
                              sha256=hashlib.sha256(data).hexdigest(),
                              file_size=len(data), page_count=1),
        assemblies=[assembly])
    return FabricationProject(sheets=[sheet]), {"detail_report": report}


def _profile_for(row):
    """A profile for a stated row: its name always, its dimensions if known.

    ``resolved`` means the section's dimensions are in hand, not that its
    name was read. Setting it true because the sheet printed a name told the
    IFC writer to extrude a section whose width was None, and the whole
    drawing died on a TypeError - M1074 and every other rolled section in
    this corpus, because the catalogues hold IPE, HEA, HEB and the AISC
    shapes and none of the British UB, UC, PFC, RSA, SHS or CHS these sheets
    are made of.

    A plate needs no catalogue: its printed name carries the one thickness a
    flat has, and the width beside it. Web and flange thickness are not set
    here and are not missing - a B profile has neither; they belong to the
    I, U, RO and M sections that are made of two thicknesses.
    """
    from .fabrication_schema import ProfileDef, SourceEvidence
    from .profile_normalise import Catalogues

    if row.dstv_code == "B":
        return ProfileDef(
            designation=row.designation, raw_text=row.stated_designation,
            family=row.family, dstv_code=row.dstv_code,
            ifc_profile_class="IfcRectangleProfileDef",
            thickness_mm=row.thickness_mm, depth_mm=row.width_mm,
            resolved=bool(row.thickness_mm))

    prof = Catalogues().resolve_profile(row.designation, SourceEvidence())
    # The sheet's own words for the section, whatever the catalogue calls it.
    prof.designation = row.designation
    prof.raw_text = row.stated_designation
    prof.family = prof.family or row.family
    prof.dstv_code = prof.dstv_code or row.dstv_code
    return prof


def _stated(pdf: Path):
    """The member the sheet states, with the features its views carry.

    The cutting list is the issuer stating the mark, the section, the grade
    and the length outright, and nothing read off the views beats it. What
    the views add is everything the list does not say: where the ends are
    cut, and where the holes are.
    """
    import hashlib

    import pymupdf

    from .fabrication_schema import (Assembly, DrawingSheet,
                                     FabricationProject, MaterialDef, Part,
                                     Provenance)
    from .stated_list import read as read_stated

    data = pdf.read_bytes()
    page = pymupdf.open(pdf)[0]
    stated = read_stated(page)
    if not stated:
        raise ValueError("the sheet prints no cutting list")

    mark = pdf.stem.split(" -")[0].strip() or pdf.stem
    parts = []
    for row in stated.rows:
        parts.append(Part(
            part_mark=row.mark or mark, assembly_mark=mark,
            part_type="PLATE" if row.dstv_code == "B" else "MAIN_MEMBER",
            profile=_profile_for(row),
            material=MaterialDef(grade=row.grade or stated.grade or "",
                                 raw_text=row.grade, resolved=bool(row.grade)),
            quantity_per_assembly=row.quantity,
            manufacturing_length_mm=row.length_mm,
            width_mm=row.width_mm,
            thickness_mm=row.thickness_mm,
            mass_kg=row.weight_kg))
    # The ends. A rolled member with a bevelled end is drawn with that end
    # leaning, so the angle is in the ink at full precision - and the ink is
    # the only thing worth reading for it: M1077 prints 2.4 and is cut at
    # 3.32, M1057 prints 2.4 and is drawn, and exported, dead square.
    from .member_bevels import as_end_cuts

    bevels = 0
    for part in parts:
        if part.part_type == "PLATE":
            # A plate's angled edge is part of its outline, not an end cut.
            continue
        cuts, cut_notes = as_end_cuts(page, part.manufacturing_length_mm)
        part.features.end_cuts.extend(cuts)
        part.validation_messages.extend(cut_notes)
        for cut in cuts:
            bevels += 1
            part.validation_messages.append(
                f"END_CUT_READ: {cut.end.lower()} bevelled {cut.angle_deg:g} "
                f"deg off square, off the drawn end line")

    holes, cuts = _member_features(page, parts, stated)

    assembly = Assembly(assembly_mark=mark, parts=parts, finish=stated.finish)
    sheet = DrawingSheet(
        sheet_id=mark,
        provenance=Provenance(source_file=pdf.name, source_path=str(pdf),
                              sha256=hashlib.sha256(data).hexdigest(),
                              file_size=len(data), page_count=1,
                              source_system="Tekla"),
        assemblies=[assembly])
    return (FabricationProject(sheets=[sheet]),
            {"stated_rows": len(stated.rows), "end_cuts": bevels,
             "member_holes": holes, "member_cuts": cuts})


def _stated_plate_features(page, part, stated) -> int:
    """The shape and holes of a plate drawn alone on its sheet.

    The cutting list states the plate's two sides; the drawing states its
    shape and where the holes are. Neither is guessed from the other: the
    sides fix the scale, and everything else is read off the ink at it.
    """
    from .fabrication_schema import Contour, Hole, SourceEvidence
    from .stated_plate import read as read_plate

    got = read_plate(page, part.manufacturing_length_mm, part.width_mm,
                     stated.hole_diameter_mm)
    part.validation_messages.append(got["why"])
    if not got["points"]:
        return 0
    ev = SourceEvidence(page=1, extraction_method="NATIVE_VECTOR",
                        confidence=1.0,
                        raw_value=f"traced at {got['scale']:.5f} pt/mm")
    part.features.contours.append(Contour(
        contour_id=f"{part.part_mark}-AK-v", is_outer=True, closed=True,
        simple=True, points=got["points"],
        status="OUTLINE_TRACED_FROM_THE_VIEW", evidence=ev))
    for n, h in enumerate(got["holes"], 1):
        part.features.holes.append(Hole(
            feature_id=f"H{n:03d}", diameter_mm=h["diameter_mm"],
            x_mm=h["x_mm"], y_mm=h["y_mm"], face="v",
            coordinate_status=("PLATE_DETAIL_GEOMETRY" if h["diameter_mm"]
                               else "PLATE_DETAIL_GEOMETRY_NO_DIAMETER"),
            datum="PLATE_LOCAL_DSTV_X_ALONG_LENGTH_Y_ACROSS_WIDTH",
            evidence=SourceEvidence(
                page=1, extraction_method="NATIVE_VECTOR", confidence=1.0,
                ink=h["ink"],
                raw_value=(f"{h['x_mm']:g} along, {h['y_mm']:g} up from the "
                           f"plate's own datum corner"),
                note=h["how"])))
    part.local_datum_convention = "PLATE_LOCAL_DSTV_X_ALONG_LENGTH_Y_ACROSS_WIDTH"
    # Its own origin is its position: there is no member to be displaced from
    # and nothing it could be a fitting on. Without this the writer applies a
    # rule meant for fittings dumped at a member's origin and builds no solid
    # at all - F1101's outline traced, its seven holes placed, and then an
    # IfcBuildingElementPart with no geometry, which a 3D viewer shows as
    # nothing whatever.
    part.placement_status = "STANDALONE_PART_AT_ITS_OWN_ORIGIN"
    if got["holes"]:
        part.validation_messages.append(
            f"HOLES_READ: {len(got['holes'])} on the plate's own view")
    return len(got["holes"])


def _member_features(page, parts, stated) -> tuple[int, int]:
    """Hang what the views draw on the member the list states.

    Only on a member drawn alone on its sheet. Where the list names several
    parts there is no saying which of them a mark on a view belongs to, and
    a hole put on the wrong part is worse than one left unread: it is drilled
    somewhere, and nobody is looking for it.
    """
    from .fabrication_schema import (Contour, Cope, Hole, SourceEvidence)
    from .member_holes import read as read_holes
    from .member_holes import view_model
    from .member_outline import read as read_outline

    members = [p for p in parts if p.part_type != "PLATE"]
    plates = [p for p in parts if p.part_type == "PLATE"]
    # A plate gets a shaft drawing of its own in this family, and nothing was
    # reading it. F1101 came out as a bare 550 x 250 rectangle with no shape
    # and no holes while seven holes and a seven-sided outline sat on the
    # sheet - and it said nothing about it either, which is worse: a part
    # with no features looks exactly like a part that has none.
    if len(plates) == 1 and len(parts) == 1:
        return _stated_plate_features(page, plates[0], stated), 0
    if len(members) != 1 or len(parts) != 1:
        return 0, 0
    part = members[0]
    code = part.profile.dstv_code if part.profile else None
    # One view model for both readers. Two of them settling the scale of one
    # sheet separately is a disagreement waiting to be shipped.
    view = view_model(page, part.profile, code)
    found, notes = read_holes(page, part.profile, code,
                              part.manufacturing_length_mm,
                              stated.hole_diameter_mm, view)
    cuts = _member_cuts(page, part, code, view)
    for n, h in enumerate(found, 1):
        part.features.holes.append(Hole(
            feature_id=f"H{n:03d}", diameter_mm=h["diameter_mm"],
            x_mm=h["x_mm"], y_mm=h["y_mm"], face=h["face"],
            coordinate_status=("PRINTED_STATION_AND_VECTOR_GAUGE"
                               if h["diameter_mm"] else
                               "PRINTED_STATION_AND_VECTOR_GAUGE_NO_DIAMETER"),
            datum="MEMBER_LOCAL_DSTV_X_ALONG_LENGTH_Y_ACROSS_THE_FACE",
            evidence_cx=h["cx"],
            evidence=SourceEvidence(
                page=1, extraction_method="NATIVE_VECTOR", confidence=1.0,
                ink=h["ink"],
                raw_value=(f"hole mark on face {h['face']}, at the printed "
                           f"ordinate {h['x_mm']:g}"),
                note=h["how"])))
    part.validation_messages.extend(dict.fromkeys(notes))
    if found:
        part.validation_messages.append(
            f"HOLES_READ: {len(found)} on faces "
            f"{', '.join(sorted({h['face'] for h in found}))}, each at a "
            "station the sheet prints")
    return len(found), cuts


def _member_cuts(page, part, code, view) -> int:
    """The cut shape of each face the sheet draws, and the copes in it.

    A bevel, a cope and a notch are one thing - the outline of a face - and
    this is where the member gets it as geometry rather than as an angle and
    a count. The end cuts read off the drawn end lines stay beside it: they
    are what the writer cuts the solid with, and they are measured to a
    hundredth of a degree, which a traced corner is not.
    """
    from .fabrication_schema import Contour, Cope, SourceEvidence
    from .member_outline import read as read_outline

    shapes, copes, notes = read_outline(page, part.profile, code,
                                        part.manufacturing_length_mm, view)
    ev = SourceEvidence(page=1, extraction_method="NATIVE_VECTOR",
                        confidence=1.0,
                        note=("walked from one edge of the view to the other "
                              "at each end; the length between them is the "
                              "printed one, because the view is shortened"))
    for face, points in sorted(shapes.items()):
        part.features.contours.append(Contour(
            contour_id=f"{part.part_mark}-AK-{face}",
            points=[(round(x, 2), round(y, 2)) for x, y in points],
            is_outer=True, closed=True, simple=True,
            status="READ_FROM_THE_DRAWN_OUTLINE", evidence=ev))
    for cope in copes:
        part.features.cope_features.append(Cope(
            end=cope["end"], flange=cope["flange"],
            length_mm=cope["length_mm"], depth_mm=cope["depth_mm"],
            source="DRAWING", evidence=ev))
        part.validation_messages.append(
            f"COPE_READ: {cope['flange'].lower()} flange at the "
            f"{cope['end'].lower()}, {cope['length_mm']:g} long and "
            f"{cope['depth_mm']:g} deep, off the drawn outline")
    part.features.copes = len(copes)
    part.validation_messages.extend(dict.fromkeys(notes))
    if shapes:
        part.validation_messages.append(
            "OUTLINE_READ: faces " + ", ".join(sorted(shapes))
            + " traced from the drawing")
    return len(shapes)


def _overlay(project, pdf: Path) -> dict:
    """Let the sheet's printed cutting list correct what was measured.

    A measured dimension is evidence about a drawing; a printed one is the
    issuer stating the answer. Where the two disagree the printed value wins
    and the measured one is recorded beside it, so the disagreement stays
    visible rather than being silently resolved.
    """
    import pymupdf

    from .fabrication_schema import MaterialDef
    from .stated_list import read as read_stated

    stated = read_stated(pymupdf.open(pdf)[0])
    if not stated:
        return {}
    by_mark = {(r.mark or "").strip().upper(): r for r in stated.rows}
    touched = []
    for sheet in project.sheets:
        for assembly in sheet.assemblies:
            for part in assembly.parts:
                row = by_mark.get((part.part_mark or "").strip().upper())
                if row is None:
                    continue
                if row.designation:
                    was = part.profile.designation if part.profile else None
                    measured = part.profile if part.profile else None
                    part.profile = _profile_for(row)
                    # A dimension read off the views is better than none at
                    # all where the catalogue has never heard of the section.
                    if measured and not part.profile.resolved:
                        for field in ("depth_mm", "width_mm", "thickness_mm",
                                      "web_thickness_mm",
                                      "flange_thickness_mm"):
                            if getattr(part.profile, field, None) is None:
                                setattr(part.profile, field,
                                        getattr(measured, field, None))
                    if row.width_mm and not part.width_mm:
                        part.width_mm = row.width_mm
                    if row.thickness_mm and not part.thickness_mm:
                        part.thickness_mm = row.thickness_mm
                    if was and was != row.designation:
                        part.validation_messages.append(
                            "PROFILE_STATED: the sheet prints "
                            f"{row.designation}; read from the views as {was}")
                grade = row.grade or stated.grade
                if grade:
                    part.material = MaterialDef(grade=grade, raw_text=grade,
                                                resolved=True)
                if row.length_mm:
                    was_len = part.manufacturing_length_mm
                    part.manufacturing_length_mm = row.length_mm
                    if was_len and abs(was_len - row.length_mm) > 1.0:
                        part.validation_messages.append(
                            "LENGTH_STATED: the sheet prints "
                            f"{row.length_mm:g} mm; measured {was_len:g} mm")
                if row.quantity and not part.quantity_per_assembly:
                    part.quantity_per_assembly = row.quantity
                if stated.hole_diameter_mm:
                    for hole in part.features.holes:
                        if hole.diameter_mm is None:
                            hole.diameter_mm = stated.hole_diameter_mm
                touched.append(part.part_mark)
    return {"stated_overlay": touched, "stated_grade": stated.grade}


def read(pdf: str | Path) -> Reading:
    """Read a drawing with whichever reader suits it.

    Identification first, fallback second. Neither reader is trusted to have
    been the right choice just because it ran: one that comes back with no
    parts while the other has not been tried is not an answer.
    """
    pdf = Path(pdf)
    from .pipeline import run

    order = [("eltel", _eltel), ("pipeline", lambda p: run(p, schema="IFC2X3")),
             ("detail", _detail), ("stated", _stated)]
    from .mech_sheet import build as build_mech, is_mech_sheet

    if is_mech_sheet(pdf):
        # A Voortman weldment sheet: its parts list is the whole inventory and
        # the Tekla readers find nothing on it, so it goes first and alone.
        order = [("mech", build_mech)]
    elif not looks_outlined(pdf):
        # A typed sheet is a Tekla one; the pipeline first, then the
        # single-part detail reader for the sheets that carry no cutting
        # list at all, then the sheet's own printed cutting list, and the
        # outlined-glyph reader as a last resort.
        order = [order[1], order[2], order[3], order[0]]

    out = Reading(project=None)
    for name, fn in order:
        out.tried.append(name)
        try:
            project, diag = fn(pdf)
        except Exception as exc:                      # noqa: BLE001
            out.diag.setdefault("errors", {})[name] = f"{type(exc).__name__}: {exc}"
            continue
        n = _count(project)
        if n and name == "detail" and _not_a_plate(pdf):
            # The detail reader knows flats and nothing else. Handed a beam
            # it does not fail - it pairs two views that are not the part's
            # and returns a plate, which is not a slightly wrong answer but
            # an answer about a different object. The sheet says which it
            # is, so where the sheet says beam this reading is dropped.
            out.diag.setdefault("refused", {})[name] = (
                "the sheet states a section this reader cannot read")
            continue
        if n or out.project is None:
            out.project, out.diag, out.reader, out.parts = project, diag, name, n
        if n:
            break

    if out.project is not None and out.parts and out.reader != "stated":
        try:
            out.diag.update(_overlay(out.project, pdf))
        except Exception as exc:                      # noqa: BLE001
            out.diag.setdefault("errors", {})["overlay"] = (
                f"{type(exc).__name__}: {exc}")
    return out


def _not_a_plate(pdf: Path) -> bool:
    """Whether the sheet states a section that is not a plate."""
    import pymupdf

    from .stated_list import read as read_stated

    try:
        stated = read_stated(pymupdf.open(pdf)[0])
    except Exception:                                 # noqa: BLE001
        return False
    return bool(stated.rows) and any(r.dstv_code not in (None, "B")
                                     for r in stated.rows)
