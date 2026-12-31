"""End-to-end orchestration of stages 0-10."""

from __future__ import annotations

import re
from pathlib import Path

from .conflict_engine import (
    check_material_note_vs_schedule,
    check_mass,
    parse_scoped_note_grades,
    reconcile_assembly_length,
)
from .dimension_graph import build_dimensions, explicit_values, schedule_dimension
from .fabrication_schema import (
    Cope,
    Assembly,
    CornerCut,
    Hole,
    Notch,
    Contour,
    EndCut,
    DrawingSheet,
    FabricationProject,
    GeometryStatus,
    ManufacturingFeatures,
    Part,
    ReleaseState,
    SourceEvidence,
)
from .geometry_reconstruct import (
    assign_chain_x,
    build_plate_contour,
    chain_rows,
    find_end_copes,
    stations_from_chain,
    calibrate_scales,
    check_member_holes,
    extract_member_holes,
    extract_plate_holes,
    locate_member_elevation,
    assign_ordinate_x,
    classify_end_plate,
    member_elevation_diagnosis,
    member_datum_from_elevation,
    find_rectangles,
    find_centre_marks,
    rectangles_by_view,
    locate_member_section,
    plate_offset_from_member,
    snap_to_explicit_dimensions,
)
from .intake import intake
from .notation import (detect as detect_notation, extend as extend_notation,
                       questions_from as notation_questions_from,
                       use as use_notation)
from .nc_release import grade_project, is_placeholder
from .validation import reconcile_drawn_holes
from .pdf_layout import TB_KEYS, build_layout
from .ordinate_placement import (
    end_cut_from_drawing,
    find_ordinate_chains,
    place_inclined_plates,
    apply_flange_faces,
    flange_stations_from_elevation,
    member_band,
    place_plates,
)
from .pdf_vector import extract
from .profile_normalise import Catalogues, parse_hole_notation, repair_glyphs, to_float
from .dstv_faces import face_for_view, faces_of
from .printed_features import (adopt_printed_stations, holes_from_printed,
                               printed_chains)
from .view_breaks import find_breaks
from .section_views import end_plates_by_section
from .weld_rules import fits_section_extremity
from .schedule_extract import extract_schedule

_WELD_NOTE_RE = re.compile(r"\b(?:a\s*=\s*\d+(?:[.,]\d+)?|lassen|weld)\b", re.IGNORECASE)


def _tb(kv: dict[str, str], field: str) -> str | None:
    want = TB_KEYS.get(field, ())
    for key, value in kv.items():
        k = key.strip().lower()
        if k in want:
            return value.strip() if value else ""
    for key, value in kv.items():
        k = key.strip().lower()
        if any(k.startswith(w) for w in want):
            return value.strip() if value else ""
    return None


def _tb_ids(layout, field: str) -> list[str]:
    want = TB_KEYS.get(field, ())
    for key, ids in layout.key_value_evidence.items():
        if key.strip().lower() in want:
            return ids
    return []


def classify_end_plates(project) -> None:
    """Record how each end plate sits against the member section.

    A fitted end plate is made shorter than the section on purpose so a weld land
    is left at each flange tip, so the set-down is recorded as the intended detail
    rather than being read later as missing coverage. Must run *after* placements
    are final: which plate is an end plate is only known once positions are.
    """
    for sheet in project.sheets:
        for asm in sheet.assemblies:
            main = asm.main_part
            if not main or not main.profile or not main.profile.depth_mm:
                continue
            length = main.manufacturing_length_mm
            for part in asm.parts:
                if part.part_type != "PLATE" or not part.thickness_mm:
                    continue
                t = float(part.thickness_mm)
                at_end = any(
                    abs(loc[0] + t) < 1.0 or (length is not None and abs(loc[0] - length) < 1.0)
                    for loc in (part.instance_placements or [])
                )
                if not at_end:
                    part.end_plate_class = None
                    part.weld_land_top_mm = None
                    part.weld_land_bottom_mm = None
                    # A plate that fits the extremity of the cross section is a
                    # cap, end or base plate, and the fabricator's rule is that
                    # those are always on the end of the member. Away from an
                    # end it is the placement that is wrong, not the plate, so
                    # say so rather than quietly treating it as something else.
                    if fits_section_extremity(part, main):
                        placed = [loc for loc in (part.instance_placements or [])
                                  if any(abs(float(v)) > 1e-9 for v in loc[:3])]
                        msg = ("END_PLATE_RULE: fits the section extremity "
                               f"({part.width_mm:g} x {part.manufacturing_length_mm:g} "
                               f"against {main.profile.width_mm:g} x "
                               f"{main.profile.depth_mm:g}), so it is a cap, end or "
                               "base plate and belongs at an end of the member - "
                               + ("but it is placed away from both ends"
                                  if placed else
                                  "and its position along the member is unsolved"))
                        if msg not in part.validation_messages:
                            part.validation_messages.append(msg)
                        if "PART_PLACEMENT_FITS_EXTREMITY_BUT_NOT_AT_AN_END" not in (
                                part.nc_block_reasons or []):
                            part.nc_block_reasons = list(part.nc_block_reasons or []) + [
                                "PART_PLACEMENT_FITS_EXTREMITY_BUT_NOT_AT_AN_END"]
                    continue
                dz = (part.placement_xyz or (0.0, 0.0, 0.0))[2]
                fit = classify_end_plate(part.manufacturing_length_mm, dz,
                                         main.profile.depth_mm)
                part.end_plate_class = fit["class"]
                part.weld_land_top_mm = fit["top_mm"]
                part.weld_land_bottom_mm = fit["bottom_mm"]
                msg = f"END_PLATE_FIT: {fit['note']}"
                if fit["note"] and msg not in part.validation_messages:
                    part.validation_messages.append(msg)


def _default_hole_diameter(idx) -> float | None:
    """The sheet's prevailing hole diameter, from its callouts.

    A centre mark states position and nothing else, so the size has to come from
    somewhere: the most frequent diameter called out on the sheet, which is what
    an "unless noted otherwise" note formalises. Reported, never silently
    stamped on a hole that had its own callout.
    """
    from collections import Counter
    seen = Counter()
    for t in idx.texts:
        for _count, dia in parse_hole_notation(t.text):
            if dia and dia > 0:
                seen[round(float(dia), 2)] += 1
    return seen.most_common(1)[0][0] if seen else None


def _view_by_kind(layout, *kinds):
    """First view of any of these kinds, in the order asked for."""
    for kind in kinds:
        for view in layout.views:
            if view.kind == kind:
                return view
    return None


def _views_by_face(main) -> list[tuple[tuple[str, ...], str]]:
    """Which view kinds show which face, for this section.

    Driven by the profile code rather than assumed. "A top view is the top
    flange" is true of an I, a U and a hollow section and false of everything
    else - an angle has two legs and no flange, so AN1's views were mapping onto
    a face its section does not have and its four holes went nowhere.
    """
    code = getattr(main.profile, "dstv_code", None) if main.profile else None
    out: list[tuple[tuple[str, ...], str]] = []
    seen: set[str] = set()
    for kinds in (("TOP", "PLAN"), ("BOTTOM",)):
        face = face_for_view(code, kinds[0])
        if face and face in faces_of(code) and face not in seen:
            seen.add(face)
            out.append((kinds, face))
    return out


def _flange_holes_from_plan(main, idx, layout, scale, chain, centre_marks,
                            uno_diameter, start_index, kinds=("TOP", "PLAN"),
                            face="u") -> list:
    """Holes through a flange, read off a face-on view of it.

    Along the member X comes from the ordinate chain as everywhere else; across
    the width it is measured from the member's own outline, which is drawn at
    true scale in that direction.

    Both the plan and the underneath view are read, because a detailer draws each
    hole in the view that shows it face-on and only there. C11 states eight of
    its holes solely in the Onderaanzicht, and reading the plan alone lost every
    one of them. Which flange a hole goes through is still not decidable from one
    face-on view - top and bottom project identically - so the face is recorded
    as a candidate and flagged rather than asserted.
    """
    prof = main.profile
    plan = _view_by_kind(layout, *kinds)
    if plan is None or not prof or not prof.width_mm:
        return []
    ys = member_band(idx.lines, scale, float(prof.width_mm), plan.bbox)
    if not ys:
        return []
    # A flange hole is face-on in plan, so it may be drawn either way: an arc
    # where the flange is visible, a bare centre mark where it is hidden behind
    # the one above. C1 draws circles and B22 draws marks, and reading only one
    # of the two loses every hole on the other sheet.
    found = [(c.cx, c.cy, round(2.0 * c.r / scale, 3), f"plan circle r={c.r:.2f}pt")
             for c in idx.circles]
    for mx, my, arm in centre_marks:
        if any(abs(mx - fx) <= 1.0 and abs(my - fy) <= 1.0 for fx, fy, *_ in found):
            continue
        found.append((mx, my, uno_diameter,
                      f"plan centre mark, arm {arm / scale:.1f}mm"))

    out = []
    n = start_index
    for mx, my, dia, raw in found:
        if not (plan.bbox[0] - 5 <= mx <= plan.bbox[2] + 5
                and ys[0] - 1.0 <= my <= ys[1] + 1.0):
            continue
        x_mm, basis = chain.to_mm(mx)
        if x_mm is None:
            continue
        n += 1
        out.append(Hole(
            feature_id=f"{main.part_mark}-F{n:03d}",
            kind="ROUND",
            diameter_mm=dia,
            x_mm=round(x_mm, 3),
            y_mm=round((my - ys[0]) / scale, 3),
            face=face,
            datum="MEMBER_LOCAL_X_FROM_END1_Y_ACROSS_FLANGE_WIDTH",
            coordinate_status="CENTRE_MARK_DERIVED",
            block_reason="HOLE_FACE_TOP_OR_BOTTOM_FLANGE_NOT_DISTINGUISHABLE_IN_PLAN",
            evidence_cx=mx,
            evidence=SourceEvidence(
                extraction_method="NATIVE_VECTOR",
                raw_value=raw,
                note=f"x basis {basis}; diameter from the sheet callouts",
            ),
        ))
    return out


def _drop_repeats(holes, tol_mm: float = 2.0) -> list:
    """One hole per hole, however many views draw it.

    A hole face-on in the plan is face-on in the view from underneath as well, so
    sweeping every view counts it twice. Two readings at the same station, across
    the same position, of the same size, are one hole - and the pair agreeing is
    worth more than either alone, so the survivor keeps the firmer basis.
    """
    def drawn_solid(hole) -> bool:
        return "circle" in ((hole.evidence.raw_value if hole.evidence else "") or "")

    kept: list = []
    for h in holes:
        twin = None
        for k in kept:
            if h.x_mm is None or k.x_mm is None:
                continue
            if (abs(float(h.x_mm) - float(k.x_mm)) <= tol_mm
                    and abs(float(h.y_mm or 0.0) - float(k.y_mm or 0.0)) <= tol_mm
                    and abs(float(h.diameter_mm or 0.0)
                            - float(k.diameter_mm or 0.0)) <= 0.6):
                twin = k
                break
        if twin is None:
            kept.append(h)
            continue
        # Which face the hole goes through is decided here, and the drawing says
        # it plainly: a hole is drawn as an arc in the view that sees it and as a
        # bare centre mark where the near flange hides it. So the reading taken
        # from a real circle wins, and with it that view's face. C11 draws eight
        # holes as circles underneath and as marks in the plan; keeping whichever
        # came first put all eight through the wrong flange.
        if drawn_solid(h) and not drawn_solid(twin):
            twin.face = h.face
            twin.y_mm = h.y_mm
            twin.diameter_mm = h.diameter_mm
            twin.block_reason = None
            if twin.evidence:
                twin.evidence.raw_value = (h.evidence.raw_value if h.evidence
                                           else twin.evidence.raw_value)
                twin.evidence.note = (
                    f"{twin.evidence.note or ''}; face from the view that draws it "
                    "as an arc, the other showing only a centre mark").strip("; ")
        elif twin.evidence:
            twin.evidence.note = (
                f"{twin.evidence.note or ''}; confirmed by a second view").strip("; ")
    return kept


def _member_holes_from_chain(main, idx, layout, view_scales, sheet_scale, dims,
                             centre_marks=(), uno_diameter=None) -> dict | None:
    """Web holes off a shortened elevation, positioned by the ordinate chain.

    The band is found from the section depth alone - no length expectation, which
    is the test a broken view cannot pass - and X for each circle comes from the
    printed chain rather than from a page measurement.
    """
    prof = main.profile
    if not (prof and prof.resolved and prof.depth_mm and main.manufacturing_length_mm):
        return None
    elevation = _view_by_kind(layout, "FRONT", "ELEVATION")
    if elevation is None:
        return None
    sol = view_scales.get(elevation.view_id)
    scale = (sol.pt_per_mm if sol and sol.resolved and sol.pt_per_mm
             else (sheet_scale.pt_per_mm if sheet_scale.resolved else None))
    if not scale:
        return None
    chains = find_ordinate_chains(idx.lines, idx.texts, scale,
                                  main.manufacturing_length_mm)
    if not chains:
        return None
    ys = member_band(idx.lines, scale, float(prof.depth_mm), elevation.bbox)
    if not ys:
        return None
    band = (elevation.bbox[0], ys[0], elevation.bbox[2], ys[1])
    holes = extract_member_holes(band, idx.circles, scale, prof, main.part_mark,
                                 None, chain=chains[0],
                                 centre_marks=centre_marks, uno_diameter=uno_diameter)
    # Flange holes are invisible in the elevation - the flange is edge-on there,
    # so a hole through it shows only as two short edge lines. In plan it is
    # face-on and carries a centre mark, which is what states its position across
    # the width. Without this B22 loses four of its twelve holes.
    # Every view that shows a flange face-on, not just the plan. Worked through
    # in a fixed order - member, then cuts, then every hole, then the fittings -
    # so a hole stated in one view only cannot fall between two passes.
    for kinds, face in _views_by_face(main):
        holes += _flange_holes_from_plan(main, idx, layout, scale, chains[0],
                                         centre_marks, uno_diameter, len(holes),
                                         kinds=kinds, face=face)
    holes = _drop_repeats(holes)
    # The plan cannot tell the top flange from the bottom - it sees both square
    # on - so those holes arrive as candidates. The elevation can: the flange is
    # edge-on there and a bore through it is two short lines spanning that
    # flange's thickness. B22 has no view from underneath, so without this all
    # four of its flange holes stay on the wrong face.
    faced = apply_flange_faces(
        holes,
        flange_stations_from_elevation(
            idx.lines, band, scale, float(prof.flange_thickness_mm or 0.0), chains[0]
        ),
    )
    if not holes:
        return None
    main.features.holes = holes
    main.local_datum_convention = "MEMBER_LOCAL_END1_ORIGIN_X_ALONG_AXIS"
    check = check_member_holes(holes, band, scale, prof, explicit_values(dims))
    fully = bool(holes) and check["checked"] > 0 and check["corroborated"] == check["checked"]
    for h in holes:
        h.validation_status = (ReleaseState.VALIDATED if fully
                               else ReleaseState.REVIEW_REQUIRED)
        if not fully and not h.block_reason:
            h.block_reason = "WEB_HOLE_POSITION_NOT_FULLY_CORROBORATED"
    return {
        "part": main.part_mark,
        "source": "ORDINATE_CHAIN_ON_SHORTENED_ELEVATION",
        "flange_faces_from_elevation": faced,
        "scale_pt_per_mm": round(scale, 6),
        "band_pt": [round(v, 2) for v in band],
        "chain_ticks_mm": [v for v, _ in chains[0].ticks],
        "holes": len(holes),
        "diameters_mm": sorted({h.diameter_mm for h in holes if h.diameter_mm}),
        "x_positions_mm": sorted({h.x_mm for h in holes if h.x_mm is not None}),
        "row_heights_from_bottom_flange_mm": sorted(
            {h.y_mm for h in holes if h.y_mm is not None}
        ),
        "check": check,
    }


def _place_from_ordinates(assembly, idx, layout, sheet_scale, diag, all_rects,
                          paths=()) -> dict:
    """Place the plates the length chain could not, from the ordinate chain.

    Reported rather than silently applied: the chain that was used, whether each
    of its segments is at true scale or spans a break, and how many instances
    each part resolved to against its scheduled quantity. A part whose outline is
    not drawn in both views is left unresolved rather than guessed at.
    """
    main = assembly.main_part
    out = {"chains": [], "parts": {}, "status": "NOT_ATTEMPTED"}
    if not (main and main.profile and sheet_scale.resolved and sheet_scale.pt_per_mm):
        return out
    length = main.manufacturing_length_mm
    depth = main.profile.depth_mm
    width = main.profile.width_mm
    if not (length and depth and width):
        return out

    scale = sheet_scale.pt_per_mm
    chains = find_ordinate_chains(idx.lines, idx.texts, scale, length)
    out["chains"] = [
        {
            "row_y": round(c.row_y, 1),
            "label_offset_pt": c.label_offset_pt,
            "ticks_mm": [v for v, _ in c.ticks],
            "segments": [c.segment_kind(i) for i in range(len(c.ticks) - 1)],
        }
        for c in chains
    ]
    if not chains:
        out["status"] = "NO_ORDINATE_CHAIN"
        return out

    elevation = _view_by_kind(layout, "FRONT", "ELEVATION")
    plan = _view_by_kind(layout, "TOP", "PLAN")

    # A raked or mitred end, read off the sheet's own statements of it and
    # corroborated against the drawn end before it is believed.
    cut = end_cut_from_drawing(
        idx.texts, length, depth, lines=idx.lines, scale=scale,
        elevation_bbox=elevation.bbox if elevation else None,
    )
    out["end_cut"] = cut
    if cut:
        main.features.end_cuts = [EndCut(
            end=cut["end"], normal=cut["normal"], x_at_centre=cut["x_at_centre"],
            angle_deg=cut["angle_deg"], source="DRAWING",
            evidence=SourceEvidence(
                extraction_method="DERIVED", raw_value=cut["evidence"],
                note=(f"two independent readings agree to "
                      f"{cut['agreement_deg']:.3f} deg"
                      if cut.get("agreement_deg") is not None
                      else "single reading; no corroborating statement on the sheet"),
            ),
        )]

    # A sheet draws a fitting in the view that faces the face it is fixed to,
    # and these column sheets have three such views, not two: five of the six
    # in the corpus carry an "Onderaanzicht" under the elevation, and every
    # cleat on the underside of the column is drawn there and nowhere else.
    # Reading two of the three left K352 with twelve of its thirty P1468.
    others = [(v.kind, v.bbox) for v in layout.views
              if v.kind in ("BOTTOM", "REAR") and v.bbox]
    out["long_views"] = ([v.kind for v in (elevation, plan) if v]
                         + [k for k, _b in others])
    # One long view is enough to place from. Demanding both of the named two
    # refused sheets that draw everything in a single view, and now that each
    # view carries its own member band and its own reading of which offset it
    # supplies, there is nothing the pair gives that one does not.
    if not (elevation or plan or others):
        out["status"] = "NEED_A_LONG_VIEW"
        return out

    # A cap on a raked cut goes first. It has no axis-aligned outline to
    # match, only its two drawn faces, and those fix the rake as well as the
    # position. A rectangle search will still find *something* for it - a
    # raked 20 mm plate projects as an 11.1 mm strip in the view it leans
    # away from - and that strip put C11's F23 20 mm past the end of the
    # member, squared off, in place of a reading good to four decimals. Two
    # drawn faces outrank one projected width, so they are read first and
    # the pass below leaves a station it finds alone.
    # A fitting welded to the top or bottom of the member is drawn with three
    # sides, the member's own face closing the fourth - and that face is a line
    # running the whole length of the sheet, not an edge of the plate. A
    # rectangle finder looking for four edges of one extent cannot see it, so
    # those outlines are added here before anything is matched. K323 draws
    # P1308 in full at the column base, 200 x 205 mm, and read it as nothing.
    from .ordinate_placement import plates_on_the_member_face
    face_rects = []
    for view, across in ((elevation, depth), (plan, width),
                         *[(v, width) for v in layout.views
                           if v.kind in ("BOTTOM", "REAR") and v.bbox]):
        if view is None or not view.bbox or not across:
            continue
        band = member_band(idx.lines, scale, across, view.bbox,
                           avoid_y=[c.row_y for c in chains])
        if band:
            face_rects.extend(
                plates_on_the_member_face(idx.lines, band, view.bbox))
    # Most of what the face closes is already closed: a plate drawn with all
    # four of its own edges is found twice, and two rectangles for one piece
    # count it twice, which runs it straight into the quantity cap. K323 has
    # 29 P1496 cleats and declined every one of them that way.
    def _already(r) -> bool:
        return any(abs(r.x0 - q.x0) <= 1.0 and abs(r.x1 - q.x1) <= 1.0
                   and abs(r.y0 - q.y0) <= 1.0 and abs(r.y1 - q.y1) <= 1.0
                   for q in all_rects)

    face_rects = [r for r in face_rects if not _already(r)]
    out["outlines_closed_by_the_member_face"] = len(face_rects)
    all_rects = list(all_rects) + face_rects

    # And a part on the far face is drawn dashed. Its hidden outline is the
    # complete one - where the part passes behind something the solid copy
    # stops and the dashed copy carries on - but nothing here walked the
    # hidden strokes at all, so such a part was not read as misplaced, it was
    # not read. K323 packs a 185 x 219 plate under each of three UNP240
    # brackets, one on the upper face and one on the lower, and draws all six
    # of them that way.
    # One outline at a time, and checked against what is already held: the
    # view boxes overlap - K352's Onderaanzicht reaches 200 pt up into the
    # Vooraanzicht - so a loop drawn once is offered by two views, and two
    # outlines for one piece count it twice. Which view it belongs to is
    # settled later, by the centreline it is nearest; what matters here is
    # that it is held once.
    # And a part that passes behind other steel part of the way is drawn in
    # both inks at once, the line changing exactly where it goes behind.
    # K323's three stub plates are drawn solid-dashed-solid on all four edges
    # and neither pool closes them alone.
    # And a section mark's box can be laid out large enough to swallow a long
    # view's own geometry, taking the lines with it: three sides of K352's
    # P1318 went to B - B and the fourth to D - D, so the outline closed in
    # neither. Looking over the area a view covers finds it; which view it
    # belongs to is settled afterwards, by the centreline it is nearest.
    # And where a part crosses in front of an edge the exporter does not draw
    # that edge dashed - it stops drawing it. The edge arrives as two stubs
    # either side of the thing in front and nothing in between, so three
    # sides and two stubs close nothing. K345 draws a pair of UNP220 brackets
    # at each of three stations and a stiffener stands across the inner edge
    # of every one of them; the elevation draws the pair on top of one
    # another, so six brackets read as three. That one runs last, because
    # what closes the gap is the covering part's own outline and the pass
    # above is where the hidden ones are found.
    from .ordinate_placement import (plates_behind_a_nearer_part,
                                     plates_drawn_across_an_ink_change,
                                     plates_drawn_hidden,
                                     plates_the_view_covers)

    def _covered(_paths, bbox):
        return plates_the_view_covers(idx.lines, bbox)

    long_boxes = [v for v in (elevation, plan,
                              *[w for w in layout.views
                                if w.kind in ("BOTTOM", "REAR")])
                  if v is not None and v.bbox]
    hidden_rects = []
    counted = {}

    def _held(r) -> bool:
        return _already(r) or any(
            abs(r.x0 - q.x0) <= 1.0 and abs(r.x1 - q.x1) <= 1.0
            and abs(r.y0 - q.y0) <= 1.0 and abs(r.y1 - q.y1) <= 1.0
            for q in hidden_rects)

    for name, finder in (("outlines_drawn_hidden", plates_drawn_hidden),
                         ("outlines_across_an_ink_change",
                          plates_drawn_across_an_ink_change),
                         ("outlines_a_section_box_had_taken", _covered)):
        counted[name] = 0
        for view in long_boxes:
            for r in finder(paths, view.bbox):
                if not _held(r):
                    hidden_rects.append(r)
                    counted[name] += 1

    counted["outlines_a_nearer_part_interrupts"] = 0
    for view in long_boxes:
        x0, y0, x1, y1 = view.bbox
        covers = [(q.x0, q.y0, q.x1, q.y1)
                  for q in list(all_rects) + hidden_rects
                  if x0 <= q.x0 and q.x1 <= x1 and y0 <= q.y0 and q.y1 <= y1]
        if not covers:
            continue
        for r in plates_behind_a_nearer_part(paths, view.bbox, covers):
            if not _held(r):
                hidden_rects.append(r)
                counted["outlines_a_nearer_part_interrupts"] += 1

    out.update(counted)
    all_rects = list(all_rects) + hidden_rects

    out["parts"] = {}
    if elevation is not None:
        out["parts"].update(place_inclined_plates(
            assembly, chains[0], scale, elevation.bbox, depth, idx.lines,
            end_cut=cut,
        ))
    out["parts"].update(place_plates(
        assembly, all_rects, chains[0], scale,
        elevation.bbox if elevation else None,
        plan.bbox if plan else None,
        depth, width, idx.lines, idx.texts, extra_views=others,
        chain_rows=[c.row_y for c in chains], chains=chains,
    ))
    # A plate the two views could not match may still be placed, because it is
    # drawn somewhere else: in a section of its own. See below.
    out["from_sections"] = _place_from_sections(
        assembly, idx, layout, chains[0], elevation, depth, scale,
        chains=chains)
    # Last, and only for what is still loose: the mark that names the part.
    # A box with a leader states which piece and where, and on a column sheet
    # it is the only route to the second - the fittings are drawn edge-on and
    # a 10 mm plate is 1.6 pt wide in plan, a line with no outline to match.
    # It runs after the others because an outline drawn in two views is a
    # stronger statement than a leader, and must not be overruled by one.
    out["from_balloons"] = _place_from_balloons(
        assembly, idx, layout, chains[0])
    out["status"] = ("APPLIED"
                     if (out["parts"] or out["from_sections"]
                         or out["from_balloons"])
                     else "NO_PART_OUTLINES_MATCHED")
    return out


def _pad_to_schedule(assembly) -> dict:
    """Give every part as many instances as the schedule counts.

    Never fewer, never more, and never a position: a padded instance sits at
    the datum with a note saying the reader could not place it. Dropping one
    instead would shrink the assembly quietly, and a part that is three
    pieces short is harder to notice than a part sitting at nought.

    Returns what it padded, per mark, so a reviewer sees it as a list rather
    than having to count instances back out of the model.
    """
    main = assembly.main_part
    report: dict[str, dict] = {}
    for part in assembly.parts:
        if part is main:
            continue
        qty = part.quantity_per_assembly or 0
        locs = list(part.instance_placements or [])
        if not qty or len(locs) >= qty:
            continue
        had = len(locs)
        dy, dz = (part.placement_xyz or (0.0, 0.0, 0.0))[1:]
        frame = (part.instance_axes
                 or [((1.0, 0.0, 0.0), (0.0, 1.0, 0.0))])[0]
        labels = list(part.instance_labels or [])
        notes = list(part.instance_notes or [])
        axes = list(part.instance_axes or [])
        while len(locs) < qty:
            locs.append((0.0, float(dy), float(dz)))
            labels.append(f"{part.part_mark}-{len(locs):02d}")
            notes.append("along-member position UNRESOLVED: the schedule "
                         "counts this piece and no view places it")
            axes.append(frame)
        part.instance_placements = locs
        part.instance_labels = labels
        part.instance_notes = notes
        part.instance_axes = axes
        if had == 0 and not (part.placement_status or "").startswith(
                ("CENTRED", "COUNTED", "STANDALONE", "LAID_OUT")):
            part.placement_status = "UNRESOLVED_ALONG_MEMBER"
        report[part.part_mark] = {"had": had, "scheduled": qty}
    return report


def _place_from_balloons(assembly, idx, layout, chain) -> dict:
    """Station every still-unplaced part its own mark points at.

    Reports per mark rather than silently placing: a reviewer needs to see
    how many balloons were found against how many the schedule counts, and
    which readings the chain refused.
    """
    from .balloon_placement import (balloons_for, leader_ink,
                                    stations_by_mark)

    main = assembly.main_part
    if main is None or chain is None:
        return {}
    length = float(main.manufacturing_length_mm or 0.0)
    if length <= 0:
        return {}

    waiting = [p for p in assembly.parts
               if p is not main
               and not (p.placement_status or "").startswith(
                   ("VALIDATED", "PLACED", "PARTIAL", "STANDALONE",
                    "LAID_OUT"))]
    if not waiting:
        return {}

    ink = leader_ink(idx.lines)
    found = stations_by_mark(
        balloons_for([p.part_mark for p in waiting], idx.texts, ink,
                     layout.views),
        chain, length)

    report: dict[str, dict] = {}
    for part in waiting:
        recs = found.get(part.part_mark) or []
        good = sorted((r for r in recs if "refused" not in r),
                      key=lambda r: r["station_mm"])
        refused = [r for r in recs if "refused" in r]
        if not good:
            if refused:
                report[part.part_mark] = {
                    "status": "NOT_PLACED",
                    "balloons": len(recs),
                    "why": sorted({r["refused"] for r in refused})[0],
                }
            continue
        qty = part.quantity_per_assembly
        if qty and len(good) > qty:
            # More marks than the schedule counts is a misread of the ink,
            # not a part that exists more often than its own quantity.
            report[part.part_mark] = {
                "status": "NOT_PLACED",
                "balloons": len(good),
                "why": (f"{len(good)} marks found for a part the schedule "
                        f"counts {qty} of"),
            }
            continue

        # The marks COUNT the pieces. They do not station them.
        #
        # Stationing a part at its leader's foot was tried and measured
        # against the detailer's own model on all five columns: it put 133
        # pieces somewhere other than where they are, against 2 before. The
        # foot is not a datum - it is wherever the arrow was drawn, so the
        # error scales with the part's own size. K323's P1330 landed 911 mm
        # from its plate, and P1324's six marks scattered 114 to 786 mm
        # around three modelled positions, with no offset to solve for.
        #
        # A part at the origin is the reader declining to say. A part 911 mm
        # from where it goes is the reader saying something false, and on a
        # fabrication model that is the worse of the two by far.
        #
        # So what is taken is the count, which the sheet states plainly: one
        # mark drawn per piece, and three Pr1909 marks for a schedule that
        # says three. That is corroboration of the quantity from the drawing
        # rather than from the schedule alone.
        dy, dz = 0.0, 0.0
        prior = list(part.instance_placements or [])
        if prior:
            dy, dz = float(prior[0][1]), float(prior[0][2])
        frame = (part.instance_axes or [((1.0, 0.0, 0.0), (0.0, 1.0, 0.0))])[0]
        n = len(good) if qty is None else min(len(good), qty)
        if n <= len(prior):
            # Something already knows at least as much about this part.
            report[part.part_mark] = {
                "status": "COUNT_ALREADY_KNOWN", "balloons": len(good),
                "expected_qty": qty,
            }
            continue
        locs, labels, notes, axes = [], [], [], []
        for i in range(n):
            locs.append(prior[i] if i < len(prior) else (0.0, dy, dz))
            labels.append(f"{part.part_mark}-{i + 1:02d}")
            axes.append(frame)
            notes.append("along-member position UNRESOLVED; this piece is "
                         "counted from its own part mark on the drawing")
        part.instance_placements = locs
        part.instance_labels = labels
        part.instance_notes = notes
        part.instance_axes = axes
        part.placement_status = "COUNTED_FROM_PART_MARKS"
        report[part.part_mark] = {
            "status": "COUNTED",
            "balloons": len(good),
            "expected_qty": qty,
            "agrees_with_the_schedule": qty is not None and len(good) == qty,
            "views": sorted({r["view"] for r in good}),
            "note": ("the marks say how many pieces there are; where each one "
                     "goes is not read from them"),
        }
    return report


#: A part may be labelled on several views - the elevation calls it out and the
#: section details it. Only a part named in exactly ONE section is placed from
#: sections, because two sections naming one mark cannot say which of them it
#: sits at, and a plate welded at the wrong floor is worse than one left loose.
def _place_from_sections(assembly, idx, layout, chain, elevation,
                         depth_mm, scale, chains=()) -> dict:
    """Place what the elevation and plan could not, from the sections.

    ``place_plates`` wants a plate's outline drawn as a rectangle in *both*
    the elevation and the plan, which is how a stiffener on a beam appears.
    A fitting on a column is not drawn that way: seen from the front it is a
    line on edge, and its real shape is given in a section cut through it.
    That section is already dimensioned - the detailer had to say where to
    cut - so the station is printed on the sheet and does not need measuring.

    So the evidence is read the way the sheet offers it: the cutting mark
    fixes the station, the part labelled inside the section view says what
    sits there, and nothing is measured off a view that may be shortened.
    """
    from .balloon_placement import enclosing_box, leader_foot, leader_ink
    from .section_views import (find_section_marks, hatched_at,
                                is_section_label, parts_detailed_in,
                                place_at_station)
    from .section_views import member_band as section_band

    report: dict[str, dict] = {}
    main = assembly.main_part
    if main is None or chain is None or elevation is None or not depth_mm:
        return report
    ink = leader_ink(idx.lines)
    band = section_band(idx.lines, elevation.bbox, scale, depth_mm)
    if not band:
        return report

    printed = []
    for t in idx.texts:
        raw = (getattr(t, "text", "") or "").strip().replace(",", ".")
        try:
            printed.append((t.cx, float(raw)))
        except ValueError:
            continue
    marks = {m.label: m for m in
             find_section_marks(idx, elevation.bbox, band, chain, printed,
                                chains=chains)}
    if not marks:
        return report

    # Which sections name which part. A mark is only usable if exactly one
    # section claims it and that section's own station is known.
    #
    # A label drawn *inside the elevation* is the elevation calling the part
    # out, whatever view segmentation assigned it to. Views on a column sheet
    # overlap heavily and the seed rule gives a text to whichever label sits
    # nearest below it, so a callout in the middle of the elevation can end up
    # owned by a section two metres away. On K323 that put P1328 at D-D's
    # 9170 when the plate is at 3120 - six metres wrong, welded at the wrong
    # floor. A section is drawn clear of the elevation, so its own labels are
    # outside it, and that is the test.
    from .section_views import label_owner
    by_text = {t.id: t for t in idx.texts}
    ex0, ey0, ex1, ey1 = elevation.bbox

    def drawn_in_the_elevation(t) -> bool:
        return ex0 <= t.cx <= ex1 and ey0 <= t.cy <= ey1

    claims: dict[str, list] = {}
    feet: dict[str, list] = {}
    for view in layout.views:
        if view.kind != "SECTION" or not is_section_label(view.label):
            continue
        mark = marks.get(view.label.strip())
        named = set()
        for tid in view.text_ids:
            t = by_text.get(tid)
            if t is None or drawn_in_the_elevation(t):
                continue
            part_mark = label_owner(t.text)
            if part_mark:
                named.add(part_mark)
                feet.setdefault(part_mark, []).append(t)
        for part_mark in sorted(named):
            claims.setdefault(part_mark, []).append((view.label, mark))

    by_mark = {p.part_mark: p for p in assembly.parts}
    for part_mark, seen in sorted(claims.items()):
        part = by_mark.get(part_mark)
        if part is None or part is main or part.part_type != "PLATE":
            continue
        if part.placement_status.startswith(("VALIDATED", "PLACED_")):
            continue
        # More than one instance and a single station cannot be reconciled:
        # the station says where one of them is, and placing them all there
        # would stack six cleats inside each other.
        if len(part.instance_placements or []) > 1:
            report[part_mark] = {
                "status": "NOT_PLACED",
                "why": (f"{len(part.instance_placements)} instances against one "
                        f"section station"),
                "sections": [lbl for lbl, _ in seen],
            }
            continue
        if len(seen) > 1:
            report[part_mark] = {
                "status": "NOT_PLACED",
                "why": "named in more than one section, so which is not said",
                "sections": [lbl for lbl, _ in seen],
            }
            continue
        label, mark = seen[0]
        # A section's station is where the *cut* is, not where every part it
        # shows sits. The sheet says which of those two a part is: material the
        # plane passes through is hatched, material merely visible beyond it is
        # drawn as a bare outline. C11 hatches F50 in D - D, so the plane goes
        # through that plate and the cut's station is the plate's station.
        # K352 draws P1321 in B - B as a plain outline with its holes, so B - B
        # says only which region - taking its station puts the plate 330 mm
        # wrong.
        #
        # This is read before the extremity test below, because it is the
        # drawing's own statement where that test is an inference from size.
        # C11's P16 is 216 x 206 on a 240 x 230 section, so it measures like a
        # cap and the inference sends it to an end of the member - but B - B
        # cuts it at 3439, out in the member, where the hatching says it is.
        cut_here = False
        if mark is not None and mark.station_mm is not None:
            for t in feet.get(part_mark, ()):
                box = enclosing_box(t, ink)
                foot = leader_foot(box, ink) if box else None
                if foot is not None and hatched_at(idx.lines, foot):
                    cut_here = True
                    break
        if cut_here:
            station = float(mark.station_mm)
            placed = place_at_station(part, station, member=main,
                                      basis="SECTION_STATION_HATCHED")
            report[part_mark] = {
                "status": "PLACED" if placed else "NOT_PLACED",
                "section": label,
                "station_mm": station,
                "why": "hatched in the section, so the plane cuts it here",
                "basis": mark.basis,
                "printed_mm": mark.printed_mm,
            }
            continue
        from .weld_rules import fits_section_extremity
        if not fits_section_extremity(part, main):
            report[part_mark] = {
                "status": "NOT_PLACED",
                "why": ("does not cover the section, so the cutting plane "
                        "says which region and not where"),
                "sections": [lbl for lbl, _ in seen],
            }
            continue
        if mark is None or mark.station_mm is None:
            report[part_mark] = {
                "status": "NOT_PLACED",
                "why": f"{label} has no station of its own",
                "sections": [label],
            }
            continue
        # A plate that covers the cross section belongs at an end of the
        # member, wherever it was drawn - the same rule that identified it.
        # So a cut through it is an end cut, and a station out in the middle
        # of the member contradicts the reading rather than completing it.
        # K352's B-B cuts at 3110 on an 11650 column and names P1321, which
        # sits at 2780: the section shows the plate, it does not cut it.
        # A plate cannot lie further from its own end than its own size.
        reach = float(part.manufacturing_length_mm or 0.0)
        span = float(main.manufacturing_length_mm or 0.0)
        station = float(mark.station_mm)
        if span and min(abs(station), abs(span - station)) > reach:
            report[part_mark] = {
                "status": "NOT_PLACED",
                "why": (f"{label} cuts at {station:g} mm, out in the member, "
                        f"and a plate covering the section belongs at an end"),
                "sections": [label],
            }
            continue
        # The printed figure beside a section through a cap says *which* end
        # the cap is on. It does not say where the cap is, and on these
        # sheets it often is not a station at all: K324's C-C prints 11690,
        # which is the assembly envelope measured from under a 20 mm base
        # plate on an 11650 column - -20 to 11670. Read as the cap's near
        # face it stood the plate 40 mm proud of the steel it is welded to,
        # the same 40 mm on K324, K352 and K354.
        #
        # So the member's own end is used instead, which is the fabricator's
        # rule for a plate that covers the cross section and the rule that
        # identified it as one. The start end seats the plate outside the
        # member, at minus its own thickness, the way the length-chain pair
        # rule already does.
        station = float(mark.station_mm)
        seated = None
        if span:
            thick = float(part.thickness_mm or 0.0)
            at_start = abs(station) < abs(span - station)
            seated = -thick if at_start else span
            if abs(seated - station) > 0.5:
                station = seated
        placed = place_at_station(part, station, member=main,
                                  basis="SECTION_STATION")
        report[part_mark] = {
            "status": "PLACED" if placed else "NOT_PLACED",
            "section": label,
            "station_mm": station,
            "seated_on_the_member_end": seated,
            "printed_station_mm": mark.station_mm,
            "basis": mark.basis,
            "printed_mm": mark.printed_mm,
        }
    return report


def record_main_member(assembly) -> dict | None:
    """Write the identified main part's role onto the part itself.

    The schedule types a row ``MAIN_MEMBER`` only when its part mark repeats
    the assembly mark, and on the KOLOM sheets it never does: every row of
    K323 came out ``SECONDARY_MEMBER``, the 11,650 mm column among them.
    ``Assembly.main_part`` identifies it anyway, from the envelope and the
    lengths - but that identification lived only inside the property, and
    everything downstream asks the *part* what it is.

    ``is_unplaced`` is the one that matters. It exempts the main member from
    the origin rule, because on an assembly the origin is what the main member
    *is*. Typed a secondary member, the column read as a fitting dumped at the
    datum: it was written out with its schedule data and **no solid**, and with
    no column standing there was nothing for the fittings to weld to either, so
    the sheet produced no welds on top of no steel.

    Two limits, both deliberate:

    * Where the schedule typed a main member outright, nothing here touches
      it. A stated fact outranks a derived one.
    * Only a member is retyped. An assembly built from plates alone - SP8 -
      has a plate for its main part, and a plate is typed by what it is, not
      by the job it happens to be doing. Retyping it would send it through
      the member openings and cope passes in the writer.

    The IFC class is left as the schedule set it. Which entity a part is
    written as is a classification question the reader has not been asked;
    this is about where the part stands.
    """
    if any(p.part_type == "MAIN_MEMBER" for p in assembly.parts):
        return None
    main = assembly.main_part
    if main is None or main.part_type != "SECONDARY_MEMBER":
        return None
    main.part_type = "MAIN_MEMBER"
    return {
        "part": main.part_mark,
        "profile": main.profile.designation if main.profile else None,
        "length_mm": main.manufacturing_length_mm,
        "envelope_mm": assembly.overall_length_mm,
        "why": "identified as the assembly's main part; the schedule typed it "
               "SECONDARY_MEMBER because its mark does not repeat the "
               "assembly mark",
    }


def run(pdf_path: str | Path, schema: str = "IFC2X3", page: int = 0,
        notation_profile: str | None = None,
        notation_words: dict | None = None) -> tuple[FabricationProject, dict]:
    """Stages 0-9. Returns the canonical project plus a diagnostics bundle."""
    cats = Catalogues()
    diag: dict = {}

    # -- Stage 0 ----------------------------------------------------------
    prov, doc = intake(pdf_path, page_index=page)
    pg = doc[page]

    # -- Stage 1 ----------------------------------------------------------
    idx = extract(pg)
    diag["source_index"] = idx.summary()

    # Which issuer's words this sheet is written in. Every reader below asks for
    # the vocabulary rather than carrying one, so a Polish sheet that says Poz
    # and BL is read with the same rules and different spellings. Set per
    # conversion, never carried between drawings in a batch.
    chosen, how = detect_notation(idx.texts, prefer=notation_profile)
    if notation_words:
        chosen = extend_notation(chosen, notation_words)
        how = {**how, "extended_by_reviewer": sorted(
            w for kind in notation_words.values() for w in kind)}
    use_notation(chosen)
    diag["notation"] = {**how, "description": chosen.description,
                        "inherits": list(chosen.sources)}

    # -- Stage 2 ----------------------------------------------------------
    # The schedule is located first, by header signature over the whole sheet, so
    # the layout can exclude its text from the drawing area. A geometric band
    # cannot do this: a low section view may overlap the title block.
    sched = extract_schedule(idx)
    # A word nobody recognised is only worth asking about where not knowing it
    # cost something. A near-miss header is that case: no known heading trio
    # means no schedule, and no schedule means no parts at all.
    notation_qs = notation_questions_from(sched)
    if sched.near_miss:
        diag["notation"] = {**diag.get("notation", {}), "near_miss": sched.near_miss}
    layout = build_layout(idx, schedule_ids=sched.text_ids())
    diag["frame"] = layout.frame
    diag["title_block"] = layout.title_block
    diag["views"] = [v.to_dict() for v in layout.views]
    diag["title_block_keys"] = layout.key_values

    prov.drawing_number = _tb(layout.key_values, "drawing_number") or None
    prov.drawn_by = _tb(layout.key_values, "drawn_by") or None
    prov.drawing_scale = _tb(layout.key_values, "scale") or None
    prov.sheet_format = _tb(layout.key_values, "sheet_format") or None
    prov.project_number = _tb(layout.key_values, "project_number") or prov.project_number
    prov.project_name = _tb(layout.key_values, "project_name") or prov.project_name
    rev = _tb(layout.key_values, "revision")
    prov.drawing_revision = None if is_placeholder(rev) else rev
    status = _tb(layout.key_values, "status")
    prov.drawing_status = "UNKNOWN" if is_placeholder(status) else status

    sheet = DrawingSheet(
        sheet_id=prov.drawing_number or prov.drawing_title or prov.source_file,
        provenance=prov,
        views=[v.to_dict() for v in layout.views],
        general_notes=layout.notes,
    )
    project = FabricationProject(
        project_name=prov.project_name,
        project_number=prov.project_number,
        client=_tb(layout.key_values, "client") or None,
        ifc_schema=schema.upper(),
        sheets=[sheet],
    )
    project.notation_questions = notation_qs


    # No explicit revision field on the sheet, but Tekla templates often fold a
    # revision letter into the drawing field ("A  [B.50]"). Surface it as an RFI
    # candidate - never adopt it as the revision (hard rules 7 and 8).
    if prov.drawing_revision is None and prov.drawing_number:
        m = re.match(r"^\s*([A-Z]|\d{1,2})\s{2,}\[", prov.drawing_number)
        if m:
            project.warnings.append(
                f"POSSIBLE_REVISION_IN_DRAWING_FIELD: the drawing field reads "
                f"'{prov.drawing_number}'. The leading token '{m.group(1)}' may be a "
                "revision, but the sheet carries no explicit revision field. Not adopted "
                "automatically - raise an RFI or confirm against the revision register."
            )

    exc = _tb(layout.key_values, "execution_class")
    if is_placeholder(exc):
        project.blockers.append(
            f"EXECUTION_CLASS_UNRESOLVED: title block states '{exc or '(empty)'}' - "
            "a placeholder is not valid production information (EN 1090-2)."
        )

    # -- Stage 2/3: schedule ----------------------------------------------
    diag["schedule"] = {
        "found": sched.found,
        "columns": sched.columns,
        "rows": [r.cells for r in sched.rows],
        "totals": sched.totals.cells if sched.totals else None,
    }
    if not sched.found:
        project.blockers.append("PART_SCHEDULE_NOT_FOUND: no cutting list could be located on the sheet.")
        return project, diag

    asm_mark = (_tb(layout.key_values, "assembly_mark") or "").strip()
    assembly = Assembly(
        assembly_mark=asm_mark or "UNKNOWN",
        quantity=int(to_float(_tb(layout.key_values, "assembly_qty")) or 0) or None,
        overall_length_mm=to_float(_tb(layout.key_values, "overall_length")),
        finish=_tb(layout.key_values, "finish") or None,
        evidence=SourceEvidence(
            source_object_ids=_tb_ids(layout, "assembly_mark") + _tb_ids(layout, "overall_length"),
            extraction_method="NATIVE_TEXT",
        ),
    )

    # The banner reads "Merk: B21   lengte (mm): 5653". Both are paired to their
    # key by proximity, and where the cutting list sits directly under the banner
    # the pairing can take a value out of it instead: B21 shipped a model marked
    # SP2 with an overall length of 79 mm, and B26 one marked SP4. Neither is a
    # detailing question - a sheet cannot be shorter than the member it is made
    # from, and an assembly cannot be marked as one of its own fittings - so both
    # are refused here rather than carried into the model as facts.
    _drawn = re.search(r"\[([A-Za-z]+)\.?\s*(\d+)\]", prov.drawing_number or "")
    if _drawn:
        expect = f"{_drawn.group(1)}{_drawn.group(2)}".upper()
        if assembly.assembly_mark and assembly.assembly_mark.upper() != expect:
            project.blockers.append(
                f"ASSEMBLY_MARK_DISAGREES: the parts-list banner reads "
                f"'{assembly.assembly_mark}' but the drawing field reads "
                f"'{prov.drawing_number}'. The banner sits directly above the "
                f"cutting list and its value may have been taken from a row."
            )
            assembly.assembly_mark = f"{assembly.assembly_mark}?"

    _member_len = max((to_float(r.get("length")) or 0.0 for r in sched.rows), default=0.0)
    if assembly.overall_length_mm and assembly.overall_length_mm < _member_len - 0.5:
        project.blockers.append(
            f"ASSEMBLY_LENGTH_MISREAD: the banner gives an overall length of "
            f"{assembly.overall_length_mm:g} mm, shorter than the longest part on "
            f"the sheet at {_member_len:g} mm. An assembly is never shorter than "
            f"what it is made from, so the value was not read from the banner."
        )
        assembly.overall_length_mm = None
    if sched.totals:
        assembly.total_mass_kg = to_float(sched.totals.get("weight"))

    # -- Stage 4: canonical parts -----------------------------------------
    for row in sched.rows:
        mark = row.get("pos")
        prof_raw = row.get("profile")
        if not mark or not prof_raw:
            continue
        ev_ids = list(row.evidence.values())
        ev = SourceEvidence(source_object_ids=ev_ids, extraction_method="SCHEDULE_TABLE",
                            raw_value=" | ".join(f"{k}={v}" for k, v in row.cells.items()))
        profile = cats.resolve_profile(prof_raw, ev)
        material = cats.resolve_material(row.get("material") or "", ev)
        qty = int(to_float(row.get("qty")) or 0) or None
        length = to_float(row.get("length"))
        mass = to_float(row.get("weight"))

        is_plate = profile.family == "PLT"
        is_main = mark.strip().upper() == assembly.assembly_mark.strip().upper()
        part = Part(
            part_mark=mark,
            assembly_mark=assembly.assembly_mark,
            part_type="PLATE" if is_plate else ("MAIN_MEMBER" if is_main else "SECONDARY_MEMBER"),
            ifc_class="IfcPlate" if is_plate else ("IfcBeam" if is_main else "IfcMember"),
            profile=profile,
            material=material,
            quantity_per_assembly=qty,
            quantity_in_project=(qty * assembly.quantity) if (qty and assembly.quantity) else None,
            manufacturing_length_mm=length,
            mass_kg=mass,
            evidence=ev,
            features=ManufacturingFeatures(),
        )
        if is_plate:
            part.thickness_mm = profile.thickness_mm
            part.width_mm = profile.width_mm
            part.height_mm = length
        else:
            part.width_mm = profile.width_mm
            part.height_mm = profile.depth_mm

        # Computed mass - an independent cross-check of the schedule.
        density = material.density_kg_m3
        if is_plate and part.thickness_mm and part.width_mm and length and qty:
            vol_m3 = (part.thickness_mm / 1000) * (part.width_mm / 1000) * (length / 1000)
            part.mass_kg_computed = vol_m3 * density * qty
        elif profile.mass_per_m and length and qty:
            part.mass_kg_computed = profile.mass_per_m * (length / 1000) * qty

        assembly.parts.append(part)

    # -- Stage 4b: record which row is the main member --------------------
    retyped = record_main_member(assembly)
    if retyped:
        diag["main_member_retyped"] = retyped

    sheet.assemblies.append(assembly)
    assembly.total_mass_kg_computed = sum(
        p.mass_kg_computed for p in assembly.parts if p.mass_kg_computed is not None
    ) or None

    # -- Stage 5: dimensions ----------------------------------------------
    dims = build_dimensions(idx, layout)
    n = len(dims)
    for part in assembly.parts:
        if part.manufacturing_length_mm is not None:
            n += 1
            dims.append(schedule_dimension(
                f"DIM-{n:04d}", part.manufacturing_length_mm,
                "member_end_plane_to_member_end_plane", part.part_mark,
                list(next((r.evidence.values() for r in sched.rows if r.get("pos") == part.part_mark), [])),
                raw=str(part.manufacturing_length_mm),
            ))
    if assembly.overall_length_mm is not None:
        n += 1
        dims.append(schedule_dimension(
            f"DIM-{n:04d}", assembly.overall_length_mm, "assembly_overall_envelope",
            assembly.assembly_mark, _tb_ids(layout, "overall_length"),
            raw=str(assembly.overall_length_mm),
        ))
    project.dimensions = dims
    diag["dimension_count"] = len(dims)

    # -- Stage 7: scale + geometry ----------------------------------------
    profiles = [p.profile for p in assembly.parts if p.profile]
    plates = [(p.profile, p.manufacturing_length_mm) for p in assembly.parts
              if p.profile and p.profile.family == "PLT"]
    # Part outlines are found once, per view, and shared by every stage that wants
    # them: the scale solve, the part-geometry pass and the ordinate placement all
    # asked for the same rectangles and were each rebuilding them.
    rects_by_view = rectangles_by_view(idx, layout)
    view_scales, sheet_scale = calibrate_scales(idx, layout, profiles, plates, rects_by_view)
    # Every hole is marked on the sheet, but not always with an arc: hidden parts
    # carry only a centre mark, and then the size has to come from the callouts or
    # the general note ("unless noted otherwise") rather than from the graphic.
    centre_marks = find_centre_marks(idx.lines, sheet_scale.pt_per_mm)         if sheet_scale.resolved and sheet_scale.pt_per_mm else []
    uno_diameter = _default_hole_diameter(idx)
    diag["hole_marks"] = {
        "centre_marks": len(centre_marks),
        "unless_noted_otherwise_diameter_mm": uno_diameter,
    }

    sheet.scale_pt_per_mm = sheet_scale.pt_per_mm if sheet_scale.resolved else None
    sheet.scale_evidence = sheet_scale.evidence_ids()

    def _scale_diag(sol) -> dict:
        return {
            "pt_per_mm": sol.pt_per_mm,
            "resolved": sol.resolved,
            "anchor_kinds": sorted(sol.kinds),
            "supporting_anchors": len(sol.supporting),
            "rejected_outliers": len(sol.rejected),
            "residual_max_mm": round(sol.residual_max_mm, 4),
            "block_reason": sol.block_reason,
            "examples": sorted({a.what for a in sol.supporting})[:14],
            "rejected": sorted({f"{a.what} -> {a.scale:.6f} pt/mm" for a in sol.rejected})[:10],
        }

    label_of = {v.view_id: v.label for v in layout.views}
    # Where the sheet says it has been broken. Stated by the fabricator: a
    # section shows where each of the view's contour vectors is cut, generally
    # with a wavy or zigzag line. It is the only reading that does not need the
    # scale - and on a shortened sheet the scale is exactly what is not settled
    # yet, because the break moved the anchors that would settle it.
    breaks = find_breaks(idx.lines)
    diag["view_breaks"] = {
        "count": len(breaks),
        "stations_pt": sorted({round(b.x, 1) for b in breaks}),
        "shortened": bool(breaks),
        "note": ("nothing may be measured along a broken view; the printed "
                 "dimensions are the only reading" if breaks else
                 "no break mark: the views are drawn to length"),
    }

    diag["scale"] = _scale_diag(sheet_scale)
    diag["scale_per_view"] = {
        vid: {**_scale_diag(sol), "label": label_of.get(vid)}
        for vid, sol in view_scales.items()
    }
    resolved_views = {vid: sol.pt_per_mm for vid, sol in view_scales.items() if sol.resolved}
    diag["scale_is_uniform_across_views"] = (
        len(resolved_views) < 2 or
        (max(resolved_views.values()) - min(resolved_views.values())) / max(resolved_views.values()) <= 0.01
    )
    if not resolved_views:
        project.blockers.append(
            f"SCALE_UNRESOLVED: no view resolved a scale from independent anchors "
            f"({sheet_scale.block_reason})"
        )
    if not diag["scale_is_uniform_across_views"]:
        project.warnings.append(
            "MULTIPLE_SCALES_ON_SHEET: views do not share one scale ("
            + ", ".join(f"{label_of.get(v, v)}={s:.5f}pt/mm" for v, s in sorted(resolved_views.items()))
            + "). Each view is reconstructed at its own calibrated scale."
        )

    lines_by_id = {l.id: l for l in idx.lines}
    circles_by_id = {c.id: c for c in idx.circles}
    geom_report: list[dict] = []

    for part in assembly.parts:
        if part.part_type != "PLATE" or not part.width_mm or not part.manufacturing_length_mm:
            continue
        W, L = part.width_mm, part.manufacturing_length_mm
        # Collect every matching rectangle, then prefer one that actually contains
        # circles. A plate face is often drawn in several views and only the
        # section carries its holes; taking the first match can silently yield a
        # correct contour with none of its features.
        candidates = []
        for view in layout.views:
            sol = view_scales.get(view.view_id)
            if not sol or not sol.resolved or not sol.pt_per_mm:
                continue
            s = sol.pt_per_mm
            vlines = [lines_by_id[i] for i in view.line_ids if i in lines_by_id]
            vcirc = [circles_by_id[c] for c in view.circle_ids if c in circles_by_id]
            for rect in rects_by_view.get(view.view_id, ()):
                w_mm, h_mm = rect.w / s, rect.h / s
                if abs(w_mm - W) <= 1.5 and abs(h_mm - L) <= 1.5:
                    axis = "page_y"
                elif abs(w_mm - L) <= 1.5 and abs(h_mm - W) <= 1.5:
                    axis = "page_x"
                else:
                    continue
                inside = sum(
                    1 for c in vcirc
                    if rect.x0 - 0.5 <= c.cx <= rect.x1 + 0.5
                    and rect.y0 - 0.5 <= c.cy <= rect.y1 + 0.5
                )
                candidates.append((inside, view, rect, s, axis))
        best = max(candidates, key=lambda c: c[0])[1:] if candidates else None

        if not best:
            # No view matched a *rectangle* of the right size - which is also
            # what happens when the plate is not rectangular. SP6 is a 279 x
            # 71.4 plate with a 15 mm radius at each end of one edge, so no
            # rectangle anywhere on the sheet is its size and the face reads as
            # never drawn. It is drawn; it just is not a rectangle.
            #
            # So before falling back to the schedule's blank, look for a closed
            # outline whose two sides agree on one scale against the scheduled
            # length and width. Two independent dimensions agreeing is what
            # makes it this plate rather than something else the right shape.
            # Only on a drawing *of* this plate. On an assembly sheet a plate
            # whose face is not drawn genuinely is not drawn, and matching any
            # closed loop of about the right size there finds something else:
            # on C11 it took a three-point scrap for F50 and a twelve-point
            # one for P16, both of which measure like the plate and are not
            # the plate. A part drawing has one part, so there is nothing else
            # for it to be.
            traced = None
            if L and W and part is assembly.main_part:
                from .outline_trace import plate_outline
                traced = plate_outline(pg.get_drawings(), L, W)
            if traced:
                pts, drawn_scale = traced
                from .geometry_reconstruct import (
                    corner_features_from_outline, notches_from_outline)
                part.features.contours = [Contour(
                    contour_id=f"{part.part_mark}-OUT",
                    points=[(round(x, 1), round(y, 1)) for x, y in pts],
                    is_outer=True, closed=True, simple=True,
                    status="OUTLINE_TRACED_FROM_THE_DRAWING",
                    evidence=SourceEvidence(
                        extraction_method="NATIVE_VECTOR", confidence=1.0,
                        raw_value=(f"closed outline measuring {L:g} x {W:g} mm "
                                   f"at {drawn_scale:.4f} units/mm"),
                        note="found by size: both sides agree on one scale "
                             "against the schedule",
                    ),
                )]
                for c in corner_features_from_outline(pts, L, W):
                    part.features.corner_cuts.append(CornerCut(
                        end=c["end"], corner=c["corner"],
                        along_mm=c["along_mm"], across_mm=c["across_mm"],
                        kind=c["kind"], radius_mm=c["radius_mm"], face="PLATE",
                        evidence=SourceEvidence(
                            extraction_method="NATIVE_VECTOR", confidence=1.0,
                            raw_value=(
                                f"the outline turns the {c['end'].lower()} "
                                f"{c['corner'].lower()} corner on a "
                                f"{c['radius_mm']:g} mm radius"
                                if c["kind"] == "RADIUS" else
                                f"the outline crosses the {c['end'].lower()} "
                                f"{c['corner'].lower()} corner "
                                f"{c['along_mm']:g} x {c['across_mm']:g} mm"),
                            note="named from the traced outline, not measured "
                                 "separately"),
                    ))
                for nch in notches_from_outline(pts, L, W):
                    part.features.notch_features.append(Notch(
                        edge=nch["edge"], start_mm=nch["start_mm"],
                        length_mm=nch["length_mm"], depth_mm=nch["depth_mm"],
                        radius_mm=nch["radius_mm"], face="PLATE",
                        evidence=SourceEvidence(
                            extraction_method="NATIVE_VECTOR", confidence=1.0,
                            raw_value=(f"the outline leaves the "
                                       f"{nch['edge'].lower()} edge at "
                                       f"{nch['start_mm']:g} and returns to it "
                                       f"{nch['length_mm']:g} mm later, "
                                       f"{nch['depth_mm']:g} mm in"
                                       + (f", curving through it on a "
                                          f"{nch['radius_mm']:g} mm radius"
                                          if nch.get("radius_mm") else "")),
                            note="named from the traced outline")))
                part.local_datum_convention = (
                    "PLATE_LOCAL_DSTV_X_ALONG_LENGTH_Y_ACROSS_WIDTH")
                part.profile_rotation_deg = 0.0
                continue

            # The face really is never drawn - a stiffener shown only edge-on,
            # say. The schedule still gives a complete rectangular plate
            # (thickness, width, length), which is rank-4 authority, so a base
            # solid is built from it and labelled as schedule-derived. It
            # carries no features and no proven placement, so it stays
            # BASE_SOLID_ONLY.
            part.features.contours = [Contour(
                contour_id=f"{part.part_mark}-OUT",
                points=[(0.0, 0.0), (L, 0.0), (L, W), (0.0, W)],
                is_outer=True, closed=True, simple=True, area_mm2=L * W,
                status="SCHEDULE_DERIVED_RECTANGLE",
                evidence=SourceEvidence(
                    source_object_ids=part.evidence.source_object_ids,
                    extraction_method="SCHEDULE_TABLE",
                    raw_value=f"{W:g} x {L:g} mm from part schedule",
                    note="plate face not drawn in any view; rectangle taken from the schedule",
                ),
            )]
            part.local_datum_convention = "PLATE_LOCAL_DSTV_X_ALONG_LENGTH_Y_ACROSS_WIDTH"
            part.profile_rotation_deg = 0.0
            part.placement_status = "CENTRED_BY_CONVENTION_FACE_NOT_DRAWN"
            part.features.validation_status = ReleaseState.REVIEW_REQUIRED
            part.nc_block_reasons.append("PLATE_FACE_NOT_DRAWN_CONTOUR_FROM_SCHEDULE")
            geom_report.append({
                "part": part.part_mark,
                "contour": "SCHEDULE_DERIVED",
                "contour_mm": f"{L:.1f} x {W:.1f}",
                "note": "no face rectangle found in any view; solid built from schedule",
            })
            continue

        view, rect, s, length_axis = best
        contour = build_plate_contour(rect, s, f"{part.part_mark}-OUT",
                                      rect.line_ids, length_axis)
        part.features.contours = [contour]
        part.local_datum_convention = "PLATE_LOCAL_DSTV_X_ALONG_LENGTH_Y_ACROSS_WIDTH"
        part.profile_rotation_deg = 0.0

        vcircles = [circles_by_id[c] for c in view.circle_ids if c in circles_by_id]
        holes = extract_plate_holes(
            rect, vcircles, s, part.part_mark, length_axis,
            marks=[m for m in centre_marks
                   if rect.x0 - 0.5 <= m[0] <= rect.x1 + 0.5
                   and rect.y0 - 0.5 <= m[1] <= rect.y1 + 0.5],
            default_diameter_mm=uno_diameter,
        )
        part.features.holes = holes

        # Locate the member first: end-plate holes are usually dimensioned from
        # the member, so the offset is needed before the holes can be checked.
        main_profile = next(
            (p.profile for p in assembly.parts if p.part_type == "MAIN_MEMBER" and p.profile),
            part.profile,
        )
        member = locate_member_section(
            [lines_by_id[i] for i in view.line_ids if i in lines_by_id], s, main_profile,
        )
        member_frame = None
        dy = dz = None
        if member:
            dy, dz = plate_offset_from_member(rect, member, s)
            # A fitting is welded to the member, so its own material has to
            # reach it: at the furthest, half the section plus the fitting's
            # own longest dimension. K352's P1454 came back 1091.7 mm off the
            # centreline of a 250 mm column - the plate's face rectangle and
            # the member outline were found in different views, so the
            # subtraction measured the gap between two drawings. The
            # along-member score never sees an offset like that, because it
            # measures x; it rides into the model as steel a metre out in
            # mid-air. Where the pair is impossible the measurement is
            # declined and the convention below is used instead.
            reach = max(float(part.width_mm or 0.0),
                        float(part.manufacturing_length_mm or 0.0))
            cap = max(float(main_profile.width_mm or 0.0),
                      float(main_profile.depth_mm or 0.0)) / 2.0 + reach
            if cap and (abs(dy) > cap or abs(dz) > cap):
                geom_report.append({
                    "part": part.part_mark,
                    "offset_declined": f"dy {dy:.1f}, dz {dz:.1f} mm",
                    "note": (f"a fitting {reach:g} mm long cannot sit that far "
                             f"off the centreline of a "
                             f"{main_profile.width_mm:g} x "
                             f"{main_profile.depth_mm:g} member; the plate "
                             f"rectangle and the member outline are not in "
                             f"the same view"),
                })
                member, dy, dz = None, None, None
        if member:
            part.placement_xyz = (0.0, round(dy, 3), round(dz, 3))
            part.placement_status = "VALIDATED"
            member_frame = {
                "depth_mm": main_profile.depth_mm,
                "width_mm": main_profile.width_mm,
                "dy": dy,
                "dz": dz,
            }
        else:
            # Detailing convention: a plate is centred on the member centreline in
            # both directions unless a dimension says otherwise. Verified against
            # the Tekla model for B35, where every plate centre sits exactly on the
            # beam centre; B50 (+65) and B48 (-15) are the dimensioned exceptions
            # and are measured above, which overrides this default.
            part.placement_xyz = (0.0, 0.0, 0.0)
            part.placement_status = "CENTRED_BY_CONVENTION"

        check = snap_to_explicit_dimensions(holes, contour, explicit_values(dims), member_frame)
        for h in holes:
            h.validation_status = (
                ReleaseState.VALIDATED
                if check["checked"] and check["corroborated"] == check["checked"]
                else ReleaseState.REVIEW_REQUIRED
            )
            if h.validation_status != ReleaseState.VALIDATED:
                h.block_reason = "HOLE_GEOMETRY_NOT_FULLY_CORROBORATED_BY_EXPLICIT_DIMENSIONS"

        geom_report.append({
            "part": part.part_mark,
            "view": view.view_id,
            "view_label": view.label,
            "view_scale_pt_per_mm": round(s, 6),
            "contour_mm": f"{rect.w / s:.3f} x {rect.h / s:.3f}",
            "contour_closed": contour.closed,
            "contour_simple": contour.simple,
            "holes": len(holes),
            "hole_check": check,
            "member_section_found": bool(member),
            "placement_dy_dz": part.placement_xyz[1:] if part.placement_xyz else None,
            "placement_status": part.placement_status,
        })

    # -- Stage 7b: holes on the rolled member ------------------------------
    # Web holes live in the elevation, not in the sections, so they need their own
    # pass - missing them silently would understate the part badly.
    #
    # The band is searched over the whole sheet rather than inside a segmented
    # view: the member's flange lines are drawn as many fragments that straddle
    # view boundaries, and view assignment is not reliable enough to anchor this
    # on. Two long parallels exactly a catalogue depth apart *and* spanning the
    # scheduled member length is a strong, self-validating signature.
    main = assembly.main_part
    if main and main.profile and main.profile.resolved and main.manufacturing_length_mm:
        candidate_scales: list[tuple[str, float]] = []
        for vid, sol in view_scales.items():
            if sol.resolved and sol.pt_per_mm:
                candidate_scales.append((label_of.get(vid, vid), sol.pt_per_mm))
        if sheet_scale.resolved and sheet_scale.pt_per_mm:
            candidate_scales.append(("sheet", sheet_scale.pt_per_mm))


        band_hit = None
        seen_scales: set[float] = set()
        for origin, s_el in candidate_scales:
            key = round(s_el, 6)
            if key in seen_scales:
                continue
            seen_scales.add(key)
            band = locate_member_elevation(
                idx.lines, s_el, main.profile,
                expect_length_mm=main.manufacturing_length_mm,
            )
            if band:
                err = abs((band[2] - band[0]) / s_el - main.manufacturing_length_mm)
                if band_hit is None or err < band_hit[0]:
                    band_hit = (err, origin, band, s_el)

        if band_hit:
            _err, origin, band, s_el = band_hit
            datum_x = member_datum_from_elevation(
                band, s_el, main.manufacturing_length_mm, idx.lines
            )
            holes = extract_member_holes(band, idx.circles, s_el, main.profile,
                                         main.part_mark, datum_x,
                                         centre_marks=centre_marks,
                                         uno_diameter=uno_diameter)
            # The same methodical sweep the chain route makes: every view that
            # shows a flange face-on, not only the elevation. C11 comes down this
            # route and states eight of its holes solely in the view from
            # underneath - all eight were being lost here while the chain route
            # would have found them.
            chains_here = find_ordinate_chains(idx.lines, idx.texts, s_el,
                                               main.manufacturing_length_mm)
            if chains_here:
                for kinds, face in _views_by_face(main):
                    holes += _flange_holes_from_plan(
                        main, idx, layout, s_el, chains_here[0], centre_marks,
                        uno_diameter, len(holes), kinds=kinds, face=face)
            holes = _drop_repeats(holes)
            main.features.holes = holes
            # The elevation is often length-compressed, so X is read from the
            # printed ordinate labels rather than measured off the view. That is an
            # explicit dimension and outranks any pixel measurement (hard rule 1),
            # and it is already referenced to the left face of the member, matching
            # the DSTV x-from-end-1 convention.
            ordinate = assign_ordinate_x(
                holes, idx.texts, band, main.manufacturing_length_mm
            )
            if ordinate.get("assigned"):
                main.local_datum_convention = "MEMBER_LOCAL_END1_ORIGIN_X_ALONG_AXIS"
            # Holes the ordinate labels never reached. B48 lays its lower bolt
            # group out with running ordinates and its upper group with a bare
            # segment chain, so half the beam was read and half was not:
            # twenty-four of forty-four web holes had no station at all.
            chain_diag = {"tried": 0, "assigned": 0}
            if any(h.x_mm is None for h in holes):
                fixed = [(h.x_mm, h.evidence_cx) for h in holes
                         if h.x_mm is not None and h.evidence_cx is not None]
                for row in chain_rows(idx.texts, band):
                    stations = stations_from_chain(row, main.manufacturing_length_mm)
                    if not stations:
                        continue
                    chain_diag["tried"] += 1
                    got = assign_chain_x(holes, stations, s_el, known=fixed)
                    if got.get("assigned"):
                        chain_diag = {**chain_diag, **got}
                        break
            check = check_member_holes(holes, band, s_el, main.profile, explicit_values(dims))
            x_known = all(h.x_mm is not None for h in holes)
            fully = (
                bool(holes)
                and check["checked"] > 0
                and check["corroborated"] == check["checked"]
                and x_known
            )
            for h in holes:
                h.validation_status = (
                    ReleaseState.VALIDATED if fully else ReleaseState.REVIEW_REQUIRED
                )
                if not fully and not h.block_reason:
                    h.block_reason = "WEB_HOLE_POSITION_NOT_FULLY_CORROBORATED"
            if datum_x is not None:
                main.local_datum_convention = "MEMBER_LOCAL_END1_ORIGIN_X_ALONG_AXIS"
            diag["member_holes"] = {
                "part": main.part_mark,
                "scale_origin": origin,
                "scale_pt_per_mm": round(s_el, 6),
                "band_pt": [round(v, 2) for v in band],
                "band_depth_mm": round((band[3] - band[1]) / s_el, 3),
                "band_span_mm": round((band[2] - band[0]) / s_el, 3),
                "scheduled_length_mm": main.manufacturing_length_mm,
                "datum_proven": datum_x is not None,
                "ordinate_labels": ordinate,
                "x_from_ordinate_labels": bool(ordinate.get("assigned")),
                "holes": len(holes),
                "diameters_mm": sorted({h.diameter_mm for h in holes if h.diameter_mm}),
                "row_heights_from_bottom_flange_mm": sorted(
                    {h.y_mm for h in holes if h.y_mm is not None}
                ),
                "x_positions_mm": sorted({h.x_mm for h in holes if h.x_mm is not None}),
                "check": check,
                "segment_chain": chain_diag,
            }
        else:
            why = "NO_RESOLVED_SCALE"
            if candidate_scales:
                why = member_elevation_diagnosis(
                    idx.lines, candidate_scales[0][1], main.profile,
                    main.manufacturing_length_mm,
                )
            # A shortened elevation defeats the band search, because the band no
            # longer spans the scheduled length - but the holes are still drawn,
            # and the printed ordinate chain still says where along the member
            # they are. Giving up here threw away all eight of B22's web holes.
            recovered = _member_holes_from_chain(
                main, idx, layout, view_scales, sheet_scale, dims,
                centre_marks, uno_diameter,
            )
            # Nothing measured. On a broken view nothing *may* be measured, and
            # these are the sheets where the band search fails precisely because
            # the view is broken - AN1 prints all four of its stations, its
            # diameter and its edge distance, and delivered bare stock anyway.
            if not recovered:
                printed, printed_report = holes_from_printed(
                    main, idx, layout, explicit_values(dims), uno_diameter)
                diag["printed_holes"] = printed_report
                if printed:
                    main.features.holes = printed
                    recovered = {
                        "part": main.part_mark,
                        "route": "PRINTED_DIMENSIONS",
                        "holes": len(printed),
                        "note": ("read from the printed chain, callout and edge "
                                 "distance; nothing measured"),
                        **printed_report,
                    }
            # Single-part sheets that state every hole by callout ("3 - 22ø")
            # and place it by the dimension its extension line runs to. The
            # count stands even where a position is not printed.
            if not recovered:
                from .callout_holes import holes_from_callouts
                called, called_report = holes_from_callouts(main, idx)
                diag["callout_holes"] = called_report
                if called:
                    main.features.holes = called
                    recovered = {"part": main.part_mark, **called_report}
                    if called_report["unplaced"]:
                        main.nc_block_reasons.append(
                            f"HOLES_NOT_ALL_PLACED: {called_report['unplaced']} of "
                            f"{len(called)} stated holes have no printed position")
            if recovered:
                diag["member_holes"] = recovered
            else:
                diag["member_holes"] = {
                    "part": main.part_mark,
                    "band": "NOT_FOUND",
                    "reason": why,
                }
                main.nc_block_reasons.append("MEMBER_FEATURES_NOT_EXTRACTED")
                project.warnings.append(
                    f"MEMBER_FEATURES_NOT_EXTRACTED ({main.part_mark}): {why}"
                )

        # -- End copes ----------------------------------------------------
        # A cope is a contour feature: it is drawn whether or not the length
        # chain resolves. B50's elevation is shortened, so the band search that
        # gates the hole route above never matches and its two 72 x 105 bottom
        # copes went unseen - the beam came out square-ended and its end plates
        # were welded round a section that is not there. Detection therefore
        # stands on its own, with the band matched on depth alone.
        copes: list[Cope] = []
        for _origin, s_cope in candidate_scales:
            band_c = locate_member_elevation(idx.lines, s_cope, main.profile)
            if not band_c:
                continue
            found = find_end_copes(idx.lines, band_c, s_cope, main.profile)
            if found:
                copes = [
                    Cope(end=c["end"], flange=c["flange"],
                         length_mm=c["length_mm"], depth_mm=c["depth_mm"],
                         evidence=SourceEvidence(
                             source_object_ids=c["evidence_ids"],
                             page=1, extraction_method="NATIVE_VECTOR",
                             raw_value=f"{c['flange']} cope {c['length_mm']:g} x "
                                       f"{c['depth_mm']:g} at {c['end']}",
                             confidence=1.0))
                    for c in found
                ]
                break
        main.features.cope_features = copes

        # Ends cut on the skew, read off the web view's outline and checked
        # against the slope or offset the sheet prints.
        if not main.features.end_cuts:
            from .callout_holes import skewed_ends
            cuts, ends_report = skewed_ends(main, idx)
            diag["skewed_ends"] = ends_report
            if cuts:
                main.features.end_cuts = cuts
                main.features.mitres = max(main.features.mitres, len(cuts))
        diag["copes"] = [
            {"part": main.part_mark, "end": c.end, "flange": c.flange,
             "length_mm": c.length_mm, "depth_mm": c.depth_mm}
            for c in copes
        ]

    diag["geometry"] = geom_report


    # What the sheet prints outranks what was measured off it. The measured set
    # stands - it is the fuller one, and losing a hole is the worse error - but
    # every station that agrees with a printed one is corrected to it. A measured
    # 79.998 and a printed 80 are the same hole and not the same evidence.
    measured = assembly.main_part
    if measured is not None and measured.features.holes and measured.manufacturing_length_mm:
        diag["printed_stations"] = adopt_printed_stations(
            measured.features.holes,
            printed_chains(idx.texts, measured.manufacturing_length_mm),
        )

    # -- Instance placement along the member ------------------------------
    main = assembly.main_part
    if main and main.manufacturing_length_mm is not None:
        main.placement_xyz = (0.0, 0.0, 0.0)
        main.placement_status = "VALIDATED"
        main.local_datum_convention = "MEMBER_LOCAL_END1_ORIGIN_X_ALONG_AXIS"
        main.profile_rotation_deg = 0.0
        main.instance_placements = [(0.0, 0.0, 0.0)]
        main.instance_labels = [main.part_mark]
        main.instance_notes = [""]
        L = main.manufacturing_length_mm

        # A different plate mark at each end closes the same length chain as one
        # mark with a quantity of two, but the chain cannot say which is which.
        # B34's F63 and F52 are both 150 x 286 x 10 and were both left sitting at
        # station 0, so neither ever met the member and the assembly came out
        # with no weld on it at all.
        pair_ends: dict[str, str] = {}
        singles = [p for p in assembly.parts
                   if p is not main and p.part_type == "PLATE" and p.thickness_mm
                   and (p.quantity_per_assembly or 1) == 1
                   and fits_section_extremity(p, main)]
        if (len(singles) == 2 and assembly.overall_length_mm
                and abs(assembly.overall_length_mm
                        - (L + sum(float(p.thickness_mm) for p in singles))) <= 0.5):
            pair_ends = end_plates_by_section(singles, idx, layout) or {}
            diag["end_plate_pair"] = {
                "marks": [p.part_mark for p in singles],
                "chain": f"{L:g} + "
                         f"{' + '.join(f'{float(p.thickness_mm):g}' for p in singles)}"
                         f" = {assembly.overall_length_mm:g}",
                "ends": pair_ends or "NOT_SAID_BY_THE_SECTIONS",
            }

        for part in assembly.parts:
            if part is main or part.part_type != "PLATE" or not part.thickness_mm:
                continue
            qty = part.quantity_per_assembly or 1
            dy, dz = (part.placement_xyz or (0.0, 0.0, 0.0))[1:]
            if part.part_mark in pair_ends:
                end = pair_ends[part.part_mark]
                x = -float(part.thickness_mm) if end == "START" else L
                part.instance_placements = [(x, dy, dz)]
                part.instance_labels = [f"{part.part_mark}-01"]
                part.instance_notes = [
                    f"end plate at the {end.lower()} of the member; the length "
                    f"chain proves there is one at each end and section "
                    f"{'A' if end == 'START' else 'B'} names this one"
                ]
            elif qty == 2 and assembly.overall_length_mm and abs(
                assembly.overall_length_mm - (L + 2 * part.thickness_mm)
            ) <= 0.5:
                part.instance_placements = [(-part.thickness_mm, dy, dz), (L, dy, dz)]
                part.instance_labels = [f"{part.part_mark}-01", f"{part.part_mark}-02"]
                part.instance_notes = [
                    "end 1 plate; position proven by length chain",
                    "end 2 plate; position proven by length chain, "
                    "mirroring about its own plane NOT proven from a single section",
                ]
                part.instance_notes[1] += " - see NCBlockReason"
            else:
                part.instance_placements = [(0.0, dy, dz)] * qty
                part.instance_labels = [f"{part.part_mark}-{i + 1:02d}" for i in range(qty)]
                part.instance_notes = ["along-member position UNRESOLVED"] * qty
                part.placement_status = "UNRESOLVED_ALONG_MEMBER"

        # The length-chain rule above only ever resolves a symmetric pair of end
        # plates. Everything else - a base plate, a cap, stiffeners up the shaft -
        # is located from the printed running-ordinate chain instead, which is
        # the only sound reading of a shortened elevation.
        diag["ordinate_placement"] = _place_from_ordinates(
            assembly, idx, layout, sheet_scale, diag,
            [r for rs in rects_by_view.values() for r in rs],
            paths=pg.get_drawings(),
        )

        # Every piece the schedule counts is in the assembly, whether or not
        # a view says where. A part left with no instances at all is not
        # unplaced - it is absent, and an absent part is absent from the
        # count as well, which is the one failure here that is hardest to
        # see. K352 schedules three IPE300 stubs as Pr1866, no long view
        # draws an outline that matches them, and the assembly came out
        # three pieces short with nothing saying so.
        #
        # The plate loop above has always padded to the scheduled quantity
        # for this reason. Everything else is padded here, and says in its
        # own note that the position is the reader declining rather than an
        # answer; the writer withholds geometry at a zero station and the NC
        # gate blocks on it.
        diag["padded_to_schedule"] = _pad_to_schedule(assembly)

    classify_end_plates(project)

    # -- Stage 6: conflicts -----------------------------------------------
    note_grades = parse_scoped_note_grades(layout.notes)
    diag["scoped_note_grades"] = [
        {"grade": g, "scope": s, "note": n} for g, s, n in note_grades
    ]
    project.conflicts.extend(check_material_note_vs_schedule(assembly, note_grades))

    len_conflict, len_msgs = reconcile_assembly_length(assembly, idx.texts)
    if len_conflict:
        project.conflicts.append(len_conflict)
    assembly.validation_messages.extend(len_msgs)
    assembly.validation_messages.extend(check_mass(assembly))

    weld = next((repair_glyphs(nt) for nt in layout.notes if _WELD_NOTE_RE.search(nt)), None)
    for part in assembly.parts:
        part.features.weld_instruction = weld

    # -- Stage 9 ----------------------------------------------------------
    # Every hole the sheet draws, counted back out of the model before anything
    # is graded. A part's holes count once per instance, so a bolt group drawn
    # in one section and cut into both ends of the member reconciles.
    diag["drawn_hole_ledger"] = reconcile_drawn_holes(project, idx, layout)
    project.warnings.extend(diag["drawn_hole_ledger"]["errors"])

    grade_project(project)
    doc.close()

    # A missing scale only costs something if something needed measuring. AN1
    # and its family are read entirely from the printed chain, the callout and
    # the edge distance, on views that are broken and so may not be measured at
    # all - they came out fully read and still carrying a blocker saying the
    # sheet had failed. The blocker stands where it cost a reading and becomes a
    # note where it did not.
    if any(b.startswith("SCALE_UNRESOLVED") for b in project.blockers):
        printed = (diag.get("printed_holes") or {}).get("holes") or 0
        measured_nothing = printed > 0 and all(
            p.geometry_status is not GeometryStatus.BASE_SOLID_ONLY
            for _a, p in project.all_parts()
        )
        if measured_nothing:
            project.blockers = [b for b in project.blockers
                                if not b.startswith("SCALE_UNRESOLVED")]
            project.warnings.append(
                "SCALE_NOT_NEEDED: no view resolved a scale, and none was "
                "required - every feature on this sheet was read from a printed "
                "dimension. The views are broken, so nothing may be measured "
                "along them in any case."
            )
            diag["scale"] = {**(diag.get("scale") or {}), "needed": False}

    return project, diag
