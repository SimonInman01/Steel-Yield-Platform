# Fabrication Manufacturing View - Validation Report

Generated 2026-12-11T13:10:17+00:00

## 1. Source and document control

| Field | Value |
|---|---|
| Source file | 101C16 - COLUMN - Rev 0.pdf |
| SHA-256 | 409da58e0d04e984b7aa237bcda334191e7842bf586d77141498ec940fca7203 |
| File size | 70,615 bytes |
| Pages | 1 |
| Source system | Tekla Structures 2021 Service Pack 5 |
| Producer | PDFsharp 1.32.2608-h (www.pdfsharp.net) |
| Drawing title | 101C16 - COLUMN - Rev 0 |
| Drawing number | UNRESOLVED |
| Drawing revision | UNRESOLVED |
| Drawing status | UNKNOWN |
| Drawing date | 2022-01-16T18:37:51 |
| Drawn by | UNRESOLVED |
| Printed scale | UNRESOLVED |
| Sheet format | UNRESOLVED |
| Project | AMAZON ACY9 / ACY9 |
| Geometry mode | VECTOR |
| Language | en |
| Calibrated scale | UNRESOLVED |

## 2. Extraction

- Source objects indexed: 354 text, 2567 line, 12 circle, 1 image
- Views segmented: 3
  - `view_001` **A - A** (SECTION): 1108 lines, 6 circles, 129 texts
  - `view_002` **B - B** (SECTION): 955 lines, 6 circles, 64 texts
  - `view_003` **C - C** (SECTION): 315 lines, 0 circles, 25 texts
- Dimensions modelled: 126

## 3. Scale calibration

- Result: **UNRESOLVED** at `0.282804 pt/mm`
- Independent anchor kinds: PROFILE
- Corroborating measurements kept: 2
- Outliers rejected: 9
- Worst residual across kept anchors: 0.0379 mm
- Block reason: `SCALE_NOT_CORROBORATED (kinds=['PROFILE'], distinct_nominals=2); at least two independent anchor kinds are required`

- Uniform scale across views: **True**

| View | Label | Resolved | pt/mm | Anchors kept | Rejected | Worst residual (mm) | Kinds |
|---|---|---|---|---|---|---|---|
| `view_001` | A - A | False | 0.282635 | 1 | 7 | 0.0 | PROFILE |
| `view_002` | B - B | False | 0.134821 | 1 | 3 | 0.0 | PROFILE |
| `view_003` | C - C | False | 0.176675 | 1 | 2 | 0.0 | PROFILE |

The printed scale note is never used to resolve geometry. Evidence used:

  - view_001 H pair 6.75pt vs W14X120.flange
  - view_002 H pair 105.60pt vs W14X120.width

Rejected as inconsistent with the consensus:

  - view_001 H pair 104.24pt vs W14X120.depth -> 0.283038 pt/mm
  - view_001 H pair 104.58pt vs W14X120.depth -> 0.283948 pt/mm
  - view_001 H pair 105.16pt vs W14X120.width -> 0.281648 pt/mm
  - view_001 H pair 105.18pt vs W14X120.width -> 0.281699 pt/mm
  - view_001 H pair 105.93pt vs W14X120.width -> 0.283716 pt/mm
  - view_001 H pair 106.09pt vs W14X120.width -> 0.284145 pt/mm
  - view_001 H pair 4.22pt vs W14X120.web -> 0.281454 pt/mm
  - view_001 V pair 106.03pt vs W14X120.width -> 0.283976 pt/mm
  - view_002 H pair 105.96pt vs W14X120.width -> 0.283773 pt/mm

## 4. Schedule reconciliation

Columns bound: `qty, pos, weight, profile, length, material`

| qty | pos | weight | profile | length | material |
|---|---|---|---|---|---|
| 1 | 101C16 | 2045 | W14X120 | 17'-0 1/4" | A992 |
| 1 | BP2 | 204 | PL1 1/2"X20" | 2'-0" | A36 |
| 1 | p13 | 16 | PL1/2"X5 1/2" | 1'-8 1/2" | A36 |
| 2 | p20 | 103 | PL5/8"X14 1/8" | 1'-8 1/2" | A36 |
| 1 | p23 | 86 | PL1 1/4"X14 5/8" | 1'-4 1/2" | A572-GR.50 |
| 2 | p24 | 41 | PL7/8"X6 11/16" | 1'-0 5/8" | A572-GR.50 |
| 2 | p61 | 76 | PL3/8"X10" | 2'-11 7/8" | A572-GR.50 |

- Mass check 101C16: schedule 2045 kg vs computed 926.46 kg (54.70% delta) -> REVIEW

## 5. Geometry reconstruction

## 6. Conflicts

No semantic conflicts detected.
## 7. Release state

| Assembly | Part | Geometry status | Release state | Route | Block reasons |
|---|---|---|---|---|---|
| UNKNOWN | 101C16 | BASE_SOLID_ONLY | BLOCKED_RFI | - | DRAWING_REVISION_UNKNOWN (101C16 - COLUMN - Rev 0.pdf): no revision identified in the title block.<br>DRAWING_STATUS_UNKNOWN (101C16 - COLUMN - Rev 0.pdf): the title block status field is empty or unresolved; approval state cannot be established.<br>REVIEWER_APPROVAL_NOT_RECORDED |
| UNKNOWN | BP2 | BASE_SOLID_ONLY | BLOCKED_RFI | - | DRAWING_REVISION_UNKNOWN (101C16 - COLUMN - Rev 0.pdf): no revision identified in the title block.<br>DRAWING_STATUS_UNKNOWN (101C16 - COLUMN - Rev 0.pdf): the title block status field is empty or unresolved; approval state cannot be established.<br>MEMBER_DATUM_CONVENTION_UNRESOLVED<br>PART_PLACEMENT_UNRESOLVED_ALONG_MEMBER<br>PROFILE_NOT_RESOLVED_AGAINST_CATALOGUE<br>PROFILE_ROTATION_UNRESOLVED<br>REVIEWER_APPROVAL_NOT_RECORDED |
| UNKNOWN | p13 | BASE_SOLID_ONLY | BLOCKED_RFI | - | DRAWING_REVISION_UNKNOWN (101C16 - COLUMN - Rev 0.pdf): no revision identified in the title block.<br>DRAWING_STATUS_UNKNOWN (101C16 - COLUMN - Rev 0.pdf): the title block status field is empty or unresolved; approval state cannot be established.<br>MEMBER_DATUM_CONVENTION_UNRESOLVED<br>PART_PLACEMENT_UNRESOLVED_ALONG_MEMBER<br>PROFILE_NOT_RESOLVED_AGAINST_CATALOGUE<br>PROFILE_ROTATION_UNRESOLVED<br>REVIEWER_APPROVAL_NOT_RECORDED |
| UNKNOWN | p20 | BASE_SOLID_ONLY | BLOCKED_RFI | - | DRAWING_REVISION_UNKNOWN (101C16 - COLUMN - Rev 0.pdf): no revision identified in the title block.<br>DRAWING_STATUS_UNKNOWN (101C16 - COLUMN - Rev 0.pdf): the title block status field is empty or unresolved; approval state cannot be established.<br>MEMBER_DATUM_CONVENTION_UNRESOLVED<br>PART_PLACEMENT_UNRESOLVED_ALONG_MEMBER<br>PROFILE_NOT_RESOLVED_AGAINST_CATALOGUE<br>PROFILE_ROTATION_UNRESOLVED<br>REVIEWER_APPROVAL_NOT_RECORDED |
| UNKNOWN | p23 | BASE_SOLID_ONLY | BLOCKED_RFI | - | DRAWING_REVISION_UNKNOWN (101C16 - COLUMN - Rev 0.pdf): no revision identified in the title block.<br>DRAWING_STATUS_UNKNOWN (101C16 - COLUMN - Rev 0.pdf): the title block status field is empty or unresolved; approval state cannot be established.<br>MEMBER_DATUM_CONVENTION_UNRESOLVED<br>PART_PLACEMENT_UNRESOLVED_ALONG_MEMBER<br>PROFILE_NOT_RESOLVED_AGAINST_CATALOGUE<br>PROFILE_ROTATION_UNRESOLVED<br>REVIEWER_APPROVAL_NOT_RECORDED |
| UNKNOWN | p24 | BASE_SOLID_ONLY | BLOCKED_RFI | - | DRAWING_REVISION_UNKNOWN (101C16 - COLUMN - Rev 0.pdf): no revision identified in the title block.<br>DRAWING_STATUS_UNKNOWN (101C16 - COLUMN - Rev 0.pdf): the title block status field is empty or unresolved; approval state cannot be established.<br>MEMBER_DATUM_CONVENTION_UNRESOLVED<br>PART_PLACEMENT_UNRESOLVED_ALONG_MEMBER<br>PROFILE_NOT_RESOLVED_AGAINST_CATALOGUE<br>PROFILE_ROTATION_UNRESOLVED<br>REVIEWER_APPROVAL_NOT_RECORDED |
| UNKNOWN | p61 | BASE_SOLID_ONLY | BLOCKED_RFI | - | DRAWING_REVISION_UNKNOWN (101C16 - COLUMN - Rev 0.pdf): no revision identified in the title block.<br>DRAWING_STATUS_UNKNOWN (101C16 - COLUMN - Rev 0.pdf): the title block status field is empty or unresolved; approval state cannot be established.<br>MEMBER_DATUM_CONVENTION_UNRESOLVED<br>PART_PLACEMENT_UNRESOLVED_ALONG_MEMBER<br>PROFILE_NOT_RESOLVED_AGAINST_CATALOGUE<br>PROFILE_ROTATION_UNRESOLVED<br>REVIEWER_APPROVAL_NOT_RECORDED |

### Project blockers

- DRAWING_REVISION_UNKNOWN (101C16 - COLUMN - Rev 0.pdf): no revision identified in the title block.
- DRAWING_STATUS_UNKNOWN (101C16 - COLUMN - Rev 0.pdf): the title block status field is empty or unresolved; approval state cannot be established.
- EXECUTION_CLASS_UNRESOLVED: title block states '(empty)' - a placeholder is not valid production information (EN 1090-2).
- SCALE_UNRESOLVED: no view resolved a scale from independent anchors (SCALE_NOT_CORROBORATED (kinds=['PROFILE'], distinct_nominals=2); at least two independent anchor kinds are required)

### Warnings and RFI candidates

- MEMBER_FEATURES_NOT_EXTRACTED (101C16): NO_RESOLVED_SCALE
- HOLES_DRAWN_BUT_NOT_MODELLED: the sheet draws 6 hole circles and the model accounts for 0; 6 were read off the sheet and never placed

## 7b. Features bound in the shape

Every hole, cope and cut lies in the steel it is cut into.

## 8. IFC validation

- Schema: **IFC2X3**
- Total entities: 1170

| Entity | Count |
|---|---|
| IfcProject | 1 |
| IfcSite | 1 |
| IfcBuilding | 1 |
| IfcBuildingStorey | 1 |
| IfcElementAssembly | 1 |
| IfcBeam | 0 |
| IfcPlate | 0 |
| IfcMember | 10 |
| IfcExtrudedAreaSolid | 1 |
| IfcIShapeProfileDef | 1 |
| IfcArbitraryClosedProfileDef | 0 |
| IfcArbitraryProfileDefWithVoids | 0 |
| IfcPropertySet | 74 |
| IfcRelAggregates | 4 |
| IfcRelAssociatesMaterial | 10 |

- Structural issues: 9
  - IfcMember BP2-01 has no geometric representation.
  - IfcMember p13-01 has no geometric representation.
  - IfcMember p20-01 has no geometric representation.
  - IfcMember p20-02 has no geometric representation.
  - IfcMember p23-01 has no geometric representation.
  - IfcMember p24-01 has no geometric representation.
  - IfcMember p24-02 has no geometric representation.
  - IfcMember p61-01 has no geometric representation.
  - IfcMember p61-02 has no geometric representation.

## 9. Output bundle

- `IFC draft`: 101C16_-_COLUMN_-_Rev_0_Fabrication_Manufacturing_View_Draft.ifc
- `Features JSON`: 101C16_-_COLUMN_-_Rev_0_Fabrication_Features.json
- `Feature evidence`: 101C16 - COLUMN - Rev 0.pdf.Fabrication_Features.json
- `Evidence JSON`: 101C16_-_COLUMN_-_Rev_0_Evidence_and_Validation.json
- `Evidence overlay`: 101C16_-_COLUMN_-_Rev_0_Source_Evidence_Overlay.pdf
- `NC release register`: 101C16_-_COLUMN_-_Rev_0_NC_Release_Register.csv
- `Bill of work`: 101C16_-_COLUMN_-_Rev_0_Bill_of_Work.csv

## 10. Declaration

This file is a **DRAWING_DERIVED_DRAFT**. It is a controlled custom exchange profile (`LogicSteel Fabrication Manufacturing View v0.1`) built from standard IFC entities and documented property sets. It is not a tested buildingSMART Reference View.

NC release: **BLOCKED** - 0 of 7 parts approved for NC. No reviewer approval is recorded by the automated pipeline.
