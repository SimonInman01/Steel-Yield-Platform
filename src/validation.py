"""Stage 10 - validation, evidence sidecars and the human review report."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import ifcopenshell

from .fabrication_schema import FabricationProject, ReleaseState, Resolution
from .printed_features import hole_rows


def _w(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def write_features_json(project: FabricationProject, path: str | Path) -> Path:
    payload = {
        "exchange_view": project.exchange_view,
        "ifc_schema": project.ifc_schema,
        "source_status": project.source_status,
        "coordinate_system": project.coordinate_system,
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "assemblies": [],
    }
    for sheet in project.sheets:
        for asm in sheet.assemblies:
            payload["assemblies"].append({
                "assembly_mark": asm.assembly_mark,
                "quantity": asm.quantity,
                "overall_length_mm": asm.overall_length_mm,
                "total_mass_kg": asm.total_mass_kg,
                "total_mass_kg_computed": asm.total_mass_kg_computed,
                "finish": asm.finish,
                "release_state": asm.release_state.value,
                "parts": [json.loads(p.model_dump_json()) for p in asm.parts],
            })
    return _w(Path(path), json.dumps(payload, indent=2, ensure_ascii=False))


def write_evidence_json(project: FabricationProject, diag: dict, path: str | Path) -> Path:
    payload = {
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "provenance": [json.loads(s.provenance.model_dump_json()) for s in project.sheets],
        "source_index": diag.get("source_index"),
        "layout": {
            "frame": diag.get("frame"),
            "title_block": diag.get("title_block"),
            "views": diag.get("views"),
        },
        "title_block_keys": diag.get("title_block_keys"),
        "general_notes": [n for s in project.sheets for n in s.general_notes],
        "scoped_note_grades": diag.get("scoped_note_grades"),
        "schedule": diag.get("schedule"),
        "scale_calibration": diag.get("scale"),
        "scale_per_view": diag.get("scale_per_view"),
        "scale_is_uniform_across_views": diag.get("scale_is_uniform_across_views"),
        "geometry_reconstruction": diag.get("geometry"),
        "member_holes": diag.get("member_holes"),
        "notation": diag.get("notation"),
        "view_breaks": diag.get("view_breaks"),
        "printed_holes": diag.get("printed_holes"),
        "printed_stations": diag.get("printed_stations"),
        "drawn_hole_ledger": diag.get("drawn_hole_ledger"),
        "copes": diag.get("copes"),
        "end_plate_pair": diag.get("end_plate_pair"),
        "nc1_audit": diag.get("nc1_audit"),
        "nc1_adoption": diag.get("nc1_adoption"),
        "tekla_model": diag.get("tekla"),
        "weld_rules": diag.get("weld_rules"),
        "welds_skipped": diag.get("welds_skipped"),
        "decisions": diag.get("decisions"),
        "open_questions": diag.get("open_questions"),
        "dimensions": [json.loads(d.model_dump_json()) for d in project.dimensions],
        "conflicts": [json.loads(c.model_dump_json()) for c in project.conflicts],
        "blockers": project.blockers,
        # Who answered what the sheet does not say. Without this a part released
        # on a reviewer's answer has no trail back to the person who gave it.
        "reviewer_answers": project.reviewer_answers,
        "warnings": project.warnings,
    }
    return _w(Path(path), json.dumps(payload, indent=2, ensure_ascii=False))


def validate_ifc(path: str | Path) -> dict:
    """Re-open the written file and confirm it parses and holds what we claim."""
    f = ifcopenshell.open(str(path))
    counts = {
        k: len(f.by_type(k)) for k in (
            "IfcProject", "IfcSite", "IfcBuilding", "IfcBuildingStorey",
            "IfcElementAssembly", "IfcBeam", "IfcPlate", "IfcMember",
            "IfcExtrudedAreaSolid", "IfcIShapeProfileDef",
            "IfcArbitraryClosedProfileDef", "IfcArbitraryProfileDefWithVoids",
            "IfcPropertySet", "IfcRelAggregates", "IfcRelAssociatesMaterial",
        )
    }
    issues: list[str] = []
    if not f.by_type("IfcProject"):
        issues.append("No IfcProject.")
    for asm in f.by_type("IfcElementAssembly"):
        kids = [o for rel in f.by_type("IfcRelAggregates")
                if rel.RelatingObject == asm for o in rel.RelatedObjects]
        if not kids:
            issues.append(f"Assembly {asm.Name} has no aggregated parts.")
    for prod in f.by_type("IfcProduct"):
        if prod.is_a() in ("IfcBeam", "IfcPlate", "IfcMember") and prod.Representation is None:
            issues.append(f"{prod.is_a()} {prod.Name} has no geometric representation.")
    units = f.by_type("IfcUnitAssignment")
    length_ok = any(
        u.is_a("IfcSIUnit") and u.UnitType == "LENGTHUNIT" and u.Prefix == "MILLI"
        for ua in units for u in ua.Units
    )
    if not length_ok:
        issues.append("Length unit is not millimetres.")
    return {"schema": f.schema, "entity_counts": counts, "issues": issues,
            "total_entities": len(list(f))}


def write_report(project: FabricationProject, diag: dict, ifc_check: dict,
                 outputs: dict[str, str], path: str | Path) -> Path:
    L: list[str] = []
    a = L.append
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")

    a("# Fabrication Manufacturing View - Validation Report")
    a("")
    a(f"Generated {now}")
    a("")
    a("## 1. Source and document control")
    a("")
    for sheet in project.sheets:
        p = sheet.provenance
        a(f"| Field | Value |")
        a(f"|---|---|")
        for k, v in [
            ("Source file", p.source_file), ("SHA-256", p.sha256),
            ("File size", f"{p.file_size:,} bytes"), ("Pages", p.page_count),
            ("Source system", p.source_system), ("Producer", p.producer),
            ("Drawing title", p.drawing_title), ("Drawing number", p.drawing_number),
            ("Drawing revision", p.drawing_revision or "UNRESOLVED"),
            ("Drawing status", p.drawing_status),
            ("Drawing date", p.drawing_date), ("Drawn by", p.drawn_by),
            ("Printed scale", p.drawing_scale), ("Sheet format", p.sheet_format),
            ("Project", f"{p.project_name} / {p.project_number}"),
            ("Geometry mode", p.geometry_mode.value), ("Language", p.language),
            ("Calibrated scale", f"{sheet.scale_pt_per_mm:.6f} pt/mm" if sheet.scale_pt_per_mm else "UNRESOLVED"),
        ]:
            a(f"| {k} | {v if v is not None else 'UNRESOLVED'} |")
        a("")

    a("## 2. Extraction")
    a("")
    si = diag.get("source_index", {})
    a(f"- Source objects indexed: {si.get('text_objects')} text, {si.get('line_objects')} line, "
      f"{si.get('circle_objects')} circle, {si.get('image_objects')} image")
    a(f"- Views segmented: {len(diag.get('views') or [])}")
    for v in diag.get("views") or []:
        a(f"  - `{v['view_id']}` **{v['label']}** ({v['kind']}): "
          f"{v['line_count']} lines, {v['circle_count']} circles, {v['text_count']} texts")
    a(f"- Dimensions modelled: {diag.get('dimension_count')}")
    a("")

    a("## 3. Scale calibration")
    a("")
    sc = diag.get("scale", {})
    a(f"- Result: **{'RESOLVED' if sc.get('resolved') else 'UNRESOLVED'}** "
      f"at `{sc.get('pt_per_mm'):.6f} pt/mm`" if sc.get("pt_per_mm") else "- Result: **UNRESOLVED**")
    a(f"- Independent anchor kinds: {', '.join(sc.get('anchor_kinds') or []) or 'none'}")
    a(f"- Corroborating measurements kept: {sc.get('supporting_anchors')}")
    a(f"- Outliers rejected: {sc.get('rejected_outliers')}")
    a(f"- Worst residual across kept anchors: {sc.get('residual_max_mm')} mm")
    if sc.get("block_reason"):
        a(f"- Block reason: `{sc['block_reason']}`")
    a("")
    per_view = diag.get("scale_per_view") or {}
    if per_view:
        uniform = diag.get("scale_is_uniform_across_views")
        a(f"- Uniform scale across views: **{uniform}**")
        a("")
        a("| View | Label | Resolved | pt/mm | Anchors kept | Rejected | Worst residual (mm) | Kinds |")
        a("|---|---|---|---|---|---|---|---|")
        for vid, s in per_view.items():
            pt = s.get("pt_per_mm")
            pt_txt = f"{pt:.6f}" if pt else "-"
            kinds = ", ".join(s.get("anchor_kinds") or []) or "-"
            a(f"| `{vid}` | {s.get('label')} | {s.get('resolved')} | {pt_txt} | "
              f"{s.get('supporting_anchors')} | {s.get('rejected_outliers')} | "
              f"{s.get('residual_max_mm')} | {kinds} |")
        a("")
    a("The printed scale note is never used to resolve geometry. Evidence used:")
    a("")
    for ex in (sc.get("examples") or []):
        a(f"  - {ex}")
    if sc.get("rejected"):
        a("")
        a("Rejected as inconsistent with the consensus:")
        a("")
        for r in sc["rejected"]:
            a(f"  - {r}")
    a("")

    a("## 4. Schedule reconciliation")
    a("")
    sched = diag.get("schedule", {})
    if sched.get("found"):
        cols = list((sched.get("columns") or {}).keys())
        a(f"Columns bound: `{', '.join(cols)}`")
        a("")
        a("| " + " | ".join(cols) + " |")
        a("|" + "---|" * len(cols))
        for r in sched.get("rows") or []:
            a("| " + " | ".join(str(r.get(c, "")) for c in cols) + " |")
        if sched.get("totals"):
            a("| " + " | ".join(str((sched['totals']).get(c, "")) for c in cols) + " |")
        a("")
    for sheet in project.sheets:
        for asm in sheet.assemblies:
            for m in asm.validation_messages:
                a(f"- {m}")
    a("")

    a("## 5. Geometry reconstruction")
    a("")
    for g in diag.get("geometry") or []:
        a(f"### Part {g.get('part')}")
        a("")
        if g.get("contour") == "NOT_FOUND":
            a("- Outer contour: **NOT FOUND** in any segmented view.")
            a("")
            continue
        a(f"- View: `{g.get('view')}`")
        a(f"- Outer contour: {g.get('contour_mm')} mm, "
          f"closed={g.get('contour_closed')}, simple={g.get('contour_simple')}")
        a(f"- Holes extracted from native vectors: {g.get('holes')}")
        a(f"- Member cross-section located in same view: {g.get('member_section_found')}")
        a(f"- Plate offset from member centre (dy, dz): {g.get('placement_dy_dz')} mm "
          f"[{g.get('placement_status')}]")
        hc = g.get("hole_check") or {}
        a(f"- Corroboration against explicit printed dimensions: "
          f"**{hc.get('corroborated')}/{hc.get('checked')}**")
        a("")
        if hc.get("details"):
            a("| Check | Derived (mm) | Matching drawing dimension | Corroborated |")
            a("|---|---|---|---|")
            for d in hc["details"]:
                a(f"| {d['check']} | {d['derived_mm']} | "
                  f"{d['matched_drawing_dimension_mm'] if d['matched_drawing_dimension_mm'] is not None else '-'} | "
                  f"{'yes' if d['corroborated'] else 'NO'} |")
            a("")

    a("## 6. Conflicts")
    a("")
    if not project.conflicts:
        a("No semantic conflicts detected.")
    for c in project.conflicts:
        a(f"### `{c.conflict_id}` - {c.resolution.value}")
        a("")
        a(f"{c.description}")
        a("")
        for cand in c.candidates:
            if "authority" in cand and "value" in cand:
                a(f"- **{cand['authority']}**: `{cand['value']}` ({cand.get('source')})")
            else:                       # readers that record other fields (the US sheets): show them all
                a("- " + ", ".join(f"{k}: `{v}`" for k, v in cand.items()))
        a("")
        a(f"Rule applied: `{c.rule_applied}`")
        if c.resolved_value is not None:
            a("")
            a(f"Resolved value: **{c.resolved_value}**")
        a("")
        a(f"Blocks NC: {'yes' if c.blocks_nc else 'no'}")
        a("")

    a("## 7. Release state")
    a("")
    a("| Assembly | Part | Geometry status | Release state | Route | Block reasons |")
    a("|---|---|---|---|---|---|")
    for asm, part in project.all_parts():
        a(f"| {asm.assembly_mark} | {part.part_mark} | {part.geometry_status.value} | "
          f"{part.release_state.value} | {part.machine_route or '-'} | "
          f"{'<br>'.join(part.nc_block_reasons) or '-'} |")
    a("")
    a("### Project blockers")
    a("")
    if not project.blockers:
        a("None.")
    for b in project.blockers:
        a(f"- {b}")
    a("")
    a("### Warnings and RFI candidates")
    a("")
    if not project.warnings:
        a("None.")
    for w in project.warnings:
        a(f"- {w}")
    a("")

    audit = diag.get("nc1_audit")
    if audit:
        a("## 7b. Authoritative source audit (DSTV/NC1)")
        a("")
        a(f"Source: `{audit['nc1_dir']}`")
        a("")
        a(f"- Parts audited: {audit['summary']['parts_audited']}")
        a(f"- Parts with no NC1: {audit['summary']['parts_without_nc1']}")
        a(f"- Field conflicts: **{audit['summary']['field_conflicts']}**")
        a("")
        for part in audit["parts"]:
            h = part["holes"]
            a(f"### {part['part_mark']} vs `{part['nc1_file']}`")
            a("")
            a("| Field | Drawing-derived | NC1 | Verdict |")
            a("|---|---|---|---|")
            for r in part["fields"]:
                a(f"| {r['field']} | {r['derived']} | {r['authoritative']} | {r['verdict']} |")
            a("")
            a(f"- Holes: {h['derived_count']} derived vs {h['authoritative_count']} in NC1")
            if h["positionally_matched"] is not None:
                a(f"- Positionally matched: **{h['positionally_matched']}**, "
                  f"unmatched in NC1: {h['unmatched_authoritative']}")
            else:
                a("- Positional match not attempted: along-member datum unresolved")
            a(f"- Diameters agree: {h['diameters_agree']} "
              f"({h['diameters_derived']} vs {h['diameters_authoritative']})")
            a(f"- Hole heights agree: {h['hole_heights_agree']} "
              f"({h['hole_heights_derived']} vs {h['hole_heights_authoritative']})")
            a(f"- Faces agree: {h['faces_agree']} "
              f"({h['faces_derived']} vs {h['faces_authoritative']})")
            a("")
        a("NC1 is an authoritative manufacturing export and outranks a drawing-derived "
          "reading, but a disagreement is reported rather than silently applied: which "
          "source governs is a contract-policy decision.")
        a("")

    welded = [(asm, w) for sheet in project.sheets for asm in sheet.assemblies for w in asm.welds]
    if welded:
        a("## 7c. Welds")
        a("")
        bad = [(asm, w) for asm, w in welded if (w.penetration_fraction or 0) > 0.01]
        total = sum(w.length_mm or 0.0 for _a, w in welded)
        legs = sorted({w.leg_z_mm for _a, w in welded if w.leg_z_mm})
        a(f"- Welds: **{len(welded)}**, total run {total:.1f} mm")
        a(f"- Leg sizes: {', '.join(f'{l:g} mm' for l in legs) or 'UNRESOLVED'}")
        a(f"- Laid cleanly on the joint: **{len(welded) - len(bad)} of {len(welded)}**")
        a("")
        a("Each fillet is rebuilt on its joint rather than copied from the source "
          "model, because a model stores a weld as deposited metal that "
          "interpenetrates the parts it joins. The free quadrant is measured "
          "against the assembly's own solids, not assumed.")
        a("")
        if bad:
            a("| Weld | Leg (mm) | Length (mm) | Inside a part |")
            a("|---|---|---|---|")
            for _asm, x in bad:
                a(f"| {x.weld_id} | {x.leg_z_mm or '-'} | {x.length_mm or '-'} | "
                  f"{(x.penetration_fraction or 0) * 100:.0f}% |")
            a("")
            a("These could not be placed clear of the steel and are marked "
              "REVIEW_REQUIRED; treat their geometry as provisional.")
            a("")

    bound = check_features_bound(project)
    a("## 7b. Features bound in the shape")
    a("")
    if not bound:
        a("Every hole, cope and cut lies in the steel it is cut into.")
        a("")
    else:
        a("| Part | Feature | Check | Detail |")
        a("|---|---|---|---|")
        for b in bound:
            a(f"| {b['part']} | {b['feature']} | `{b['check']}` | {b['detail']} |")
        a("")
        a("A feature is cut into steel, never floating in fresh air. Each row "
          "above is a feature the geometry cannot account for - go and look at "
          "it rather than release it.")
        a("")

    a("## 8. IFC validation")
    a("")
    a(f"- Schema: **{ifc_check.get('schema')}**")
    a(f"- Total entities: {ifc_check.get('total_entities')}")
    a("")
    a("| Entity | Count |")
    a("|---|---|")
    for k, v in (ifc_check.get("entity_counts") or {}).items():
        a(f"| {k} | {v} |")
    a("")
    issues = ifc_check.get("issues") or []
    a(f"- Structural issues: {len(issues)}")
    for i in issues:
        a(f"  - {i}")
    a("")

    a("## 9. Output bundle")
    a("")
    for k, v in outputs.items():
        a(f"- `{k}`: {v}")
    a("")
    a("## 10. Declaration")
    a("")
    a(f"This file is a **{project.source_status}**. It is a controlled custom exchange "
      f"profile (`{project.exchange_view}`) built from standard IFC entities and documented "
      "property sets. It is not a tested buildingSMART Reference View.")
    a("")
    approved = [p for _, p in project.all_parts() if p.release_state == ReleaseState.APPROVED_FOR_NC]
    a(f"NC release: **{'APPROVED PARTS PRESENT' if approved else 'BLOCKED'}** - "
      f"{len(approved)} of {len(project.all_parts())} parts approved for NC. "
      "No reviewer approval is recorded by the automated pipeline.")
    return _w(Path(path), "\n".join(L) + "\n")


# A hole needs steel around it, not just under it. Anything closer than this to
# an edge is either mis-read or a detail that wants a human eye on it.
MIN_EDGE_DISTANCE_MM = 8.0


def check_features_bound(project) -> list[dict]:
    """Every feature must lie in the steel it is cut into.

    The fabricator's rule, in his words: features are always bound in the shape,
    not floating in fresh air. It is the check that caught a 40.8 degree mitre
    invented on a square-cut beam, and it is the one that would have caught a
    hole stationed 1.3 m off the end of its own member.

    Each finding names the feature, what it failed, and the numbers - so it reads
    as something to go and look at rather than a bare count. Nothing here alters
    the model; a check that quietly corrects what it finds hides the fault.
    """
    out: list[dict] = []

    def fail(part, feature_id, kind, why):
        out.append({"part": part.part_mark, "feature": feature_id,
                    "check": kind, "detail": why})

    for _asm, part in project.all_parts():
        feats = part.features
        if feats is None:
            continue
        prof = part.profile
        rolled = bool(prof and prof.depth_mm and prof.width_mm
                      and part.part_type == "MAIN_MEMBER")
        L = float(part.manufacturing_length_mm or 0.0)

        copes = list(feats.cope_features or [])
        for c in copes:
            if not rolled:
                continue
            depth = float(prof.depth_mm)
            if L and c.length_mm > L / 2.0:
                fail(part, f"cope {c.end} {c.flange}", "COPE_LONGER_THAN_HALF_THE_MEMBER",
                     f"{c.length_mm:g} mm of a {L:g} mm member")
            if c.depth_mm >= depth / 2.0:
                fail(part, f"cope {c.end} {c.flange}", "COPE_DEEPER_THAN_HALF_THE_SECTION",
                     f"{c.depth_mm:g} mm into a {depth:g} mm section")

        for cut in feats.end_cuts or []:
            if not L:
                continue
            x = float(cut.x_at_centre or 0.0)
            # A raked cut crosses the axis *inboard* of the corner the length is
            # measured to, by the rake over half the section - C1's HEA240 at
            # 9.382 degrees crosses 19.00 mm in, which is (230/2)*tan(9.382)
            # exactly. Allow that much and no more, so a real rake passes and a
            # cut floating in the middle of a member still does not.
            nx, ny, nz = (abs(float(v)) for v in (cut.normal or (1.0, 0.0, 0.0)))
            inset = 1.0
            if nx > 1e-6 and prof:
                inset += (nz / nx) * float(prof.depth_mm or 0.0) / 2.0
                inset += (ny / nx) * float(prof.width_mm or 0.0) / 2.0
            if min(abs(x), abs(x - L)) > inset:
                fail(part, f"end cut {cut.end}", "CUT_IS_NOT_AT_AN_END",
                     f"crosses the axis at {x:g} on a {L:g} mm member, "
                     f"more than the {inset:.1f} mm its rake accounts for")
            if cut.angle_deg is not None and abs(float(cut.angle_deg)) >= 60.0:
                fail(part, f"end cut {cut.end}", "CUT_ANGLE_IMPLAUSIBLE",
                     f"{cut.angle_deg:g} deg off square")

        for h in feats.holes or []:
            if h.x_mm is None or h.y_mm is None:
                continue                    # unplaced is a different complaint
            x, y = float(h.x_mm), float(h.y_mm)
            r = float(h.diameter_mm or 0.0) / 2.0
            if L and not (-1e-6 <= x <= L):
                fail(part, h.feature_id, "HOLE_OFF_THE_END_OF_THE_PART",
                     f"x {x:g} on a {L:g} mm part")
            elif L and min(x - r, L - x - r) < MIN_EDGE_DISTANCE_MM:
                fail(part, h.feature_id, "HOLE_TOO_CLOSE_TO_AN_END",
                     f"x {x:g} leaves {min(x - r, L - x - r):.1f} mm of steel")

            if rolled:
                depth, width = float(prof.depth_mm), float(prof.width_mm)
                tf = float(prof.flange_thickness_mm or 0.0)
                root = tf + float(prof.fillet_radius_mm or 0.0)
                if h.face == "v":               # up the web from the bottom flange
                    if not (root <= y <= depth - root):
                        fail(part, h.feature_id, "WEB_HOLE_OUTSIDE_THE_CLEAR_WEB",
                             f"y {y:g}, web runs {root:g} to {depth - root:g}")
                elif h.face in ("o", "u"):      # across a flange
                    if abs(y) > width / 2.0 and not (0.0 <= y <= width):
                        fail(part, h.feature_id, "FLANGE_HOLE_OFF_THE_FLANGE",
                             f"y {y:g} across a {width:g} mm flange")
                for c in copes:
                    c_lo, c_hi = ((0.0, c.length_mm) if c.end == "START"
                                  else (L - c.length_mm, L))
                    in_cope_z = (h.face == "o" and c.flange == "TOP") or                                 (h.face == "u" and c.flange == "BOTTOM")
                    if in_cope_z and c_lo - r <= x <= c_hi + r:
                        fail(part, h.feature_id, "HOLE_IN_STEEL_A_COPE_HAS_REMOVED",
                             f"x {x:g} sits in the {c.end} {c.flange} cope "
                             f"({c_lo:g} to {c_hi:g})")
            else:
                w = float(part.width_mm or 0.0)
                if w and not (-1e-6 <= y <= w):
                    fail(part, h.feature_id, "HOLE_OFF_THE_EDGE_OF_THE_PLATE",
                         f"y {y:g} on a {w:g} mm wide plate")
                elif w and min(y - r, w - y - r) < MIN_EDGE_DISTANCE_MM:
                    fail(part, h.feature_id, "HOLE_TOO_CLOSE_TO_A_PLATE_EDGE",
                         f"y {y:g} leaves {min(y - r, w - y - r):.1f} mm of steel")
    return out


# How far one part may reach into another before it is a clash rather than a
# rounding difference between two readings.
CLASH_TOL_MM = 1.0


def check_no_clashes(project, samples: int = 6) -> list[dict]:
    """Steel does not penetrate steel.

    Stated by the fabricator, and it is the check that would have caught most of
    what had to be caught by eye: a plate lying across the section and through
    the web, a fitting seated half inside a flange, a member run long for a rake
    and left running through its own cap plate.

    Each plate is sampled through its own volume and the samples are tested
    against the member's solid - flanges and web, less its cuts and copes - and
    against every other plate. What comes back is the pair and how deep it
    reaches, because "they clash" is not actionable and "18 mm into the web" is.
    """
    from .weld_geometry import build_material_tester, _cross, _norm, _sub

    out: list[dict] = []
    seen = set()
    for asm, _part in project.all_parts():
        if id(asm) in seen:
            continue
        seen.add(id(asm))
        main = asm.main_part
        if main is None:
            continue
        member_only = _member_tester(main)
        slabs = _plate_slabs(asm, main)
        for i, (part_a, label_a, frame_a) in enumerate(slabs):
            inside_a = _slab_tester(frame_a)
            depth = _worst_reach(frame_a, member_only, samples)
            if depth > CLASH_TOL_MM:
                out.append({"a": label_a, "b": main.part_mark,
                            "reach_mm": round(depth, 1),
                            "detail": f"{label_a} reaches {depth:.1f} mm into "
                                      f"{main.part_mark}"})
            for part_b, label_b, frame_b in slabs[i + 1:]:
                # Plate against plate is measured, not sampled. Sampling a volume
                # on a grid misses a thin slab between the samples - C11's F16 and
                # P16 shared 10 x 123 x 10 mm of steel and the sampler called it
                # clean. Both are boxes in their own frames, and where those
                # frames are axis aligned the intersection is arithmetic.
                d = _box_overlap(frame_a, frame_b)
                if d is None:
                    d = _worst_reach(frame_a, _slab_tester(frame_b), samples)
                if d > CLASH_TOL_MM:
                    out.append({"a": label_a, "b": label_b, "reach_mm": round(d, 1),
                                "detail": f"{label_a} and {label_b} share "
                                          f"{d:.1f} mm of steel"})
    return out


def _plate_slabs(asm, main):
    """Every placed plate instance as (part, label, frame)."""
    from .weld_geometry import _cross, _norm
    from .weld_rules import is_unplaced, on_a_member

    out = []
    for part in asm.parts:
        if part is main or part.part_type != "PLATE":
            continue
        t = float(part.thickness_mm or 0.0)
        w = float(part.width_mm or 0.0)
        L = float(part.manufacturing_length_mm or 0.0)
        if not (t and w and L):
            continue
        frames = part.instance_axes or []
        labels = part.instance_labels or []
        for i, loc in enumerate(part.instance_placements or []):
            if is_unplaced(part, i, on_a_member(asm)):
                continue
            axis, ref = (frames[i] if i < len(frames)
                         else ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0)))
            axis, ref = _norm(axis), _norm(ref)
            out.append((part,
                        labels[i] if i < len(labels) else f"{part.part_mark}-{i + 1:02d}",
                        (tuple(loc), axis, ref, _norm(_cross(axis, ref)), t, w, L)))
    return out


def _axis_aligned(frame):
    """(lo, hi) of a slab that lies square to the model axes, else None."""
    loc, axis, ref, third, t, w, L = frame
    lo, hi = [0.0] * 3, [0.0] * 3
    for vec, extent, from_face in ((axis, t, True), (ref, w, False),
                                   (third, L, False)):
        k = next((i for i in range(3) if abs(vec[i]) > 0.999), None)
        if k is None:
            return None                       # skewed: not this method's business
        if from_face:
            a, b = loc[k], loc[k] + vec[k] * extent
        else:
            a, b = loc[k] - extent / 2.0, loc[k] + extent / 2.0
        lo[k], hi[k] = min(a, b), max(a, b)
    return lo, hi


def _box_overlap(frame_a, frame_b):
    """Smallest overlap of two axis-aligned slabs, or None if either is skewed."""
    a, b = _axis_aligned(frame_a), _axis_aligned(frame_b)
    if a is None or b is None:
        return None
    laps = [min(a[1][k], b[1][k]) - max(a[0][k], b[0][k]) for k in range(3)]
    return min(laps) if all(v > 0 for v in laps) else 0.0


def _slab_tester(frame):
    """Is this point inside that plate?"""
    from .weld_geometry import _sub

    loc, axis, ref, third, t, w, L = frame

    def inside(p, tol=CLASH_TOL_MM):
        d = _sub(p, loc)
        a = sum(d[k] * axis[k] for k in range(3))
        b = sum(d[k] * ref[k] for k in range(3))
        c = sum(d[k] * third[k] for k in range(3))
        return (tol < a < t - tol and abs(b) < w / 2 - tol and abs(c) < L / 2 - tol)

    return inside


def _member_tester(main):
    """The member's own steel: flanges and web, less its cuts and copes."""
    from .weld_geometry import build_material_tester

    class _Solo:
        parts = [main]
        main_part = main

    return build_material_tester(_Solo())


def _worst_reach(frame, inside, samples: int) -> float:
    """How far this plate reaches into whatever ``inside`` reports as steel."""
    loc, axis, ref, third, t, w, L = frame
    worst = 0.0
    for ia in range(samples):
        fa = (ia + 0.5) / samples
        for ib in range(samples):
            fb = -0.5 + (ib + 0.5) / samples
            for ic in range(samples):
                fc = -0.5 + (ic + 0.5) / samples
                p = tuple(loc[k] + axis[k] * t * fa + ref[k] * w * fb
                          + third[k] * L * fc for k in range(3))
                if inside(p):
                    # Depth is reported as the sample spacing it cleared, which
                    # is coarse on purpose: the point is to send someone to look.
                    worst = max(worst, min(t * fa, t * (1 - fa)) + CLASH_TOL_MM)
    return worst


def reconcile_drawn_holes(project, idx, layout) -> dict:
    """Count the holes the sheet draws, then count them back out of the model.

    :func:`reconcile_features` runs from the model to the IFC. This one runs
    from the sheet to the model, and it is the half that was missing. Without it
    a shortfall and a correct reading look identical from the outside: five
    sheets were chased as four holes short each because eight circles were drawn
    against four modelled, when the plate carrying them is scheduled twice and
    every one of those sheets was complete. B46, on the same evidence, really
    had lost twenty.

    So a part's holes are counted once per instance. Drawn and not modelled is a
    hole that went missing between the sheet and the reader, and is reported.
    Modelled and not drawn is ordinary - a bolt group is drawn in one view and
    cut into every instance of the part - and is not.
    """
    drawn = sum(len(r) for r in hole_rows(idx, getattr(layout, "title_block", None)))
    modelled = sum(len(part.features.holes)
                   * max(1, len(part.instance_placements or [None]))
                   for _asm, part in project.all_parts())
    short = max(0, drawn - modelled)
    out = {"drawn_on_the_sheet": drawn, "modelled_times_instances": modelled,
           "short": short, "errors": []}
    if short:
        out["errors"].append(
            f"HOLES_DRAWN_BUT_NOT_MODELLED: the sheet draws {drawn} hole "
            f"{'circle' if drawn == 1 else 'circles'} and the model accounts for "
            f"{modelled}; {short} were read off the sheet and never placed"
        )
    return out


def reconcile_features(project, path: str | Path) -> dict:
    """Count every feature into the model, then count it back out of the file.

    Extraction is rarely where features are lost. They are lost downstream, by a
    writer gate quietly dropping anything it is not fully confident in - B22 had
    all sixteen of its holes extracted and verified, and shipped an IFC with
    none of them cut. Nothing in the intermediate data showed it.

    So the ledger is kept against the delivered artefact, not against the JSON:
    holes against openings and profile voids, end cuts against clipping results,
    welds against fasteners, part instances against elements. Anything that went
    in and did not come out is reported as an error, never passed over.
    """
    f = ifcopenshell.open(str(path))

    expected = {"holes": 0, "copes": 0, "end_cuts": 0, "corner_cuts": 0,
                "notches": 0,
                "welds": 0, "part_instances": 0}
    locatable_holes = 0
    for _asm, part in project.all_parts():
        expected["part_instances"] += len(part.instance_placements or [None])
        for h in part.features.holes:
            expected["holes"] += 1
            if h.x_mm is not None and h.y_mm is not None and h.diameter_mm:
                locatable_holes += 1
        expected["end_cuts"] += len(getattr(part.features, "end_cuts", None) or [])
        expected["copes"] += len(getattr(part.features, "cope_features", None) or [])
        expected["corner_cuts"] += len(getattr(part.features, "corner_cuts", None) or [])
        expected["notches"] += len(
            getattr(part.features, "notch_features", None) or [])
    for sheet in project.sheets:
        for asm in sheet.assemblies:
            expected["welds"] += len(asm.welds or [])

    voids = sum(len(p.InnerCurves) for p in f.by_type("IfcArbitraryProfileDefWithVoids"))
    # Copes are cut as openings too, so they have to be told apart from holes or
    # they inflate the hole count and mask a hole that really did go missing.
    cope_openings = sum(1 for o in f.by_type("IfcOpeningElement")
                        if "cope" in (o.Description or "").lower())
    found = {
        "holes": len(f.by_type("IfcOpeningElement")) - cope_openings + voids,
        "copes": cope_openings,
        "end_cuts": len(f.by_type("IfcBooleanClippingResult")),
        "notches": sum(1 for p in f.by_type("IfcPropertySet")
                       if (p.Name or "").startswith("Pset_FabricationNotch_")),
        "corner_cuts": sum(1 for p in f.by_type("IfcPropertySet")
                           if (p.Name or "").startswith("Pset_FabricationCornerCut")),
        "welds": len(f.by_type("IfcFastener")),
        "part_instances": (len(f.by_type("IfcBeam")) + len(f.by_type("IfcPlate"))
                           + len(f.by_type("IfcMember")) + len(f.by_type("IfcColumn"))),
    }

    rows, errors = [], []
    for key, want in expected.items():
        # A hole with no position cannot be cut, and is already reported as
        # unresolved elsewhere; only locatable ones are owed an appearance.
        owed = locatable_holes if key == "holes" else want
        got = found[key]
        ok = got >= owed
        rows.append({"feature": key, "recorded": want, "expected_in_file": owed,
                     "found_in_file": got, "accounted": ok})
        if not ok:
            errors.append(
                f"FEATURE_LOST_IN_WRITE: {owed - got} of {owed} {key} recorded in the "
                f"model did not reach the IFC"
            )
    return {"rows": rows, "errors": errors,
            "all_accounted": not errors}
