"""Stage 9 - geometry status and NC release gating.

Geometry status and NC release state are separate axes. A part can hold fully
validated geometry while NC stays blocked on document control. Nothing in this
module can produce APPROVED_FOR_NC: that requires a named reviewer, applied
out-of-band by ``approve_for_nc``.
"""

from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path

from .fabrication_schema import (
    Assembly,
    FabricationProject,
    GeometryStatus,
    Part,
    ReleaseState,
    Resolution,
)

PLACEHOLDER_TOKENS = {"XXX", "XX", "X", "TBA", "TBC", "N/A", "NA", "???", "-", "--"}
APPROVED_STATUS_TOKENS = {"APPROVED", "GOEDGEKEURD", "FOR CONSTRUCTION", "RELEASED", "DEFINITIEF",
                          # A US revision table's word for a sheet sent to the shop.
                          "ISSUED FOR FABRICATION"}

# Machine routing - only ever offered for geometry that is actually proven.
ROUTE_PLATE = "V-325"
ROUTE_BEAM_HOLES = "V-632"
ROUTE_COPE = "V-807"


def is_placeholder(value: str | None) -> bool:
    return value is None or value.strip().upper() in PLACEHOLDER_TOKENS or value.strip() == ""


def document_control_blockers(project: FabricationProject) -> list[str]:
    """What is not known about the document's control state.

    A reviewer's recorded answer counts as knowing it. The title block still
    reads what it reads - the answer never rewrites the sheet - but an unknown
    somebody has answered, by name and on the record, is no longer unknown, and
    leaving the blocker up would make the decision store pointless.
    """
    answered = getattr(project, "reviewer_answers", None) or {}
    out: list[str] = []
    for sheet in project.sheets:
        prov = sheet.provenance
        if "drawing_status" in answered:
            pass
        elif is_placeholder(prov.drawing_status) or prov.drawing_status.upper() == "UNKNOWN":
            out.append(
                f"DRAWING_STATUS_UNKNOWN ({prov.source_file}): the title block status field "
                "is empty or unresolved; approval state cannot be established."
            )
        elif prov.drawing_status.upper() not in APPROVED_STATUS_TOKENS:
            out.append(f"DRAWING_STATUS_NOT_APPROVED ({prov.source_file}): '{prov.drawing_status}'.")
        if is_placeholder(prov.drawing_revision) and "drawing_revision" not in answered:
            out.append(
                f"DRAWING_REVISION_UNKNOWN ({prov.source_file}): no revision identified in the title block."
            )
    return out


def grade_part(part: Part, project: FabricationProject) -> None:
    """Assign geometry status, release state and machine route from proven facts."""
    reasons: list[str] = []
    feats = part.features

    if not part.profile or not part.profile.resolved:
        reasons.append("PROFILE_NOT_RESOLVED_AGAINST_CATALOGUE")
    if part.manufacturing_length_mm is None:
        reasons.append("MANUFACTURING_LENGTH_UNRESOLVED")
    if part.local_datum_convention == "UNRESOLVED":
        reasons.append("MEMBER_DATUM_CONVENTION_UNRESOLVED")
    if part.profile_rotation_deg is None:
        reasons.append("PROFILE_ROTATION_UNRESOLVED")
    # A convention-based centring is a documented default, not an unknown, so it
    # does not block on its own; an unresolved along-member position still does.
    if part.placement_status not in ("VALIDATED",) and not part.placement_status.startswith(
        "CENTRED_BY_CONVENTION"
    ):
        reasons.append(f"PART_PLACEMENT_{part.placement_status}")

    outer = next((c for c in feats.contours if c.is_outer), None)
    if part.part_type == "PLATE":
        if outer is None:
            reasons.append("PLATE_CONTOUR_NOT_RECONSTRUCTED")
        else:
            if not outer.closed:
                reasons.append("PLATE_CONTOUR_NOT_CLOSED")
            if not outer.simple:
                reasons.append("PLATE_CONTOUR_SELF_INTERSECTING")

    unproven_holes = [h for h in feats.holes if h.validation_status != ReleaseState.VALIDATED]
    for h in unproven_holes:
        reasons.append(f"HOLE_UNVALIDATED:{h.feature_id}:{h.block_reason or h.coordinate_status}")
    if feats.holes and not any(h.face for h in feats.holes):
        reasons.append("HOLE_FACE_SEMANTICS_UNRESOLVED")

    for c in project.conflicts:
        if c.blocks_nc and part.part_mark in c.semantic_key:
            reasons.append(f"OPEN_CONFLICT:{c.conflict_id}")

    # Geometry status - what the solid actually represents.
    holes_all_validated = bool(feats.holes) and not unproven_holes
    if part.part_type == "PLATE" and outer and outer.closed and outer.simple:
        if holes_all_validated:
            part.geometry_status = GeometryStatus.VALIDATED_FEATURE_GEOMETRY
        elif feats.holes:
            part.geometry_status = GeometryStatus.CANDIDATE_FEATURES
        else:
            part.geometry_status = GeometryStatus.BASE_SOLID_ONLY
    elif part.profile and part.profile.resolved and part.manufacturing_length_mm:
        # A cope counts as feature geometry. It is traced from the contour with
        # three readings that have to agree and it cites the strokes it came
        # from, so a member carrying one is no longer a plain length of section -
        # B50 was still reported as a base solid with a 72 x 105 notch cut out of
        # each end. The machine route below has always keyed on copes; this is
        # the status catching up with it.
        proven_copes = [c for c in feats.cope_features if c.source == "DRAWING"]
        has_features = bool(feats.holes) or bool(proven_copes)
        part.geometry_status = (
            GeometryStatus.VALIDATED_FEATURE_GEOMETRY
            if has_features and not unproven_holes
            else (GeometryStatus.CANDIDATE_FEATURES if has_features
                  else GeometryStatus.BASE_SOLID_ONLY)
        )
    else:
        part.geometry_status = GeometryStatus.BASE_SOLID_ONLY

    # Machine route - a *candidate* only; never an approval.
    if part.part_type == "PLATE" and outer and outer.closed:
        part.machine_route = ROUTE_PLATE
    elif feats.copes or feats.notches or feats.mitres:
        part.machine_route = ROUTE_COPE
    elif feats.holes:
        part.machine_route = ROUTE_BEAM_HOLES
    else:
        part.machine_route = None

    doc_blockers = [b for b in project.blockers if b.startswith("DRAWING_")]
    reasons.extend(doc_blockers)
    reasons.append("REVIEWER_APPROVAL_NOT_RECORDED")

    part.nc_block_reasons = sorted(set(reasons))
    if any(r.startswith("OPEN_CONFLICT") or r.startswith("DRAWING_") for r in reasons):
        part.release_state = ReleaseState.BLOCKED_RFI
    elif len(part.nc_block_reasons) > 1:
        part.release_state = ReleaseState.REVIEW_REQUIRED
    else:
        part.release_state = ReleaseState.VALIDATED

    feats.validation_status = (
        ReleaseState.VALIDATED if holes_all_validated
        else (ReleaseState.REVIEW_REQUIRED if feats.holes else ReleaseState.EXTRACTED)
    )


def grade_assembly(asm: Assembly, project: FabricationProject) -> None:
    for part in asm.parts:
        grade_part(part, project)
    states = {p.release_state for p in asm.parts}
    if ReleaseState.BLOCKED_RFI in states:
        asm.release_state = ReleaseState.BLOCKED_RFI
    elif ReleaseState.REVIEW_REQUIRED in states:
        # An assembly whose identity, quantities and envelope reconcile is
        # VALIDATED even while individual features still need review.
        asm.release_state = (
            ReleaseState.VALIDATED
            if asm.overall_length_mm is not None and asm.quantity is not None
            else ReleaseState.REVIEW_REQUIRED
        )
    else:
        asm.release_state = ReleaseState.VALIDATED


#: Blockers this function derives from the current state. They are rebuilt on
#: every call rather than added to, so grading twice says the same thing twice -
#: which is what lets a decision be applied and the project re-graded without
#: the answered blocker surviving from the first pass.
DERIVED_BLOCKER_PREFIXES = ("DRAWING_", "OPEN_CONFLICT:")


def grade_project(project: FabricationProject) -> None:
    project.blockers = [b for b in project.blockers
                        if not b.startswith(DERIVED_BLOCKER_PREFIXES)]
    project.blockers.extend(document_control_blockers(project))
    for c in project.conflicts:
        if c.resolution in (Resolution.REQUIRES_REVIEW, Resolution.BLOCKED_RFI):
            project.blockers.append(f"OPEN_CONFLICT:{c.conflict_id}: {c.description}")
    project.blockers = sorted(set(project.blockers))
    for sheet in project.sheets:
        for asm in sheet.assemblies:
            grade_assembly(asm, project)


def approve_for_nc(part: Part, reviewer: str) -> bool:
    """Explicit, named reviewer approval. Refuses while any blocker remains."""
    remaining = [r for r in part.nc_block_reasons if r != "REVIEWER_APPROVAL_NOT_RECORDED"]
    if remaining:
        return False
    if not reviewer or not reviewer.strip():
        return False
    part.release_state = ReleaseState.APPROVED_FOR_NC
    part.nc_block_reasons = []
    part.validation_messages.append(
        f"APPROVED_FOR_NC by {reviewer} at {datetime.now(timezone.utc).isoformat(timespec='seconds')}"
    )
    return True


def write_nc_register(project: FabricationProject, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow([
            "AssemblyMark", "PartMark", "PartType", "Profile", "Material",
            "QtyPerAssembly", "QtyInProject", "Length_mm", "Mass_kg",
            "GeometryStatus", "NCReleaseState", "CandidateRoute",
            "HoleCount", "HoleDiameters", "NCBlockReason", "Reviewer",
        ])
        for asm, part in project.all_parts():
            dia = sorted({h.diameter_mm for h in part.features.holes if h.diameter_mm})
            w.writerow([
                asm.assembly_mark,
                part.part_mark,
                part.part_type,
                part.profile.designation if part.profile else "UNRESOLVED",
                part.material.grade if part.material else "UNRESOLVED",
                part.quantity_per_assembly if part.quantity_per_assembly is not None else "UNRESOLVED",
                part.quantity_in_project if part.quantity_in_project is not None else "UNRESOLVED",
                f"{part.manufacturing_length_mm:g}" if part.manufacturing_length_mm is not None else "UNRESOLVED",
                f"{part.mass_kg:g}" if part.mass_kg is not None else "UNRESOLVED",
                part.geometry_status.value,
                part.release_state.value,
                part.machine_route or "NONE",
                len(part.features.holes),
                ";".join(f"{d:g}" for d in dia) if dia else "",
                " | ".join(part.nc_block_reasons),
                "",
            ])
    return path
