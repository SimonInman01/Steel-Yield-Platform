---
name: zonal-drawing-interpreter
description: Deterministic multi-pass interpretation of structural steel engineering drawings using spatial zoning, title-block/BOM anchoring, geometry cross-verification, and machine-safe NC/IFC release gating.
---

# Zonal Engineering Drawing Interpreter

## Workflow
1. **Macro Zoning & Sheet Classification**: Separate title block, revision table, general notes, bill of materials (BOM), and orthographic/section views before reading local geometry.
2. **Authoritative Metadata & BOM Extraction**: Lock drawing number, revision, release status (`FOR APPROVAL` vs `ISSUED FOR FABRICATION`), material grades, and BOM mark/profile/length/quantity rows.
3. **View Calibration**: Resolve `pt_per_mm` (or `pt_per_in`) per view independently and account for foreshortening/break lines before measuring features.
4. **Feature & Connection Extraction**:
   - Main members: detect top and bottom flange end copes (accounting for fillet radii and matching printed cope dimensions), end bevels/mitres, web holes, and flange holes.
   - Fittings/plates: resolve 3D box placements across views, outer contours/chamfers, round holes, and slotted holes (`WIDTH` vs `LENGTH` axis).
5. **Cross-Verification & Release Gating**: Reconcile printed dimensions against drawn vector geometry; flag unverified items (`REVIEW_REQUIRED` / `BLOCKED_RFI`) and never mark unapproved sheets as `APPROVED_FOR_NC`.
