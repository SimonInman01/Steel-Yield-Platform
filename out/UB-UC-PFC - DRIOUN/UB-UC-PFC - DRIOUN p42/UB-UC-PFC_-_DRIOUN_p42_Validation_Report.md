# Fabrication Manufacturing View - Validation Report

Generated 2026-12-11T12:24:03+00:00

## 1. Source and document control

| Field | Value |
|---|---|
| Source file | UB-UC-PFC - DRIOUN p42.pdf |
| SHA-256 | 69672168329f36301c23c78aa1f2c3aa0bd28d5009ba491a64ecc517a458bc5d |
| File size | 50,205 bytes |
| Pages | 1 |
| Source system | UNRESOLVED |
| Producer | UNRESOLVED |
| Drawing title | UNRESOLVED |
| Drawing number | UNRESOLVED |
| Drawing revision | UNRESOLVED |
| Drawing status | UNKNOWN |
| Drawing date | UNRESOLVED |
| Drawn by | B.Z |
| Printed scale | UNRESOLVED |
| Sheet format | UNRESOLVED |
| Project | None / None |
| Geometry mode | VECTOR |
| Language | en |
| Calibrated scale | UNRESOLVED |

## 2. Extraction

- Source objects indexed: 41 text, 146 line, 6 circle, 1 image
- Views segmented: 0
- Dimensions modelled: 7

## 3. Scale calibration

- Result: **UNRESOLVED**
- Independent anchor kinds: none
- Corroborating measurements kept: 0
- Outliers rejected: 0
- Worst residual across kept anchors: 0.0 mm
- Block reason: `NO_SCALE_ANCHORS_FOUND`

The printed scale note is never used to resolve geometry. Evidence used:


## 4. Schedule reconciliation

Columns bound: `pos, profile, material, qty, length, weight`

| pos | profile | material | qty | length | weight |
|---|---|---|---|---|---|
| RB19/1 | UB310*32 | 300PLUS | 1 | 7652 | 244.83 |
|  | MATERIAL LIST FOR WORKSHOP |  |  | TOTAL | 244.83 |

- Mass check RB19/1: schedule 244.83 kg vs computed 244.86 kg (0.01% delta) -> PASS
- Mass check UNKNOWN total: schedule 244.83 kg vs computed 244.86 kg (0.01% delta) -> PASS

## 5. Geometry reconstruction

## 6. Conflicts

No semantic conflicts detected.
## 7. Release state

| Assembly | Part | Geometry status | Release state | Route | Block reasons |
|---|---|---|---|---|---|
| UNKNOWN | RB19/1 | CANDIDATE_FEATURES | BLOCKED_RFI | V-632 | DRAWING_REVISION_UNKNOWN (UB-UC-PFC - DRIOUN p42.pdf): no revision identified in the title block.<br>DRAWING_STATUS_UNKNOWN (UB-UC-PFC - DRIOUN p42.pdf): the title block status field is empty or unresolved; approval state cannot be established.<br>HOLE_FACE_SEMANTICS_UNRESOLVED<br>HOLE_UNVALIDATED:H001:NO_DIMENSION_UNDER_THE_HOLE<br>HOLE_UNVALIDATED:H002:NO_DIMENSION_UNDER_THE_HOLE<br>HOLE_UNVALIDATED:H003:NO_DIMENSION_UNDER_THE_HOLE<br>HOLE_UNVALIDATED:H004:NO_DIMENSION_UNDER_THE_HOLE<br>HOLE_UNVALIDATED:H005:NO_DIMENSION_UNDER_THE_HOLE<br>HOLE_UNVALIDATED:H006:NO_DIMENSION_UNDER_THE_HOLE<br>REVIEWER_APPROVAL_NOT_RECORDED |

### Project blockers

- DRAWING_REVISION_UNKNOWN (UB-UC-PFC - DRIOUN p42.pdf): no revision identified in the title block.
- DRAWING_STATUS_UNKNOWN (UB-UC-PFC - DRIOUN p42.pdf): the title block status field is empty or unresolved; approval state cannot be established.
- EXECUTION_CLASS_UNRESOLVED: title block states '(empty)' - a placeholder is not valid production information (EN 1090-2).
- SCALE_UNRESOLVED: no view resolved a scale from independent anchors (NO_SCALE_ANCHORS_FOUND)

### Warnings and RFI candidates

- LOOSE_PARTS_UNGROUPED: 1 standalone part(s) are written in their own right, but the title block gives no project number to group them by

## 7b. Features bound in the shape

Every hole, cope and cut lies in the steel it is cut into.

## 8. IFC validation

- Schema: **IFC2X3**
- Total entities: 171

| Entity | Count |
|---|---|
| IfcProject | 1 |
| IfcSite | 1 |
| IfcBuilding | 1 |
| IfcBuildingStorey | 1 |
| IfcElementAssembly | 0 |
| IfcBeam | 0 |
| IfcPlate | 0 |
| IfcMember | 1 |
| IfcExtrudedAreaSolid | 1 |
| IfcIShapeProfileDef | 1 |
| IfcArbitraryClosedProfileDef | 0 |
| IfcArbitraryProfileDefWithVoids | 0 |
| IfcPropertySet | 7 |
| IfcRelAggregates | 3 |
| IfcRelAssociatesMaterial | 1 |

- Structural issues: 0

## 9. Output bundle

- `IFC draft`: UB-UC-PFC_-_DRIOUN_p42_Fabrication_Manufacturing_View_Draft.ifc
- `Features JSON`: UB-UC-PFC_-_DRIOUN_p42_Fabrication_Features.json
- `Feature evidence`: UB-UC-PFC - DRIOUN p42.pdf.Fabrication_Features.json
- `Evidence JSON`: UB-UC-PFC_-_DRIOUN_p42_Evidence_and_Validation.json
- `Evidence overlay`: UB-UC-PFC_-_DRIOUN_p42_Source_Evidence_Overlay.pdf
- `NC release register`: UB-UC-PFC_-_DRIOUN_p42_NC_Release_Register.csv
- `Bill of work`: UB-UC-PFC_-_DRIOUN_p42_Bill_of_Work.csv

## 10. Declaration

This file is a **DRAWING_DERIVED_DRAFT**. It is a controlled custom exchange profile (`LogicSteel Fabrication Manufacturing View v0.1`) built from standard IFC entities and documented property sets. It is not a tested buildingSMART Reference View.

NC release: **BLOCKED** - 0 of 1 parts approved for NC. No reviewer approval is recorded by the automated pipeline.
