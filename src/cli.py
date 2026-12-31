"""Command line entry point.

    python -m src.cli "Merk B50 - MERK.pdf" --out examples/B50 --schema IFC2X3
"""

from __future__ import annotations

import math
import argparse
import contextlib
import csv
import io
import os
import re
import sys
import time
from pathlib import Path

from .authority_sources import adopt_authoritative_features, audit_project
from .fabrication_schema import (Contour, EndCut, Hole, ReleaseState,
                                 Resolution, SourceEvidence)
from .tekla_source import adopt_placements, adopt_welds, audit_placements, load_assembly
from .weld_rules import generate_welds
from .weld_symbols import (apply_to_welds, dedupe, extract_symbols,
                           fillet_sizes)
from .ifc_fmv_writer import FmvWriter
from .intake import intake
from .decisions import DecisionStore
from .nc_release import approve_for_nc, grade_project, write_nc_register
from .overlays import build_overlay
from .pdf_layout import build_layout
from .pdf_vector import extract
from .pipeline import classify_end_plates, run
from .section_views import (place_at_station, place_centred_on,
                            seat_outside_the_section, make_flush,
                            station_lands_on, rebuild_rectangular_contour,
                            flip_to_outer_flange, holes_from_section,
                            bevel_from_section, plates_in_section,
                            bevel_in_member_space, cut_bevel,
                            drop_repeat_readings,
                            plate_claims_the_hole)
from .validation import (
    check_no_clashes,
    reconcile_features,
    validate_ifc,
    write_evidence_json,
    write_features_json,
    write_report,
)


_WELD_SIZE_RE = re.compile(r"([az])\s*=\s*(\d+(?:[.,]\d+)?)", re.IGNORECASE)


def _weld_size_from_notes(notes):
    """The sheet's default fillet size, and which dimension it is.

    "Lassen a=4, tenzij anders vermeld, volgens NEN-EN-ISO 2553" states a 4 mm
    *throat*. Reading that number as a leg - which is what this did - recorded
    a 2.83 mm throat and specified every weld about thirty per cent under on
    the dimension that carries the load.

    Returns ``(kind, value)`` so the letter the sheet used travels with the
    number instead of being discarded at the first step.
    """
    for note in notes or []:
        m = _WELD_SIZE_RE.search(note)
        if m:
            try:
                return m.group(1).lower(), float(m.group(2).replace(",", "."))
            except ValueError:
                return None
    return None


def _elevation_scale(diag) -> float | None:
    """Scale of the view the member elevation is drawn at."""
    per_view = diag.get("scale_per_view") or {}
    for wanted in ("FRONT", "Vooraanzicht"):
        for sol in per_view.values():
            if sol.get("resolved") and str(sol.get("label", "")).lower().startswith("voor"):
                return sol.get("pt_per_mm")
    sheet = diag.get("scale") or {}
    return sheet.get("pt_per_mm") if sheet.get("resolved") else None


def _member_page_extent(idx, assembly):
    """Page x-extent of the member's elevation, from its own flange lines."""
    main = assembly.main_part
    prof = main.profile if main else None
    if not prof or not prof.resolved or not prof.depth_mm:
        return None
    from .geometry_reconstruct import locate_member_elevation
    for scale in (1.6049, 0.534986, 0.40124, 0.876):
        band = locate_member_elevation(idx.lines, scale, prof)
        if band:
            return band
    return None


def asm_of(project, part):
    """The assembly a part belongs to."""
    return next(a for a, p in project.all_parts() if p is part)


def convert(pdf: Path, out_dir: Path, schema: str = "IFC2X3", page: int = 0,
            author: str | None = None, reviewer: str | None = None,
            # Keyword-only from here: author and reviewer are passed positionally
            # by callers, and slotting a new parameter in front of them silently
            # handed the author's name to the notation profile.
            notation: str | None = None,
            skip_welds: bool = False,
            decisions: Path | None = None,
            nc1_dir: Path | None = None, adopt_from_source: bool = False,
            tekla_ifc: Path | None = None,
            section_stations: list[str] | None = None,
            centre_on: list[str] | None = None,
            behind: list[str] | None = None,
            flush: list[str] | None = None,
            plate_dim: list[str] | None = None,
            section_holes: list[str] | None = None,
            hole_grid: list[str] | None = None,
            level: list[str] | None = None,
            flat: list[str] | None = None,
            on_web: list[str] | None = None,
            on_toes: list[str] | None = None,
            from_section: list[str] | None = None,
            stations: list[str] | None = None,
            mirror: list[str] | None = None,
            from_web: list[str] | None = None,
            contour: list[str] | None = None,
            on_web_line: list[str] | None = None,
            plate_holes: list[str] | None = None,
            end_cut: list[str] | None = None,
            member_holes: list[str] | None = None,
            rake: list[str] | None = None,
            holes_belong_to: list[str] | None = None,
            member_is_drilled: list[str] | None = None) -> dict:
    """Convert one drawing. NC1 and a model IFC are checks, not solutions.

    The output is what the drawing alone supports. A supplied NC1 directory or
    Tekla export is compared against it and every disagreement is reported, but
    neither is allowed to supply geometry unless ``adopt_from_source`` is set -
    otherwise the file stops being a reading of the drawing and silently becomes
    a copy of the model, and the drawing's own gaps stop being visible.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = pdf.stem.replace(" ", "_")

    # Read the store first: a word a reviewer has already confirmed has to be in
    # force *before* the sheet is read, because not recognising it is what
    # stopped the sheet being read.
    store = DecisionStore.load(decisions)
    from .mech_sheet import build as build_mech, is_mech_sheet

    mech = notation is None and is_mech_sheet(pdf)
    us_handled = False
    if mech:
        # Weldment sheets have their own reader; their welds are read from the
        # ISO callouts, not generated from part contact, so the weld stage
        # below is skipped for them and says why.
        project, diag = build_mech(pdf)
        skip_welds = True
    else:
        if notation is None and page == 0:
            try:
                import pymupdf as _pm
                from . import us_beam_sheet as _ubs, us_column_sheet as _ucs
                _pg = _pm.open(str(pdf))[0]
                _bom = _ubs.bill_of_material(_pg)
                _rows = _bom.get("rows") or []
                if _bom.get("found") and _rows and any(
                    re.match(r"^W\d+X\d+", (r.get("description") or "").replace(" ", "").upper())
                    for r in _rows
                ):
                    _plates = [r for r in _rows if r.get("mark") and _ucs.plate_size(
                        r.get("description") or "", r.get("length") or "")]
                    _mod = _ucs if _plates else _ubs
                    project, _rep, _sh = _mod.bundle(pdf)
                    diag = {"us_sheet": _rep, "us_kind": "ASSEMBLY" if _plates else "MEMBER"}
                    skip_welds = True
                    us_handled = True
            except Exception:
                us_handled = False
        if not us_handled:
            project, diag = run(pdf, schema=schema, page=page,
                                notation_profile=notation,
                                notation_words=store.notation_words(pdf.stem))

    _prov, _doc = intake(pdf, page_index=page)
    idx_for_symbols = extract(_doc[page])
    drawings_for_symbols = _doc[page].get_drawings()
    _doc.close()

    if nc1_dir:
        # Audit first, against the drawing-derived reconstruction, so the comparison
        # records what the drawing alone actually achieved.
        audit = audit_project(project, nc1_dir)
        diag["nc1_audit"] = audit
        for p in audit["parts"]:
            for r in p["field_conflicts"]:
                project.warnings.append(
                    f"NC1_CONFLICT ({p['part_mark']}.{r['field']}): drawing-derived "
                    f"{r['derived']!r} vs NC1 {r['authoritative']!r}. Which source governs "
                    "is a contract-policy decision and is not resolved automatically."
                )

    if nc1_dir and adopt_from_source:
        diag["nc1_adoption"] = adopt_authoritative_features(project, nc1_dir)
        grade_project(project)

    if tekla_ifc:
        for sheet in project.sheets:
            for asm in sheet.assemblies:
                tk = load_assembly(tekla_ifc, asm.assembly_mark)
                if tk is None:
                    diag.setdefault("tekla", {})[asm.assembly_mark] = "ASSEMBLY_NOT_IN_MODEL"
                    continue
                entry = {"audit": audit_placements(project, tk)}
                if adopt_from_source:
                    entry["placements"] = adopt_placements(project, tk)
                    entry["welds_from_model"] = adopt_welds(project, tk)
                diag.setdefault("tekla", {})[asm.assembly_mark] = entry
        if adopt_from_source:
            # Which plate is an end plate depends on where the parts actually are.
            classify_end_plates(project)
            grade_project(project)

    # A view's dimension against the schedule's. Both are explicit statements, so
    # the disagreement is recorded rather than averaged or quietly resolved - the
    # view governs because it is the one that dimensions the fit.
    for item in plate_dim or []:
        mark, _, value = item.partition("=")
        for _asm, part in project.all_parts():
            if part.part_mark != mark.strip():
                continue
            stated_mm = float(value)
            # Which of the plate's two face dimensions actually runs across the
            # member depends on how it lies, not on which one the schedule calls
            # the width. P16's 206 lies parallel to the web between the flanges;
            # it is its 216 that runs perpendicular to it, and overriding the
            # width left the plate 216 wide and out past the flange tip.
            axes = part.instance_axes or []
            axis, ref = (axes[0] if axes
                         else ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0)))
            across_is_width = abs(float(ref[1])) > 0.9
            was = float((part.width_mm if across_is_width
                         else part.manufacturing_length_mm) or 0.0)
            if abs(was - stated_mm) > 0.5:
                project.warnings.append(
                    f"{part.part_mark}: the schedule gives {was:g} mm across the "
                    f"member and the section view dimensions {stated_mm:g} mm. The "
                    "view governs; the schedule figure is kept in the evidence.")
            if across_is_width:
                part.width_mm = stated_mm
            else:
                # height_mm is what the solid is built from; setting only the
                # manufacturing length changed the record and not the steel.
                part.manufacturing_length_mm = stated_mm
                part.height_mm = stated_mm
            part.validation_messages.append(
                f"PLATE_WIDTH_FROM_VIEW: {stated_mm:g} mm, against {was:g} mm in "
                "the schedule")
            # The solid is cut from the contour, so the contour has to follow.
            if rebuild_rectangular_contour(part):
                part.validation_messages.append(
                    "PLATE_OUTLINE_RECUT: the rectangular outline was rebuilt to "
                    "the corrected dimensions")
            else:
                project.warnings.append(
                    f"{part.part_mark}: its outline is not a plain rectangle, so "
                    f"the corrected {stated_mm:g} mm has not been cut into the "
                    "solid - the shape came from the drawing and needs re-reading")
            print(f"Plate dimension : {part.part_mark} across the member "
                  f"{stated_mm:g} mm (schedule said {was:g})")

    # Stations the detailer has stated for parts the sheet positions only through
    # a section. Applied before the welds, because where a fitting is decides
    # what it is welded to, and recorded as stated rather than as read.
    stated = {}
    for item in section_stations or []:
        mark, _, value = item.partition("=")
        value, _, datum = value.partition(":")
        try:
            stated[mark.strip()] = (float(value), (datum or "UNDERSIDE").upper())
        except ValueError:
            raise SystemExit(f"--section-station wants PART=MM[:DATUM], got {item!r}")
    if stated:
        placed = []
        behind_of = {}
        for item in behind or []:
            mark, _, host_mark = item.partition("=")
            behind_of[mark.strip()] = host_mark.strip()
        for asm, part in project.all_parts():
            if part.part_mark not in stated:
                continue
            host = next((p for _a, p in project.all_parts()
                         if p.part_mark == behind_of.get(part.part_mark)), None)
            value, datum = stated[part.part_mark]
            if place_at_station(part, value, member=asm.main_part, behind=host,
                                datum=datum, basis="SECTION_STATION_STATED"):
                # A dimension goes to something real: an edge of the plate or a
                # hole centre. Say which, so a station that lands on neither is
                # seen rather than quietly believed.
                lands = station_lands_on(part, value)
                placed.append(f"{part.part_mark}@{value:g} ({lands.lower()})")
        diag["stated_section_stations"] = placed
        print(f"Stated stations : {', '.join(placed) if placed else 'none applied'}")

    # Derived positions come after the stated ones, since a host has to be placed
    # before anything can be centred on it.
    derived = []
    for item in centre_on or []:
        mark, _, host_mark = item.partition("=")
        parts = {p.part_mark: p for _a, p in project.all_parts()}
        part, host = parts.get(mark.strip()), parts.get(host_mark.strip())
        if part is None or host is None:
            raise SystemExit(f"--centre-on names a part that is not on the sheet: {item!r}")
        if place_centred_on(part, host):
            derived.append(f"{part.part_mark} on {host.part_mark}")
    if derived:
        diag["derived_placements"] = derived
        print(f"Derived places  : {', '.join(derived)}")
    flushed = []
    for item in flush or []:
        mark, _, face = item.partition("=")
        for asm, part in project.all_parts():
            if part.part_mark == mark.strip() and make_flush(part, asm.main_part, face):
                flushed.append(f"{part.part_mark} to {face.strip().lower()}")
    if flushed:
        diag["flush_faces"] = flushed
        print(f"Flush           : {', '.join(flushed)}")

    # Bevels last: a cut is read in the member's frame and brought into the
    # plate's only once the plate has stopped moving. Read earlier it is measured
    # in a frame that later corrections invalidate, and silently lost.
    for item in section_holes or []:
        mark, _, label = item.partition("=")
        part = next((q for _a, q in project.all_parts()
                     if q.part_mark == mark.strip()), None)
        asm = next((a for a, q in project.all_parts()
                    if q.part_mark == mark.strip()), None)
        if part is None:
            continue
        from .pdf_vector import extract as _ex2
        from .pdf_layout import build_layout as _lay2
        import pymupdf as _fz2
        _d2 = _fz2.open(str(pdf)); _i2 = _ex2(_d2[page]); _l2 = _lay2(_i2)
        view = next((v for v in _l2.views if v.label == label.strip()), None)
        sc = (diag.get("scale") or {}).get("pt_per_mm")
        if view is None or not sc:
            _d2.close(); continue
        got = bevel_in_member_space(_i2, view, sc, asm.main_part)
        if got:
            a_yz, b_yz, length = got
            shape = cut_bevel(part, asm.main_part, a_yz, b_yz)
            outer = next((c for c in part.features.contours if c.is_outer), None)
            if shape and outer is not None:
                outer.points = shape
                print(f"Bevel           : {part.part_mark} {length:.0f} mm cut from "
                      f"{label.strip()}")
            else:
                project.warnings.append(
                    f"{part.part_mark}: a {length:.0f} mm bevel is drawn in "
                    f"{label.strip()} but does not fall on the plate as placed")
        _d2.close()

    # Nothing may occupy the section's own space. Applied to every run, not just
    # one with stated positions: a plate read straddling the flange tip is wrong
    # however it was read.
    seated = []
    for asm, part in project.all_parts():
        if part.part_type == "PLATE" and seat_outside_the_section(part, asm.main_part):
            seated.append(part.part_mark)
    if seated:
        diag["seated_on_the_section"] = seated
        print(f"Seated outside  : {', '.join(seated)}")
    # Holes a plate carries but the schedule never mentioned, drawn in the
    # section that details it. A section down the length is true scale both ways,
    # so a circle in it gives the hole's position across the member outright -
    # and the side the holes are drawn on is the side the plate is on, which is
    # the fabricator's own rule that the hole positions are the key dimension.
    if section_holes:
        from .pdf_vector import extract as _extract
        from .pdf_layout import build_layout as _layout
        import pymupdf as _fitz
        _doc = _fitz.open(str(pdf))
        _idx = _extract(_doc[page])
        _lay = _layout(_idx)
        _scale = (diag.get("scale") or {}).get("pt_per_mm")
        for item in section_holes:
            mark, _, label = item.partition("=")
            view = next((v for v in _lay.views if v.label == label.strip()), None)
            part = next((p for _a, p in project.all_parts()
                         if p.part_mark == mark.strip()), None)
            asm = next((a for a, p in project.all_parts()
                        if p.part_mark == mark.strip()), None)
            if not _scale:
                raise SystemExit("--section-holes: the sheet scale is unresolved")
            if view is None:
                raise SystemExit(f"--section-holes: no view labelled {label.strip()!r}"
                                 f" - the sheet has "
                                 f"{[v.label for v in _lay.views if v.kind == 'SECTION']}")
            if part is None:
                raise SystemExit(f"--section-holes: no part {mark.strip()!r} on the sheet")
            found = holes_from_section(_idx, view, _scale, asm.main_part, part)
            if not found:
                project.warnings.append(
                    f"{part.part_mark}: no holes could be read from {label}")
                continue
            # The plate goes to the side its holes are drawn on.
            side = -1.0 if sum(h["member_y"] for h in found) < 0 else 1.0
            loc = part.instance_placements[0]
            if (loc[1] or 0.0) * side < 0:
                part.instance_placements = [(loc[0], -float(loc[1]), loc[2])]
                found = holes_from_section(_idx, view, _scale, asm.main_part, part)
            part.features.holes = [Hole(
                feature_id=f"{part.part_mark}-H{i:02d}",
                kind="ROUND", diameter_mm=h["diameter_mm"],
                x_mm=h["x_mm"], y_mm=h["y_mm"], face="v",
                datum="PLATE_LOCAL_FROM_SECTION_VIEW",
                coordinate_status="SECTION_VIEW_TRUE_SCALE",
                validation_status=ReleaseState.REVIEW_REQUIRED,
                evidence=SourceEvidence(
                    extraction_method="NATIVE_VECTOR",
                    raw_value=f"circle in {label.strip()}",
                    note=f"member y {h['member_y']:+g}, z {h['member_z']:+g}; a "
                         "section down the length is true scale both ways"),
            ) for i, h in enumerate(found, 1)]
            # The same section says what shape the plate is. A bevel cut across
            # it is not decoration: rebuilt as a rectangle the plate carries
            # steel the fabricator never cuts.
            shape = bevel_from_section(_idx, view, _scale, asm.main_part, part)
            if shape:
                outer = next((c for c in part.features.contours if c.is_outer), None)
                if outer is not None:
                    outer.points = [(round(a, 2), round(b, 2)) for a, b in shape]
                    print(f"Bevel           : {part.part_mark} cut from "
                          f"{label.strip()} ({len(shape)} corners)")
            print(f"Section holes   : {part.part_mark} +{len(found)} from {label.strip()}"
                  f" (z {', '.join(f'{h["member_z"]:+g}' for h in found)})")
        _doc.close()

    # A hole grid the detailer has stated, with the plate set on it. The plate
    # follows its holes rather than the other way round: they are the dimension
    # the sheet actually controls.
    for item in hole_grid or []:
        mark, _, spec = item.partition("=")
        grid, _, dia = spec.partition("@")
        along, _, across = grid.partition(":")
        x0, xp, nx = (float(v) for v in along.split(","))
        y0, yp, ny = (float(v) for v in across.split(","))
        part = next((p for _a, p in project.all_parts()
                     if p.part_mark == mark.strip()), None)
        if part is None:
            raise SystemExit(f"--hole-grid: no part {mark.strip()!r} on the sheet")
        # Named apart from the `stations` argument: sharing the name shadowed it
        # and a list of floats reached the code expecting PART=A,B,C strings.
        grid_x = [x0 + xp * i for i in range(int(nx))]
        acrosses = [y0 + yp * j for j in range(int(ny))]
        # The plate sits symmetrically on the run it carries, which is what puts
        # an equal edge distance at each end - 100 long on 50 centres leaves 25.
        span = float(part.manufacturing_length_mm or 0.0)
        wide = float(part.width_mm or 0.0)
        # The grid settles the direction as well as the position. Holes spread
        # along the member need that much plate along it, so the dimension that
        # spans them is the one that runs that way - which leaves the other
        # across the section and the thickness through the depth, against a
        # flange. No guess about which face: the clash check below decides that.
        need = grid_x[-1] - grid_x[0]
        if need > 0 and span >= need:
            axis, ref = (0.0, 0.0, 1.0), (0.0, 1.0, 0.0)
            prof = asm_of(project, part).main_part.profile
            hz = float(prof.depth_mm or 0.0) / 2.0
            tf = float(prof.flange_thickness_mm or 0.0)
            t = float(part.thickness_mm or 0.0)
            loc = (part.instance_placements or [(0.0, 0.0, 0.0)])[0]
            side = 1.0 if float(loc[2]) >= 0 else -1.0
            part.instance_axes = [(axis, ref)]
            # Across the member it runs out from the web face, the way the
            # plate it sits with does - not centred on the axis, which would
            # bury half of it in the web.
            wide = float(part.width_mm or 0.0)
            tw = float(prof.web_thickness_mm or 0.0)
            across = sum(h for h in acrosses) / len(acrosses)
            y_side = -1.0 if across < 0 else 1.0
            # A plate cantilevering off the web starts at the web face and runs
            # out - B-B and C-C both draw C11's as 240 from that face, reaching
            # 123.75 past the flange tip. Holes dimensioned "off the toe" are
            # still measured from the toe; that fixes the holes, not the edge.
            y_c = y_side * (tw / 2.0 + wide / 2.0)
            part.instance_placements = [
                (0.0, round(y_c, 2), round(side * (hz - tf) - side * t, 2))]
        near = (grid_x[0] + grid_x[-1]) / 2.0 - span / 2.0
        loc = (part.instance_placements or [(0.0, 0.0, 0.0)])[0]
        part.instance_placements = [(round(near + span / 2.0, 2),
                                     float(loc[1]), float(loc[2]))]
        loc_y = float((part.instance_placements or [(0, 0, 0)])[0][1])
        part.features.holes = [Hole(
            feature_id=f"{part.part_mark}-H{i * int(ny) + j + 1:02d}",
            kind="ROUND", diameter_mm=float(dia or 18.0),
            x_mm=round(x - near, 2), y_mm=round(y - loc_y + wide / 2.0, 2), face="v",
            datum="PLATE_LOCAL_FROM_STATED_GRID",
            coordinate_status="STATED_BY_DETAILER",
            validation_status=ReleaseState.REVIEW_REQUIRED,
            evidence=SourceEvidence(
                extraction_method="DERIVED",
                raw_value=f"grid {x:g} along, {y:g} across",
                note="stated by the detailer; the plate is set on the grid"),
        ) for i, x in enumerate(grid_x) for j, y in enumerate(acrosses)]
        print(f"Hole grid       : {part.part_mark} {int(nx)}x{int(ny)} at "
              f"{', '.join(f'{v:g}' for v in grid_x)} -> plate "
              f"{near:g}..{near + span:g}")

    # The plate's own outline, where it is not the rectangle the schedule names.
    # A schedule line gives the *blank* - B19 buys F3 as FL200*20 x 298 and F11
    # as PLT10*254.9 - and the view shows what is cut from it. Chamfer a plate's
    # corners or taper a haunch and the two no longer agree, so the cut size is
    # taken from the contour and the schedule's kept as the blank it is.
    for item in contour or []:
        mark, _, spec = item.partition("=")
        pts = []
        for pair in spec.split(";"):
            if not pair.strip():
                continue
            u, _, v = pair.partition(",")
            pts.append((float(u), float(v)))
        if len(pts) < 3:
            continue
        for _asm, part in project.all_parts():
            if part.part_mark != mark.strip():
                continue
            feats = part.features
            blank_u = float(part.manufacturing_length_mm or 0.0)
            blank_v = float(part.width_mm or 0.0)
            cut_u = max(u for u, _v in pts) - min(u for u, _v in pts)
            cut_v = max(v for _u, v in pts) - min(v for _u, v in pts)
            area = abs(sum(pts[i][0] * pts[(i + 1) % len(pts)][1]
                           - pts[(i + 1) % len(pts)][0] * pts[i][1]
                           for i in range(len(pts)))) / 2.0
            feats.contours = [Contour(
                contour_id=f"{part.part_mark}-OUT", points=pts, is_outer=True,
                closed=True, simple=True, area_mm2=round(area, 1),
                status="READ_FROM_THE_VIEW_THAT_DRAWS_THE_PART",
            )]
            part.manufacturing_length_mm = round(cut_u, 2)
            part.width_mm = round(cut_v, 2)
            if part.profile is not None:
                part.profile.width_mm = round(cut_v, 2)
            print(f"Contour         : {part.part_mark} cut to {len(pts)} sides, "
                  f"{cut_u:g} x {cut_v:g}, {area / 1e3:.1f} x10^3 mm2")
            if abs(cut_u - blank_u) > 1.0 or abs(cut_v - blank_v) > 1.0:
                # Recorded, never averaged: the blank is what is ordered and the
                # contour is what is made, and both are true.
                print(f"                  blank was {blank_u:g} x {blank_v:g} "
                      f"- kept as the blank, not reconciled")

    # Holes the sheet draws inside a plate's own outline. A plate detailed only
    # in a view - not in a section and not on the member - has its bores drawn
    # there and nowhere else, and nothing claims them: B19's four in F11 were
    # found on the sheet, assigned to no part, and the ledger then reconciled
    # 8 of 8 while the drawing showed twelve. A ledger only reconciles what it
    # was given, so the holes are given to the plate that holds them.
    for item in plate_holes or []:
        mark, _, spec = item.partition("=")
        for _asm, part in project.all_parts():
            if part.part_mark != mark.strip():
                continue
            made = []
            for n, one in enumerate(x for x in spec.split(";") if x.strip()):
                pos, _, dia = one.partition("@")
                u, _, v = pos.partition(",")
                made.append(Hole(
                    feature_id=f"{part.part_mark}-H{n + 1:02d}",
                    kind="ROUND", diameter_mm=float(dia), face="v",
                    x_mm=round(float(u), 2), y_mm=round(float(v), 2),
                    datum="PLATE_LOCAL_DSTV_X_ALONG_LENGTH_Y_ACROSS_WIDTH",
                    coordinate_status="READ_FROM_THE_VIEW_THAT_DRAWS_THE_PART",
                    validation_status=ReleaseState.EXTRACTED,
                    evidence=SourceEvidence(note=(
                        "drawn inside this plate's outline and on no other part")),
                ))
            part.features.holes = list(part.features.holes or []) + made
            print(f"Plate holes     : {part.part_mark} +{len(made)} read from the "
                  f"view that draws it")

    # A run of holes in the member itself, stated as a grid. A shortened view
    # draws its hole chain at an even schematic pitch - B10's ticks sit 200 mm
    # apart on the member's own scale while labelled 110 - so the tick positions
    # cannot be measured and only the printed values are true. Stating the run
    # is then the honest way in: x0,pitch,count:height@diameter, the height
    # measured up from the outside of the bottom flange, as the sheet gives it.
    for item in member_holes or []:
        grid, _, dia = item.partition("@")
        along, _, up = grid.partition(":")
        x0, pitch, n = (float(v) for v in along.split(","))
        for asm, main in [(a, a.main_part) for a in
                          (sh for s2 in project.sheets for sh in s2.assemblies)]:
            if main is None:
                continue
            prof = main.profile
            hz = float(prof.depth_mm or 0.0) / 2.0
            made = []
            start = len((main.features.holes if main.features else None) or [])
            for i in range(int(n)):
                made.append(Hole(
                    feature_id=f"{main.part_mark}-H{start + i + 1:03d}",
                    kind="ROUND", diameter_mm=float(dia), face="v",
                    x_mm=round(x0 + i * pitch, 2),
                    y_mm=round(float(up), 2),
                    datum="MEMBER_LOCAL_X_FROM_END1_Y_UP_FROM_THE_BOTTOM_FLANGE",
                    coordinate_status="STATED_BY_THE_DETAILER",
                    validation_status=ReleaseState.EXTRACTED,
                    evidence=SourceEvidence(note=(
                        "run stated as a grid: the view is shortened and its "
                        "hole chain is drawn at a schematic pitch, so only the "
                        "printed values are true")),
                ))
            main.features.holes = list(main.features.holes or []) + made
            print(f"Member holes    : {main.part_mark} +{len(made)} at "
                  f"{x0:g} pitch {pitch:g}, {float(up):g} up from the bottom flange")

    # Lay a plate on a raked cut rather than square to the member. An end plate
    # seats on the cut it closes, so its own normal is the cut's normal - B10's
    # F22 and F25 are both drawn at 9.46 degrees, and square they meet the
    # member along one edge only. The weld rules already know how to follow a
    # raked contact; what they need is the plate actually lying in that plane.
    for item in rake or []:
        mark, _, deg = item.partition("=")
        a = math.radians(float(deg))
        for _asm, part in project.all_parts():
            if part.part_mark != mark.strip():
                continue
            # Every instance, not just those that already had a frame. Stations
            # are applied later and create the rest, so raking only what exists
            # at this moment left B10's second F24 square while its twin leaned.
            axes = list(part.instance_axes or [])
            n_inst = max(len(part.instance_placements or []), len(axes), 1)
            out = []
            for j in range(n_inst):
                axis, ref = (axes[j] if j < len(axes)
                             else ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0)))
                sgn = 1.0 if float(axis[0]) >= 0 else -1.0
                out.append(((sgn * math.cos(a), 0.0, math.sin(a)), ref))
            part.instance_axes = out
            part.instance_notes = [
                (n + f"; laid on the cut, raked {float(deg):g} deg").strip("; ")
                for n in (part.instance_notes or [""] * len(part.instance_axes))]
            print(f"Raked           : {part.part_mark} laid on the cut at "
                  f"{float(deg):g} deg")

    # A plate on the web line: a haunch or a web extension, its thickness
    # straddling the web rather than lying against a face of it. B19's F3 is one,
    # and Tekla says so too - "On plane: Middle".
    for item in on_web_line or []:
        mark, _, spec = item.partition("=")
        station, _, top = spec.partition(":")
        for _asm, part in project.all_parts():
            if part.part_mark != mark.strip():
                continue
            prof = _asm.main_part.profile
            hz = float(prof.depth_mm or 0.0) / 2.0
            t = float(part.thickness_mm or 0.0)
            u_span = float(part.manufacturing_length_mm or 0.0)
            v_span = float(part.width_mm or 0.0)
            # The profile is centred on its placement, so the placement sits half
            # a span from the contour's own zero in each direction.
            x = float(station) + v_span / 2.0
            # The contour's u runs down from the plate's top edge, so the
            # placement sits half a span *below* the stated top, not above it.
            z = (-hz + float(top)) - u_span / 2.0
            part.instance_placements = [(round(x, 2), round(-t / 2.0, 2), round(z, 2))]
            part.instance_axes = [((0.0, 1.0, 0.0), (1.0, 0.0, 0.0))]
            part.instance_labels = part.instance_labels or [f"{part.part_mark}-01"]
            part.instance_notes = [
                f"on the web line, straddling it {t / 2.0:g} mm each side; "
                f"its near end at {float(station):g} and its top {float(top):g} "
                "from the outside of the bottom flange"]
            part.placement_status = "PLACED_ON_THE_WEB_LINE"
            part.nc_block_reasons = [r for r in (part.nc_block_reasons or [])
                                     if not r.startswith("PART_PLACEMENT_")]
            print(f"On the web line : {part.part_mark} straddling the web, "
                  f"x {float(station):g}..{float(station) + v_span:g}")

    # A non-square end stated by the detailer. The reader derives a rake where
    # it can corroborate one, but a shortened view whose end detail is drawn
    # away from the member gives it nothing to work with - B10's far end is
    # raked 9.5 degrees on four independent outline edges and came out square.
    # Without the rake, anything seated on that end is placed on a plane that
    # is not there.
    for item in end_cut or []:
        mark, _, spec = item.partition("=")
        ang, _, which = spec.partition(":")
        which = (which or "FINISH").strip().upper()
        for asm, part in project.all_parts():
            if part.part_mark != mark.strip():
                continue
            prof = part.profile
            L = float(part.manufacturing_length_mm or 0.0)
            a = math.radians(float(ang))
            out = 1.0 if which == "FINISH" else -1.0
            # The plane's normal points out of the member, rotated off square in
            # the x-z plane by the stated angle.
            nrm = (out * math.cos(a), 0.0, math.sin(a))
            x0 = L if which == "FINISH" else 0.0
            part.features.end_cuts = [
                c for c in (part.features.end_cuts or []) if c.end != which
            ] + [EndCut(end=which, normal=nrm, x_at_centre=x0,
                        angle_deg=float(ang), source="STATED_BY_THE_DETAILER")]
            print(f"End cut         : {part.part_mark} {which} raked {float(ang):g} deg, "
                  f"plane through {x0:g} on the axis")

    # A plate that starts at the web face and reaches outward. A stiffener only
    # as wide as the web-to-tip space is not centred on the web - it fills one
    # side of the section and the other side is either empty or holds its pair.
    # B19 has both: F13 on one face at three stations, F20 on the other at two,
    # and a cantilever plate F11 that leaves the section altogether.
    for mark in from_web or []:
        for asm, part in project.all_parts():
            if part.part_mark != mark.strip():
                continue
            prof = asm.main_part.profile if asm.main_part else None
            tw = float((prof.web_thickness_mm if prof else 0.0) or 0.0)
            reach = float(part.width_mm or 0.0)
            near = tw / 2.0
            centre = near + reach / 2.0
            locs = [(float(a), round(centre, 2), float(c))
                    for a, b, c in (part.instance_placements or [])]
            part.instance_placements = locs
            part.instance_notes = [
                (n + f"; springs from the web face, reaching {reach:g} mm out"
                 ).strip("; ")
                for n in (part.instance_notes or [""] * len(locs))]
            print(f"From the web    : {part.part_mark} x{len(locs)} "
                  f"{near:g}..{near + reach:g} across the member")

    for mark in mirror or []:
        for _asm, part in project.all_parts():
            if part.part_mark != mark.strip():
                continue
            locs = [(float(a), -float(b), float(c))
                    for a, b, c in (part.instance_placements or [])]
            part.instance_placements = locs
            axes = part.instance_axes or []
            part.instance_axes = [((ax[0], -ax[1], ax[2]), rf) for ax, rf in axes]
            part.instance_notes = [
                (n + "; on the far face of the web").strip("; ")
                for n in (part.instance_notes or [""] * len(locs))]
            print(f"Mirrored        : {part.part_mark} to the far side of the web")

    # Stations for a multi-instance part, given where the ordinates cannot be
    # bound to each copy.
    for item in stations or []:
        mark, _, spec = item.partition("=")
        xs = [float(v) for v in spec.split(",") if v.strip()]
        for _asm, part in project.all_parts():
            if part.part_mark != mark.strip():
                continue
            loc = (part.instance_placements or [(0.0, 0.0, 0.0)])[0]
            # Instances repeating a station sit either side of the web: a pair of
            # stiffeners at one connection is drawn as one line pair in the
            # elevation, because one hides the other exactly.
            seen: dict[float, int] = {}
            placed_xy = []
            tw = float(asm_of(project, part).main_part.profile.web_thickness_mm or 0.0)
            wide = float(part.width_mm or 0.0)
            for x in xs:
                k = seen.get(x, 0)
                seen[x] = k + 1
                side = 1.0 if k % 2 == 0 else -1.0
                prior = (part.instance_placements or [])
                own = float(prior[len(placed_xy)][1]) if len(placed_xy) < len(prior)                     else float(loc[1])
                y = (side * (tw / 2.0 + wide / 2.0)) if len(xs) != len(set(xs)) else own
                placed_xy.append((x, y, float(loc[2])))
            part.instance_placements = placed_xy
            part.instance_labels = [f"{part.part_mark}-{i + 1:02d}"
                                    for i in range(len(xs))]
            part.instance_notes = ["station stated by the detailer"] * len(xs)
            part.placement_status = "PLACED_FROM_STATED_STATIONS"
            part.nc_block_reasons = [r for r in (part.nc_block_reasons or [])
                                     if not r.startswith("PART_PLACEMENT_")]
            print(f"Stations        : {part.part_mark} at "
                  f"{', '.join(f'{x:g}' for x in xs)}")

    # A hole drawn within a plate's outline belongs to that plate. Read from the
    # elevation it lands inside the member band and is claimed by the member, so
    # a column that is never drilled comes out full of holes.
    # A hole drawn inside a plate's outline belongs to the plate, not to the
    # member behind it. **This is the default**, not something to ask for: the
    # member is only drilled where its own detail says so, and on C13, B19 and
    # B32 the member came out wrongly drilled because nobody named the plate.
    # Naming one in --holes-belong-to still works, and --member-is-drilled opts
    # a plate out where the member really is bored through.
    # Only a plate bored *across* the member claims by default. Its bolts pass
    # through the web, and a web hole under its outline can be nothing else.
    # A plate bored along the member - a fin off the web, a plate lying flat -
    # is bored the same way a flange hole is, so a footprint match alone does
    # not tell them apart: defaulting it took six of C11's flange holes off the
    # member and gave them to F16, P16 and F54, none of which reach a flange.
    # That case still works when the plate is named in --holes-belong-to.
    def _across(q):
        ax = (q.instance_axes or [((1.0, 0.0, 0.0), (0.0, 1.0, 0.0))])[0]
        return abs(float(ax[0][1])) > 0.9

    claim = [q.part_mark for _a, q in project.all_parts()
             if q.part_type == "PLATE" and (q.instance_placements or [])
             and _across(q)
             and q.part_mark not in {m.strip() for m in (member_is_drilled or [])}]
    for mark in list(holes_belong_to or []) + [m for m in claim
                                               if m not in (holes_belong_to or [])]:
        for asm, part in project.all_parts():
            if part.part_mark != mark.strip():
                continue
            main = asm.main_part
            mine = (main.features.holes if main.features else None) or []
            spans = []
            for i, loc in enumerate(part.instance_placements or []):
                axes = part.instance_axes or []
                axis, ref = (axes[i] if i < len(axes)
                             else ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0)))
                along = (float(part.width_mm or 0.0) if abs(float(ref[0])) > 0.9
                         else float(part.manufacturing_length_mm or 0.0))
                spans.append((float(loc[0]) - along / 2.0, float(loc[0]) + along / 2.0))
            # Only holes a bolt through this plate could make. A plate on the
            # flange toes is bored across the member, so it can claim the web
            # holes; it cannot claim holes through a flange, whose bolts run the
            # other way. C13's pair at 3390 is the member's own and went with the
            # rest until this was checked.
            axes0 = (part.instance_axes or [((1.0, 0.0, 0.0), (0.0, 1.0, 0.0))])[0]
            across_member = abs(float(axes0[0][1])) > 0.9
            faces = {"v"} if across_member else {"o", "u"}
            keep, moved = [], []
            for h in mine:
                if plate_claims_the_hole(h, spans, across_member):
                    moved.append(h)
                else:
                    keep.append(h)
            if not moved:
                continue
            main.features.holes = keep
            # Into the plate's own frame. A hole carried across still holding a
            # member station puts 1290 where the plate expects 0..300, and the
            # profile built from it runs thousands of millimetres off.
            prof_m = main.profile
            hz = float(prof_m.depth_mm or 0.0) / 2.0
            near = min(a for a, _b in spans)
            L_p = float(part.manufacturing_length_mm or 0.0)
            for h in moved:
                station = float(h.x_mm)
                inst = min(spans, key=lambda ab: abs((ab[0] + ab[1]) / 2.0 - station))
                z = float(h.y_mm) - hz           # up from the bottom flange to z
                h.x_mm = round(z + L_p / 2.0, 2)
                h.y_mm = round(station - inst[0], 2)
                h.datum = "PLATE_LOCAL_REASSIGNED_FROM_THE_MEMBER"
                if h.evidence:
                    h.evidence.note = (
                        (h.evidence.note or "") +
                        f"; drawn inside {part.part_mark}, so it is the plate's "
                        "hole and not the member's").strip("; ")
            # A part detailed once but fitted three times is drawn three times
            # on the elevation, and its own detail draws the same bores again.
            existing = list(part.features.holes or [])
            moved, dropped = drop_repeat_readings(existing, moved)
            part.features.holes = existing + moved
            if not (moved or dropped):
                continue
            print(f"Holes reassigned: {len(moved)} from {main.part_mark} to "
                  f"{part.part_mark}"
                  + (f" ({dropped} repeat readings of the same bore dropped)"
                     if dropped else ""))

    # Plates rebuilt from the section that cuts them. A section read as a plane
    # gives a plate's level, its thickness and its reach across in one go, which
    # is what a dimension at a time never settled.
    if from_section:
        from .pdf_vector import extract as _ex
        from .pdf_layout import build_layout as _lay_fn
        import pymupdf as _fz
        _d = _fz.open(str(pdf)); _idx = _ex(_d[page]); _lay = _lay_fn(_idx)
        _sc = (diag.get("scale") or {}).get("pt_per_mm")
        for item in from_section:
            mark, _, label = item.partition("=")
            view = next((v for v in _lay.views if v.label == label.strip()), None)
            asm = next((a for a, q in project.all_parts()
                        if q.part_mark == mark.strip()), None)
            part = next((q for _a, q in project.all_parts()
                         if q.part_mark == mark.strip()), None)
            if view is None or part is None or not _sc:
                raise SystemExit(f"--from-section: {item!r} names no view or part")
            lab = next((t for t in _idx.texts if t.text.strip() == label.strip()), None)
            near = ((lab.cx - 350, lab.cy - 330, lab.cx + 350, lab.cy - 5)
                    if lab is not None else None)
            found = plates_in_section(_idx, view, _sc, asm.main_part, near=near)
            t = float(part.thickness_mm or 0.0)
            match = [pl for pl in found if abs(pl["thickness_mm"] - t) <= 0.6]
            if not match:
                project.warnings.append(
                    f"{part.part_mark}: {label.strip()} cuts no plate {t:g} mm thick")
                continue
            pl = match[0]
            wide = abs(pl["y_hi"] - pl["y_lo"])
            tw = float(asm.main_part.profile.web_thickness_mm or 0.0)
            side = -1.0 if (pl["y_lo"] + pl["y_hi"]) / 2.0 < 0 else 1.0
            locs = list(part.instance_placements or [])
            # Level and reach from the section; the station stays where the
            # ordinates put it, one instance per station.
            part.instance_axes = [((0.0, 0.0, 1.0), (1.0, 0.0, 0.0))] * len(locs)
            part.width_mm = float(part.width_mm or 0.0)
            part.instance_placements = [
                (float(loc[0]), round(side * (tw / 2.0 + wide / 2.0), 2),
                 round(pl["z_lo"], 2)) for loc in locs]
            part.instance_notes = [
                f"rebuilt from {label.strip()}: {pl['thickness_mm']:g} mm thick at "
                f"z {pl['z_lo']:+g}, reaching {wide:g} mm from the web face"
            ] * len(locs)
            print(f"From section    : {part.part_mark} x{len(locs)} at z "
                  f"{pl['z_lo']:+g}..{pl['z_hi']:+g}, {wide:g} off the web")
        _d.close()

    # Plates bearing on the toes of the flanges. The face lands on the tips, so
    # the thickness runs outward from the tip plane and the other two dimensions
    # stand in that plane - along the member and across the depth.
    for mark in on_toes or []:
        for asm, part in project.all_parts():
            if part.part_mark != mark.strip():
                continue
            prof = asm.main_part.profile
            tip = float(prof.width_mm or 0.0) / 2.0
            t = float(part.thickness_mm or 0.0)
            locs = list(part.instance_placements or [])
            # Each instance keeps the face it was read on. C13's F55 has the two
            # end plates on one face and the middle one opposite, and taking the
            # side from the first instance threw that away - three plates on one
            # face where the drawing alternates.
            sides = [-1.0 if float(loc[1]) < 0 else 1.0 for loc in locs]
            part.instance_axes = [((0.0, sd, 0.0), (1.0, 0.0, 0.0)) for sd in sides]
            part.instance_placements = [
                (float(loc[0]), round(sd * tip, 2), float(loc[2]))
                for loc, sd in zip(locs, sides)]
            part.instance_notes = [
                f"bearing on the toes of the flanges, {t:g} mm proud of the tip"
            ] * len(locs)
            print(f"On the toes     : {part.part_mark} x{len(locs)}, faces at y "
                  + ", ".join(f"{sd * tip:+g}" for sd in sides))

    # Plates lying flat against the web. The face bears on the web, so the
    # thickness runs across the member and the other two dimensions stand in the
    # web's own plane - up the member and across the depth.
    for item in on_web or []:
        mark, _, value = item.partition("=")
        for asm, part in project.all_parts():
            if part.part_mark != mark.strip():
                continue
            prof = asm.main_part.profile
            tw = float(prof.web_thickness_mm or 0.0)
            t = float(part.thickness_mm or 0.0)
            w = float(part.width_mm or 0.0)
            Lp = float(part.manufacturing_length_mm or 0.0)
            locs = list(part.instance_placements or [(0.0, 0.0, 0.0)])
            side = -1.0 if float(locs[0][1]) < 0 else 1.0
            # width runs up the member, length across the depth. Every instance
            # keeps its own station - a part bolted at three places is three
            # plates, not one.
            part.instance_axes = [((0.0, side, 0.0), (1.0, 0.0, 0.0))] * len(locs)
            part.instance_placements = [
                (round(float(value) + w / 2.0, 2) if value else float(loc[0]),
                 round(side * tw / 2.0, 2), float(loc[2])) for loc in locs]
            part.instance_notes = [
                f"flat on the web face, {w:g} mm along the member, "
                f"{Lp:g} across the depth"] * len(locs)
            print(f"On the web      : {part.part_mark} x{len(locs)}, {t:g} thick "
                  f"on the web face, {w:g} along the member")

    # Plates that lie flat. A plate whose two face dimensions happen to fit
    # between the flanges looks like a stiffener and is not one: C11's F53 and
    # F54 are horizontal contour plates, and standing them upright gave them a
    # stiffener's three contacts against steel they never touch.
    for item in flat or []:
        mark, _, plane = item.partition("=")
        # Which way "up" runs. On a column the member's own axis is up, so a
        # horizontal plate's thickness runs along it - that is C11's F53 and F54.
        # On a beam the axis is horizontal and up is the depth direction, so the
        # same flat plate has its thickness across the depth instead. Naming the
        # plane keeps both without either guessing at the member's attitude.
        across_the_depth = plane.strip().upper() in ("DEPTH", "ACROSS_THE_DEPTH")
        for asm, part in project.all_parts():
            if part.part_mark != mark.strip():
                continue
            locs = list(part.instance_placements or [])
            axis = (0.0, 0.0, 1.0) if across_the_depth else (1.0, 0.0, 0.0)
            ref = (0.0, 1.0, 0.0)
            part.instance_axes = [(axis, ref)] * len(locs)
            where = "across the depth" if across_the_depth else "up the member"
            part.instance_notes = [
                (n + f"; laid flat - a horizontal plate, its thickness {where}"
                 ).strip("; ")
                for n in (part.instance_notes or [""] * len(locs))]
            print(f"Flat            : {part.part_mark} x{len(locs)} laid flat, "
                  f"{part.thickness_mm:g} mm {where}")

    # A level stated from the outside of the bottom flange. A plate set this way
    # bears on nothing - it is welded to the web at a height - so it is neither
    # seated on a flange face nor flush with one.
    for item in level or []:
        mark, _, value = item.partition("=")
        for asm, part in project.all_parts():
            if part.part_mark != mark.strip():
                continue
            prof = asm.main_part.profile
            hz = float(prof.depth_mm or 0.0) / 2.0
            t = float(part.thickness_mm or 0.0)
            # The level is given to the plate's top face where the plate hangs
            # below it - B-B measures F16's 10 mm strip ending at 158, not
            # starting there. Stated as "to the top" with a leading ^.
            raw = str(value)
            to_top = raw.startswith("^")
            v = float(raw.lstrip("^"))
            under = -hz + v - (t if to_top else 0.0)
            loc = (part.instance_placements or [(0.0, 0.0, 0.0)])[0]
            axes = part.instance_axes or [((1.0, 0.0, 0.0), (0.0, 1.0, 0.0))]
            axis, ref = axes[0]
            # Where the placement sits in the plate decides what the level means
            # to it. A plate whose thickness runs up the member is located by its
            # underside, so the level is the placement outright. A plate standing
            # on edge is located by its centre, and handing it the underside drops
            # it by half its height - B19's F4 went to -462..-57 when the sheet
            # puts it at -260..145.
            if abs(float(axis[2])) > 0.9:
                z = under if float(axis[2]) >= 0 else under + t
            else:
                third = (axis[0] * ref[1] - axis[1] * ref[0])
                height = float(
                    part.manufacturing_length_mm if abs(third) > 0.9
                    else part.width_mm or 0.0) or 0.0
                z = under + height / 2.0
            part.instance_placements = [(float(loc[0]), float(loc[1]), round(z, 2))]
            part.instance_notes = (part.instance_notes or [""])
            part.instance_notes[0] = (
                f"{part.instance_notes[0]}; {'top' if to_top else 'underside'} "
                f"{v:g} mm above the outside of the bottom flange, welded to the "
                "web at that level").strip("; ")
            print(f"Level           : {part.part_mark} z {under:+g}..{under + t:+g} "
                  f"({'top' if to_top else 'underside'} at {v:g} above the bottom flange)")

    # Steel does not penetrate steel, and that is what settles which side of a
    # flange a plate bears on. A flange-mounted plate that clashes where it was
    # seated is tried on the other face, and kept there only if that clears it.
    # Run last, once every plate has been seated: a clash reported before the
    # seating step is one the seating then fixes, and reporting it anyway sends
    # someone to look at steel that is already right.
    clashes = check_no_clashes(project)
    if clashes:
        involved = {c["a"].split("-")[0] for c in clashes} | {c["b"].split("-")[0]
                                                             for c in clashes}
        flipped = []
        for asm, part in project.all_parts():
            if part.part_type != "PLATE" or part.part_mark not in involved:
                continue
            before = [tuple(loc) for loc in (part.instance_placements or [])]
            if not flip_to_outer_flange(part, asm.main_part):
                continue
            if len(check_no_clashes(project)) < len(clashes):
                flipped.append(part.part_mark)
                clashes = check_no_clashes(project)
            else:
                part.instance_placements = before      # no better: put it back
        if flipped:
            diag["flipped_to_outer_flange"] = flipped
            print(f"Flipped outside : {', '.join(flipped)} (it clashed on the inner face)")
    if clashes:
        diag["clashes"] = clashes
        for c in clashes:
            project.warnings.append(f"CLASH: {c['detail']}")
            print(f"Clash           : {c['detail']}")

    if stated or derived or seated or flushed:
        classify_end_plates(project)
        grade_project(project)

    # Welds come from the detailing rules applied to the assembly's own geometry,
    # not from a model: the same rules then hold for a drawing-only run. Any welds
    # read from a model above are kept in the evidence file for comparison.
    #
    # They are also the slowest thing here and the last thing wanted when the
    # question is "what are the parts and holes" - so the whole stage is skippable
    # and nothing downstream assumes it ran. A skipped run says so in the evidence
    # rather than reporting zero welds, which is what a genuinely unwelded
    # assembly reports.
    if skip_welds:
        # Recorded beside weld_rules, never inside it: that key is a map of
        # assembly mark to weld report, and putting a flag in it hands every
        # reader a bool where it expects a report.
        diag["weld_rules"] = {}
        diag["welds_skipped"] = {
            "reason": "WELDS_NOT_REQUESTED",
            "note": "no weld was generated or written; this is not a finding "
                    "that the assembly has none",
        }
        if mech:
            diag.pop("welds_skipped")
            diag["weld_rules"] = {
                a.assembly_mark: {"welds": len(a.welds), "source": "ISO 2553 callouts",
                                  "total_length_mm": diag.get("weld_length_mm")}
                for s in project.sheets for a in s.assemblies}
    for sheet in (() if skip_welds else project.sheets):
        for asm in sheet.assemblies:
            kind, size = _weld_size_from_notes(sheet.general_notes) or ("a", 4.0)
            info = generate_welds(asm, size, kind)
            # The note gives the default; a weld symbol overrides it per joint.
            # The sheet's own letter is the default for a bare numeral beside
            # a symbol, so one drawing cannot be read in two conventions.
            symbols = dedupe(extract_symbols(idx_for_symbols,
                                             drawings_for_symbols, kind))
            info["symbols"] = apply_to_welds(
                asm, symbols, idx_for_symbols, None, None,
                member_band=_member_page_extent(idx_for_symbols, asm),
                elevation_scale=_elevation_scale(diag),
            )
            # Both, and which the sheet actually stated. Recording only one
            # number is how the two got confused in the first place.
            info["default_size_from_note"] = {"kind": kind, "value": size}
            info["default_throat_a_mm"], info["default_leg_z_mm"] = \
                fillet_sizes(kind, size)
            diag.setdefault("weld_rules", {})[asm.assembly_mark] = info

    # Decisions a reviewer already made, applied before release is graded so a
    # settled question stops blocking. Nothing here rewrites what the sheet says;
    # it clears the blocker the unknown raised and records who answered.
    if store.decisions:
        store.apply(project, pdf.stem)
        grade_project(project)
    diag["decisions"] = store.report(pdf.stem)
    diag["open_questions"] = store.open_questions(project, pdf.stem)

    if reviewer:
        approved = [
            p.part_mark for _a, p in project.all_parts() if approve_for_nc(p, reviewer)
        ]
        refused = [
            p.part_mark for _a, p in project.all_parts() if p.part_mark not in approved
        ]
        diag["reviewer"] = {"name": reviewer, "approved": approved, "refused": refused}

    ifc_path = out_dir / f"{stem}_Fabrication_Manufacturing_View_Draft.ifc"
    writer = FmvWriter(project, schema=schema, author=author or "pdf_fabrication_interpreter")
    writer.build()
    writer.write(ifc_path)
    ifc_check = validate_ifc(ifc_path)
    # Count every feature back out of the file that was actually written.
    # Extraction is not where features go missing; the write is.
    ledger = reconcile_features(project, ifc_path)
    diag["feature_ledger"] = ledger
    for err in ledger["errors"]:
        project.warnings.append(err)

    features_path = write_features_json(project, out_dir / f"{stem}_Fabrication_Features.json")
    # The per-feature evidence sidecar the editor loads a part from. Every IFC
    # this writer produces already *names* one in
    # Pset_DrawingEvidence.EvidenceJSONURI, and only the ELTEL route was
    # writing it - so a MERK model named a file that was not there, the
    # editor's fallback glob picked up the summary features file instead, and
    # loading C1 failed on a missing key rather than on a missing sidecar.
    from .feature_evidence import write as write_feature_evidence
    editor_path = write_feature_evidence(project, ifc_path)
    evidence_path = write_evidence_json(project, diag, out_dir / f"{stem}_Evidence_and_Validation.json")
    register_path = write_nc_register(project, out_dir / f"{stem}_NC_Release_Register.csv")
    from . import bill_of_work
    bow_rows = bill_of_work.rows_for(project, diag, drawing=stem)
    bow_path = bill_of_work.write(bow_rows, out_dir / f"{stem}_Bill_of_Work.csv")

    prov, doc = intake(pdf, page_index=page)
    idx = extract(doc[page])
    layout = build_layout(idx)
    doc.close()
    overlay_target = out_dir / f"{stem}_Source_Evidence_Overlay.pdf"
    try:
        overlay_path = build_overlay(pdf, overlay_target, idx, layout, project, diag, page)
    except Exception as exc:                      # e.g. the file is open in a viewer
        overlay_path = None
        diag["overlay_error"] = f"{type(exc).__name__}: {exc}"
        print(f"warning: overlay not written ({exc})", file=sys.stderr)

    outputs = {
        "IFC draft": ifc_path.name,
        "Features JSON": features_path.name,
        "Feature evidence": editor_path.name,
        "Evidence JSON": evidence_path.name,
        **({"Evidence overlay": overlay_path.name} if overlay_path else {}),
        "NC release register": register_path.name,
        "Bill of work": bow_path.name,
    }
    report_path = write_report(project, diag, ifc_check, outputs, out_dir / f"{stem}_Validation_Report.md")
    outputs["Validation report"] = report_path.name

    return {
        "project": project,
        "diag": diag,
        "ifc_check": ifc_check,
        "outputs": {k: str(out_dir / v) for k, v in outputs.items()},
    }


# ---------------------------------------------------------------------------
# Batch mode
#
# Interpreter and library start-up costs about eight times what converting a
# drawing does, so a folder is converted inside one process instead of paying
# that cost per sheet.
# ---------------------------------------------------------------------------

#: Overrides that describe one drawing's own parts. They cannot carry across a
#: folder, so batch mode refuses them rather than quietly applying one
#: drawing's stations to every other sheet.
PER_DRAWING_FLAGS = {
    "section_station": "--section-station", "centre_on": "--centre-on",
    "behind": "--behind", "flush": "--flush", "plate_dim": "--plate-dim",
    "section_holes": "--section-holes", "hole_grid": "--hole-grid",
    "level": "--level", "flat": "--flat", "on_web": "--on-web",
    "on_toes": "--on-toes", "from_section": "--from-section",
    "stations": "--stations", "mirror": "--mirror", "from_web": "--from-web",
    "contour": "--contour", "on_web_line": "--on-web-line",
    "plate_holes": "--plate-holes", "end_cut": "--end-cut",
    "member_holes": "--member-holes", "rake": "--rake",
    "holes_belong_to": "--holes-belong-to",
    "member_is_drilled": "--member-is-drilled",
}

BATCH_COLUMNS = ["drawing", "seconds", "parts", "validated", "candidate",
                 "base_only", "holes", "welds", "scale", "ifc_issues",
                 "features_lost", "blockers", "open_conflicts", "error"]


def _batch_row(name: str, result: dict, seconds: float) -> dict:
    """Flatten one conversion into the plain data a batch report needs."""
    project = result["project"]
    parts = project.all_parts()
    status: dict[str, int] = {}
    holes = 0
    for _asm, part in parts:
        key = part.geometry_status.value
        status[key] = status.get(key, 0) + 1
        holes += len(part.features.holes)
    led = result["diag"].get("feature_ledger") or {}
    welds = sum(r["welds"] for r in (result["diag"].get("weld_rules") or {}).values())
    return {
        "drawing": name,
        "seconds": round(seconds, 2),
        "parts": len(parts),
        "validated": status.get("VALIDATED_FEATURE_GEOMETRY", 0),
        "candidate": status.get("CANDIDATE_FEATURES", 0),
        "base_only": status.get("BASE_SOLID_ONLY", 0),
        "holes": holes,
        "welds": "-" if result["diag"].get("welds_skipped") else welds,
        # Driven off the blocker, not the per-view calibration flag: the
        # blocker is what actually holds NC release, and on this drawing set it
        # caught eight sheets the calibration flag called resolved.
        "scale": "UNRESOLVED" if any("SCALE_UNRESOLVED" in b for b in project.blockers) else "ok",
        "ifc_issues": len(result["ifc_check"]["issues"]),
        "features_lost": any(not r["accounted"] for r in led.get("rows", [])),
        "blockers": len(project.blockers),
        "open_conflicts": sum(1 for c in project.conflicts
                              if c.resolution is Resolution.REQUIRES_REVIEW),
        "error": "",
    }


def _batch_job(task: tuple) -> dict:
    """Convert one drawing. Never raises: a failure comes back as a row."""
    (pdf, out_dir, schema, page, author, reviewer,
     nc1_dir, adopt, tekla, skip_welds, decisions) = task
    t0 = time.perf_counter()
    name = Path(pdf).stem
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            result = convert(
                Path(pdf), Path(out_dir), schema, page, author,
                reviewer=reviewer, skip_welds=skip_welds,
                decisions=Path(decisions) if decisions else None,
                nc1_dir=Path(nc1_dir) if nc1_dir else None,
                adopt_from_source=adopt,
                tekla_ifc=Path(tekla) if tekla else None)
        return _batch_row(name, result, time.perf_counter() - t0)
    except Exception as exc:              # one bad sheet must not stop the run
        row = dict.fromkeys(BATCH_COLUMNS, 0)
        row.update(drawing=name, seconds=round(time.perf_counter() - t0, 2),
                   scale="-", features_lost=False,
                   error=f"{type(exc).__name__}: {exc}"[:180])
        return row


def _price(args, bill: Path) -> None:
    """Price a written bill of work when a rates table was given."""
    if not getattr(args, "rates", None):
        return
    from . import bill_of_work, pricing
    rates = pricing.load(args.rates)
    stem = bill.stem.replace("_Bill_of_Work", "").replace("bill_of_work", "job")
    p1, p2, total = pricing.write(bill_of_work.read(bill), rates, bill.parent, stem)
    print(f"Price           : {total['cost']:,.2f} {rates.get('currency', '')}"
          + (f"  - {total['unpriced_lines']} line(s) UNPRICED, total incomplete"
             if total["unpriced_lines"] else "") + f"  ({p2.name})")


def run_batch(args) -> int:
    """Convert every PDF in a folder and report one line each."""
    used = [flag for dest, flag in PER_DRAWING_FLAGS.items() if getattr(args, dest, None)]
    if used:
        print("error: these describe a single drawing's parts and cannot apply to "
              "a folder: " + ", ".join(sorted(used)), file=sys.stderr)
        return 2

    from .pdf_pages import split
    pdfs = []
    for p in sorted(q for q in args.pdf.iterdir()
                    if q.is_file() and q.suffix.lower() == ".pdf"):
        # A combined PDF is read sheet by sheet, each as its own drawing.
        pdfs += split(p, args.out / "_pages") if args.page is None else [p]
    args.page = args.page or 0
    if not pdfs:
        print(f"error: no PDFs in {args.pdf}", file=sys.stderr)
        return 2

    tasks = [(str(p), str(args.out / p.stem), args.schema, args.page, args.author,
              args.reviewer,
              str(args.nc1_dir) if args.nc1_dir else None,
              args.adopt_from_source,
              str(args.tekla_ifc) if args.tekla_ifc else None,
              args.skip_welds,
              str(args.decisions) if args.decisions else None)
             for p in pdfs]

    jobs = args.jobs if args.jobs > 0 else (os.cpu_count() or 1)
    jobs = max(1, min(jobs, len(tasks)))
    started = time.perf_counter()

    if jobs == 1:
        rows = [_batch_job(t) for t in tasks]
    else:
        from concurrent.futures import ProcessPoolExecutor
        with ProcessPoolExecutor(max_workers=jobs) as pool:
            rows = list(pool.map(_batch_job, tasks))
    elapsed = time.perf_counter() - started

    w = max(len(r["drawing"]) for r in rows)
    print(f"{'drawing':<{w}}  {'s':>5} {'part':>4} {'val':>4} {'cand':>4} "
          f"{'base':>4} {'hole':>5} {'weld':>5}  needs attention")
    for r in rows:
        flags = []
        if r["error"]:
            flags.append("FAILED " + r["error"])
        else:
            if r["welds"] == "-":
                flags.append("welds skipped")
            if r["scale"] != "ok":
                flags.append("scale UNRESOLVED")
            if r["ifc_issues"]:
                flags.append(f"{r['ifc_issues']} IFC issues")
            if r["features_lost"]:
                flags.append("*** FEATURES LOST IN WRITE ***")
            if r["open_conflicts"]:
                flags.append(f"{r['open_conflicts']} open conflicts")
            if r["blockers"]:
                flags.append(f"{r['blockers']} blockers")
        print(f"{r['drawing']:<{w}}  {r['seconds']:5.2f} {r['parts']:4} "
              f"{r['validated']:4} {r['candidate']:4} {r['base_only']:4} "
              f"{r['holes']:5} {str(r['welds']):>5}  " + "; ".join(flags))

    ok = [r for r in rows if not r["error"]]
    failed = [r for r in rows if r["error"]]
    summary_path = args.out / "batch_summary.csv"
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    with summary_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=BATCH_COLUMNS, delimiter=";")
        writer.writeheader()
        for r in rows:
            writer.writerow(r)

    # One bill of work for the job: every drawing's rows, then the totals.
    from . import bill_of_work
    bow = []
    for r in ok:
        sheet_bow = args.out / r["drawing"] / f"{r['drawing']}_Bill_of_Work.csv"
        if sheet_bow.is_file():
            bow.extend(bill_of_work.read(sheet_bow))
    bow_path = bill_of_work.write(bow, args.out / "bill_of_work.csv")
    bow_sum = bill_of_work.write_summary(bow, args.out / "bill_of_work_summary.csv")

    print("")
    print(f"Drawings        : {len(rows)}  ({len(ok)} converted, {len(failed)} failed)")
    print(f"Parts           : {sum(r['parts'] for r in ok)}  "
          f"({sum(r['validated'] for r in ok)} validated, "
          f"{sum(r['candidate'] for r in ok)} candidate, "
          f"{sum(r['base_only'] for r in ok)} base solid only)")
    weld_counts = [r["welds"] for r in ok if isinstance(r["welds"], int)]
    welds_total = sum(weld_counts) if weld_counts else "skipped"
    print(f"Holes / welds   : {sum(r['holes'] for r in ok)} / {welds_total}")
    print(f"Needing review  : {sum(1 for r in ok if r['scale'] != 'ok')} scale "
          f"unresolved, {sum(1 for r in ok if r['open_conflicts'])} with open conflicts")
    if any(r["features_lost"] for r in ok):
        print("*** FEATURES LOST IN WRITE on: "
              + ", ".join(r["drawing"] for r in ok if r["features_lost"]))
    unit = "worker" if jobs == 1 else "workers"
    print(f"Elapsed         : {elapsed:.1f} s on {jobs} {unit} "
          f"({elapsed / len(rows):.2f} s per drawing)")
    print(f"Summary         : {summary_path}")
    print(f"Bill of work    : {bow_path}  (totals: {bow_sum.name})")
    _price(args, bow_path)
    return 1 if failed else 0


def _console_tolerates_unicode() -> None:
    """Stop a console codepage from killing a finished conversion.

    Windows hands Python a cp1252 stdout, which cannot encode the file name of a
    Polish drawing. The conversion completed; printing where it had been written
    raised UnicodeEncodeError and took the exit code with it. A drawing is not
    less converted for being named in a language the console cannot spell.
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def main(argv: list[str] | None = None) -> int:
    _console_tolerates_unicode()
    ap = argparse.ArgumentParser(description="Convert a fabrication PDF into an IFC Fabrication Manufacturing View draft.")
    ap.add_argument("pdf", type=Path,
                    help="A drawing, or a folder of drawings to convert as a batch.")
    ap.add_argument("--rates", type=Path, default=None,
                    help="A rates table (see rates/example_rates.yaml). With it, the "
                         "bill of work is priced: *_Priced.csv and *_Price_Summary.csv.")
    ap.add_argument("--out", type=Path, default=Path("out"),
                    help="Output folder. In batch mode each drawing gets a "
                         "sub-folder named after it, beside a batch_summary.csv.")
    ap.add_argument("--notation", default=None, metavar="PROFILE",
                    help="The issuer's vocabulary to read the sheet with, from "
                         "rules/notation (e.g. eltel_pl). Detected from the sheet "
                         "when not given; the default is used if nothing scores.")
    ap.add_argument("--decisions", type=Path, default=None, metavar="FILE",
                    help="A decisions file from a review. Answers in it clear the "
                         "questions they settle; a missing file changes nothing, "
                         "which is what keeps the review step optional.")
    ap.add_argument("--no-welds", dest="skip_welds", action="store_true",
                    help="Skip weld generation. The parts, holes, copes and cuts "
                         "are unaffected; the evidence file records that welds "
                         "were not asked for rather than reporting none.")
    ap.add_argument("--jobs", type=int, default=1, metavar="N",
                    help="Batch only: worker processes. 1 (the default) keeps "
                         "one process, 0 uses every core.")
    ap.add_argument("--schema", default="IFC2X3", choices=["IFC2X3", "IFC4"])
    ap.add_argument("--page", type=int, default=None,
                    help="read only this page (0-based) of a combined PDF; "
                         "default: every page, each as its own sheet")
    ap.add_argument("--author", default=None)
    ap.add_argument(
        "--member-is-drilled",
        action="append",
        default=[],
        metavar="PART",
        help="Keep the member's holes on the member where this plate sits, "
             "against the default. Use where the member really is bored "
             "through - a clip angle bolted to the web - rather than the plate "
             "carrying its own bolts.",
    )
    ap.add_argument(
        "--holes-belong-to",
        action="append",
        default=[],
        metavar="PART",
        help="Give the member's holes at a plate's stations to that plate, e.g. "
             "--holes-belong-to F55. A hole drawn inside a plate's outline "
             "belongs to the plate, not to the member behind it - a plate "
             "bearing on the flange toes is bolted to what frames in, and the "
             "column itself is never drilled.",
    )
    ap.add_argument(
        "--contour",
        action="append",
        default=[],
        metavar="PART=U0,V0;U1,V1;...",
        help="The plate's own outline in its local mm, where the view shows it "
             "cut from the schedule's blank - e.g. a chamfered plate or a "
             "tapered haunch. The cut size is then taken from the contour and "
             "the schedule line is kept as the blank it describes.",
    )
    ap.add_argument(
        "--rake",
        action="append",
        default=[],
        metavar="PART=DEG",
        help="Lay a plate on a raked cut rather than square to the member, "
             "e.g. --rake F25=9.46. An end plate seats on the cut it closes, "
             "so its own normal is the cut's normal.",
    )
    ap.add_argument(
        "--member-holes",
        action="append",
        default=[],
        metavar="X0,PITCH,N:UP@DIA",
        help="A run of holes in the member, stated as a grid - e.g. "
             "--member-holes 48,110,6:118@18. UP is measured from the outside "
             "of the bottom flange. Use where the view is shortened and its "
             "hole chain is drawn at a schematic pitch, so the ticks cannot be "
             "measured and only the printed values are true.",
    )
    ap.add_argument(
        "--end-cut",
        action="append",
        default=[],
        metavar="PART=DEG[:END]",
        help="State a non-square end on the member, e.g. --end-cut B10=9.5. "
             "Measured off square, END being START or FINISH (default FINISH). "
             "Use where the end detail is drawn away from the member and the "
             "reader has nothing to derive the rake from.",
    )
    ap.add_argument(
        "--plate-holes",
        action="append",
        default=[],
        metavar="PART=U,V@DIA;...",
        help="Holes the sheet draws inside a plate's own outline, in its local "
             "mm. Use where a plate is detailed only in a view, so its bores "
             "belong to no section and to no member and would otherwise be "
             "found on the sheet and recorded against nothing.",
    )
    ap.add_argument(
        "--on-web-line",
        action="append",
        default=[],
        metavar="PART=STATION:TOP",
        help="Straddle a plate on the web line - a haunch or a web extension, "
             "its thickness centred on the web rather than lying against a face "
             "of it. STATION is its near end and TOP its upper edge from the "
             "outside of the bottom flange, negative below.",
    )
    ap.add_argument(
        "--from-web",
        action="append",
        default=[],
        metavar="PART",
        help="Spring a plate from the web face rather than centring it on the "
             "web, e.g. --from-web F13. A stiffener only as wide as the space "
             "between the web and the flange tip fills one side of the section, "
             "not the middle of it; combine with --mirror for the other side.",
    )
    ap.add_argument(
        "--mirror",
        action="append",
        default=[],
        metavar="PART",
        help="Put a part on the other side of the web. A plate drawn solid is "
             "on the near face and one drawn hidden is on the far face, so a "
             "lap plate and the stiffener behind it sit on opposite sides.",
    )
    ap.add_argument(
        "--stations",
        action="append",
        default=[],
        metavar="PART=A,B,C",
        help="Stations for a part with several instances, e.g. "
             "--stations F7=1330,2330,3330. Each is the centre of that instance "
             "along the member.",
    )
    ap.add_argument(
        "--from-section",
        action="append",
        default=[],
        metavar="PART=SECTION",
        help="Rebuild a plate from the section that cuts it, e.g. "
             "--from-section 'F54=C - C'. The section gives its level, its "
             "thickness and how far it reaches across; the station gives the "
             "rest. Matched to the part by thickness.",
    )
    ap.add_argument(
        "--on-toes",
        action="append",
        default=[],
        metavar="PART",
        help="Bear a plate on the toes of the flanges - its face against the "
             "flange tips, closing the open side of the section - rather than "
             "on the web. Its thickness then runs across the member from the tip.",
    )
    ap.add_argument(
        "--on-web",
        action="append",
        default=[],
        metavar="PART[=MM]",
        help="Lay a plate flat against the web face - its thickness across the "
             "member - e.g. --on-web F16=3383.5, the station being the low edge. "
             "Its other two dimensions then run up the member and across the "
             "depth, and the weld rules treat it as a lapped web plate.",
    )
    ap.add_argument(
        "--flat",
        action="append",
        default=[],
        metavar="PART[=PLANE]",
        help="Lay a plate flat - a horizontal contour plate - rather than "
             "standing it between the flanges as a stiffener. Its station is "
             "then the underside. Its thickness runs along the member, which is "
             "up on a column; on a beam say =DEPTH so it runs across the depth "
             "instead.",
    )
    ap.add_argument(
        "--level",
        action="append",
        default=[],
        metavar="PART=MM",
        help="Height of a plate's underside above the outside of the bottom "
             "flange, e.g. --level F16=158. Use where the plate is welded to the "
             "web at a level rather than bearing on a flange.",
    )
    ap.add_argument(
        "--hole-grid",
        action="append",
        default=[],
        metavar="PART=X0,PITCH,N:Y0,PITCH,N@DIA",
        help="A plate's hole grid as the sheet dimensions it, e.g. "
             "--hole-grid 'F16=3389,50,2:76,-50,2@18'. Stations are along the "
             "member and the across positions are member y; the plate is then "
             "set on them, because the hole centres are the key dimension.",
    )
    ap.add_argument(
        "--section-holes",
        action="append",
        default=[],
        metavar="PART=SECTION",
        help="Read a plate's holes from the section that details it, e.g. "
             "--section-holes 'P16=B - B'. A section down the length is true "
             "scale both ways, so the circles give the positions outright.",
    )
    ap.add_argument(
        "--plate-dim",
        action="append",
        default=[],
        metavar="PART=MM",
        help="The plate's dimension across the member as the view dimensions it, "
             "e.g. --plate-dim P16=130, where that disagrees with the schedule. "
             "The disagreement is recorded as a conflict, never averaged away.",
    )
    ap.add_argument(
        "--flush",
        action="append",
        default=[],
        metavar="PART=FACE",
        help="Level a plate with a face of the section, e.g. --flush "
             "F50=TOP_FLANGE. Faces: TOP_FLANGE, BOTTOM_FLANGE, WEB.",
    )
    ap.add_argument(
        "--behind",
        action="append",
        default=[],
        metavar="PART=HOST",
        help="Which side of the web a section-placed plate sits on, by naming "
             "the plate it tucks in behind, e.g. --behind F50=F49.",
    )
    ap.add_argument(
        "--centre-on",
        action="append",
        default=[],
        metavar="PART=HOST",
        help="Place a plate by centring it along the member on another, e.g. "
             "--centre-on F49=F50, for a fitting the sheet dimensions only by "
             "saying it sits evenly on one already placed.",
    )
    ap.add_argument(
        "--section-station",
        action="append",
        default=[],
        metavar="PART=MM[:DATUM]",
        help="Station of a plate whose position the sheet states only through a "
             "section, e.g. --section-station F16=3470. Measured to the "
             "underside of the plate, as a section dimension is; the plate runs "
             "up the member from there. Recorded as stated by the detailer, not "
             "as something read off the drawing. Append :HOLE_CENTRE where the "
             "dimension goes to the first hole rather than the plate's edge - "
             "a bolted fitting is often positioned by its critical element.",
    )
    ap.add_argument(
        "--nc1-dir", type=Path, default=None, dest="nc1_dir",
        help="Directory of DSTV/NC1 files to audit the reconstruction against.",
    )
    ap.add_argument(
        "--tekla-ifc", type=Path, default=None, dest="tekla_ifc",
        help="Tekla-exported IFC used as a second authoritative source for part "
             "placements and welds.",
    )
    ap.add_argument(
        "--audit-only", action="store_true",
        help="Accepted for compatibility and now the default: reference sources "
             "are only ever compared against, never used to supply geometry.",
    )
    ap.add_argument(
        "--adopt-from-source", action="store_true", dest="adopt_from_source",
        help="Let NC1 / the Tekla export supply geometry instead of only checking "
             "it. Off by default: the output is a reading of the drawing, and a "
             "reference source that patches it hides what the drawing did not give.",
    )
    ap.add_argument(
        "--reviewer", default=None,
        help="Named reviewer. Only parts with zero remaining blockers can be approved.",
    )
    args = ap.parse_args(argv)

    from .model_convert import convert_model, kind_of, print_summary
    if args.pdf.is_file() and args.pdf.suffix.lower() in (".dxf", ".dwg"):
        from .dxf_reader import DxfError, classify, render_pdf
        try:
            if classify(args.pdf) == "DRAWING":
                # A drawing sheet: put on a PDF page, text as text, and read as a drawing.
                sheet = render_pdf(args.pdf, args.out / args.pdf.stem / f"{args.pdf.stem}.pdf")
                print(f"DXF/DWG sheet drawn to {sheet}")
                args.pdf = sheet
        except DxfError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
    if kind_of(args.pdf):
        # NC1 files or an IFC model, not a drawing: same outputs, its own reader.
        result = convert_model(args.pdf, args.out / args.pdf.stem, schema=args.schema,
                               author=args.author, reviewer=args.reviewer)
        print_summary(result)
        _price(args, Path(result["outputs"]["Bill of work"]))
        return 0

    if args.pdf.is_dir():
        return run_batch(args)

    if not args.pdf.is_file():
        print(f"error: not a file or folder: {args.pdf}", file=sys.stderr)
        return 2

    if args.page is None and args.pdf.suffix.lower() == ".pdf":
        from .pdf_pages import page_count, split
        if page_count(args.pdf) > 1:
            sheets = args.out / args.pdf.stem / "_sheets"
            split(args.pdf, sheets)
            print(f"{args.pdf.name}: {page_count(args.pdf)} sheets, each read as its own drawing")
            args.pdf, args.out = sheets, args.out / args.pdf.stem
            return run_batch(args)
    args.page = args.page or 0

    # Keyword arguments throughout: this call had drifted out of step with the
    # signature as options were added, and a float landed where a list belonged.
    result = convert(
        args.pdf, args.out, args.schema, args.page, args.author,
        reviewer=args.reviewer, skip_welds=args.skip_welds,
        notation=args.notation,
        decisions=args.decisions, nc1_dir=args.nc1_dir,
        adopt_from_source=args.adopt_from_source, tekla_ifc=args.tekla_ifc,
        section_stations=args.section_station, centre_on=args.centre_on,
        behind=args.behind, flush=args.flush, plate_dim=args.plate_dim,
        section_holes=args.section_holes, hole_grid=args.hole_grid,
        level=args.level, flat=args.flat, on_web=args.on_web,
        on_toes=args.on_toes, from_section=args.from_section,
        stations=args.stations,
        mirror=args.mirror, from_web=args.from_web,
        contour=args.contour, on_web_line=args.on_web_line,
        plate_holes=args.plate_holes, end_cut=args.end_cut,
        member_holes=args.member_holes, rake=args.rake,
        holes_belong_to=args.holes_belong_to,
        member_is_drilled=args.member_is_drilled)
    project = result["project"]

    print(f"Schema          : {result['ifc_check']['schema']}")
    print(f"Entities        : {result['ifc_check']['total_entities']}")
    print(f"IFC issues      : {len(result['ifc_check']['issues'])}")
    led = result["diag"].get("feature_ledger") or {}
    if led:
        bad = [r for r in led["rows"] if not r["accounted"]]
        summary = ", ".join(
            f"{r['feature']} {r['found_in_file']}/{r['expected_in_file']}"
            for r in led["rows"] if r["expected_in_file"])
        print(f"Feature ledger  : {summary or 'nothing to account for'}"
              + ("" if not bad else "   *** FEATURES LOST IN WRITE ***"))
    sc = result["diag"].get("scale", {})
    if sc.get("pt_per_mm"):
        print(f"Scale           : {sc['pt_per_mm']:.6f} pt/mm "
              f"({'resolved' if sc['resolved'] else 'UNRESOLVED'}, "
              f"kinds={','.join(sc.get('anchor_kinds') or [])})")
    adopt = result["diag"].get("nc1_adoption")
    if adopt:
        n = sum(a["adopted_holes"] for a in adopt["adopted"])
        print(f"NC1 adoption    : {n} holes adopted across {len(adopt['adopted'])} parts")
    tk = result["diag"].get("tekla")
    if tk:
        for mark, entry in tk.items():
            if isinstance(entry, str):
                print(f"Tekla model     : {mark} -> {entry}")
                continue
            print(f"Tekla model     : {mark} -> "
                  f"{len(entry['placements']['adopted'])} parts positioned, "
                  f"{len(entry['placements']['skipped'])} skipped")
    wr = result["diag"].get("weld_rules")
    if wr:
        for mark, r in wr.items():
            if not isinstance(r, dict):
                continue
            by_rule = r.get("by_rule") or {}
            rules = ", ".join(f"{k}:{v}" for k, v in sorted(by_rule.items())) or r.get("source", "")
            leg = r.get("leg_mm")
            leg_str = f" at leg {leg:g}" if isinstance(leg, (int, float)) else ""
            tot_len = float(r.get("total_length_mm") or 0.0)
            print(f"Welds (rules)   : {mark} -> {r.get('welds', 0)} welds, "
                  f"{tot_len:.0f} mm{leg_str} ({rules})")
    audit = result["diag"].get("nc1_audit")
    if audit:
        print(f"NC1 audit       : {audit['summary']['parts_audited']} parts, "
              f"{audit['summary']['field_conflicts']} field conflicts, "
              f"{audit['summary']['parts_without_nc1']} without NC1")
    print(f"Blockers        : {len(project.blockers)}")
    print(f"Conflicts       : {len(project.conflicts)}")
    print("")
    for asm, part in project.all_parts():
        print(f"  {asm.assembly_mark}/{part.part_mark:<6} "
              f"{part.geometry_status.value:<28} {part.release_state.value}")
    print("")
    for name, path in result["outputs"].items():
        print(f"  {name:<22} {path}")
    _price(args, Path(result["outputs"]["Bill of work"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
