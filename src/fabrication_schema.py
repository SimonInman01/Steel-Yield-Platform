"""Stage 4 - canonical fabrication data model.

Every engineering datum carries its evidence. Nothing in this module invents a
value: if something is not proven it is ``None`` plus a block reason, never 0.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field


# --------------------------------------------------------------------------
# Controlled vocabularies
# --------------------------------------------------------------------------

class GeometryStatus(str, Enum):
    BASE_SOLID_ONLY = "BASE_SOLID_ONLY"
    CANDIDATE_FEATURES = "CANDIDATE_FEATURES"
    VALIDATED_FEATURE_GEOMETRY = "VALIDATED_FEATURE_GEOMETRY"
    FINAL_MANUFACTURING_GEOMETRY = "FINAL_MANUFACTURING_GEOMETRY"


class ReleaseState(str, Enum):
    EXTRACTED = "EXTRACTED"
    VALIDATED = "VALIDATED"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    BLOCKED_RFI = "BLOCKED_RFI"
    APPROVED_FOR_NC = "APPROVED_FOR_NC"
    SUPERSEDED = "SUPERSEDED"


class DimensionStatus(str, Enum):
    CONTROLLING = "CONTROLLING"
    REFERENCE = "REFERENCE"
    DERIVED = "DERIVED"
    NOMINAL = "NOMINAL"
    LIMIT = "LIMIT"
    STOCK = "STOCK"
    PROCESS = "PROCESS"
    UNKNOWN = "UNKNOWN"


class Resolution(str, Enum):
    PASS = "PASS"
    RESOLVED_BY_RULE = "RESOLVED_BY_RULE"
    # A named person answered it. Distinct from RESOLVED_BY_RULE on purpose: a
    # rule can be re-derived from the sheet, a decision cannot, so anything
    # released on one has to carry who signed for it.
    RESOLVED_BY_REVIEWER = "RESOLVED_BY_REVIEWER"
    REQUIRES_REVIEW = "REQUIRES_REVIEW"
    BLOCKED_RFI = "BLOCKED_RFI"
    SUPERSEDED = "SUPERSEDED"


class GeometryMode(str, Enum):
    VECTOR = "VECTOR"
    RASTER = "RASTER"
    MIXED = "MIXED"


# Authority hierarchy (lower rank == higher authority). Stage 6.
AUTHORITY_RANK = {
    "APPROVED_REVISION": 1,
    "PART_DETAIL_EXPLICIT": 2,
    "LOCAL_DETAIL_EXPLICIT": 3,
    "SCHEDULE": 4,
    "GENERAL_NOTE": 5,
    "APPROVED_3D_MODEL": 6,
    "DERIVED_CHAIN": 7,
    "VECTOR_GEOMETRY": 8,
    "DRAWING_SCALE": 9,
    "OCR_INFERENCE": 10,
}


# --------------------------------------------------------------------------
# Evidence
# --------------------------------------------------------------------------

class SourceEvidence(BaseModel):
    """Links one datum back to the PDF objects that prove it.

    ``ink`` is where on the page that proof is drawn, in PDF points as
    ``(x0, y0, x1, y1)``. A reviewer cannot point at a dimension tick on an IFC
    because the tick is not in one - it is on the sheet - so a model that says
    only *what* a value is cannot support being taught *how* it was read. This
    is the coordinate that lets a feature in the model and the ink that proves
    it be shown side by side and selected together.

    Left as ``None`` where the datum came from somewhere other than a place on
    the page - a catalogue lookup, a sheet-wide note applied everywhere.
    """

    source_object_ids: list[str] = Field(default_factory=list)
    page: int = 1
    extraction_method: Literal[
        "NATIVE_TEXT", "NATIVE_VECTOR", "SCHEDULE_TABLE", "DERIVED", "OCR", "CATALOGUE"
    ] = "NATIVE_TEXT"
    raw_value: str | None = None
    confidence: float = 1.0
    note: str | None = None
    ink: tuple[float, float, float, float] | None = None


class Provenance(BaseModel):
    source_file: str
    source_path: str
    sha256: str
    file_size: int
    page_count: int
    page: int = 1
    source_system: str | None = None
    producer: str | None = None
    drawing_title: str | None = None
    drawing_number: str | None = None
    drawing_revision: str | None = None
    drawing_status: str = "UNKNOWN"
    drawing_date: str | None = None
    project_name: str | None = None
    project_number: str | None = None
    drawn_by: str | None = None
    sheet_format: str | None = None
    drawing_scale: str | None = None
    source_status: str = "ORIGINAL_PDF"
    geometry_mode: GeometryMode = GeometryMode.VECTOR
    language: str | None = None
    units: str = "mm"


# --------------------------------------------------------------------------
# Dimensions (Stage 5)
# --------------------------------------------------------------------------

class Dimension(BaseModel):
    dimension_id: str
    value_mm: float
    kind: Literal["linear", "diameter", "radius", "angle", "ordinate", "count"] = "linear"
    status: DimensionStatus = DimensionStatus.UNKNOWN
    measurement_basis: str | None = None
    start_reference: str | None = None
    end_reference: str | None = None
    view_id: str | None = None
    authority: str = "PART_DETAIL_EXPLICIT"
    authority_rank: int = 2
    confidence: float = 1.0
    evidence: SourceEvidence = Field(default_factory=SourceEvidence)


class Conflict(BaseModel):
    conflict_id: str
    semantic_key: str
    description: str
    candidates: list[dict[str, Any]] = Field(default_factory=list)
    resolution: Resolution = Resolution.REQUIRES_REVIEW
    resolved_value: float | str | None = None
    rule_applied: str | None = None
    reviewer: str | None = None
    timestamp: str | None = None
    blocks_nc: bool = True


# --------------------------------------------------------------------------
# Manufacturing features (Stage 7)
# --------------------------------------------------------------------------

class Hole(BaseModel):
    feature_id: str
    kind: Literal["ROUND", "SLOT", "COUNTERSUNK", "UNKNOWN"] = "ROUND"
    diameter_mm: float | None = None
    # A slot's travel: centre to centre of its two end arcs, so the overall
    # length is diameter_mm + slot_length_mm. One meaning everywhere - the
    # reader that stored the overall length here and the writer that took it as
    # travel made a 22 x 52 slot 74 mm long.
    slot_length_mm: float | None = None
    # Which way a slot runs in the part's own frame: "LENGTH" along the part,
    # "WIDTH" across it. A slot is cut oversize in one direction so the steel
    # can move that way on site, so the direction cannot be left to a default.
    slot_axis: str | None = None
    # Plate/member local coordinates. None == not proven.
    x_mm: float | None = None
    y_mm: float | None = None
    face: str | None = None  # e.g. "v" web, "o" top flange (DSTV faces)
    datum: str | None = None
    coordinate_status: str = "PENDING_VECTOR_DIMENSION_ASSOCIATION"
    # Page x of the source circle, kept so a printed ordinate label can be matched
    # to this hole without re-deriving it from a scale.
    evidence_cx: float | None = None
    validation_status: ReleaseState = ReleaseState.EXTRACTED
    block_reason: str | None = None
    evidence: SourceEvidence = Field(default_factory=SourceEvidence)


class Contour(BaseModel):
    """Ordered closed loop in part-local mm."""

    contour_id: str
    points: list[tuple[float, float]] = Field(default_factory=list)
    is_outer: bool = True
    closed: bool = False
    simple: bool = False
    area_mm2: float | None = None
    status: str = "UNKNOWN"
    evidence: SourceEvidence = Field(default_factory=SourceEvidence)


class Weld(BaseModel):
    """A weld joining parts of an assembly.

    Drawing notes give the default throat ("a=4 unless otherwise stated") and
    weld symbols give local exceptions; a model export gives each weld
    individually. ``source`` records which of those this came from.
    """

    weld_id: str
    weld_type: str = "UNKNOWN"
    throat_a_mm: float | None = None
    leg_z_mm: float | None = None
    length_mm: float | None = None
    intermittent: bool = False
    staggered: bool = False
    pitch_mm: float | None = None
    count: int | None = None
    xyz: tuple[float, float, float] | None = None
    # Direction the weld run follows, in assembly-local axes. With the leg and
    # length this is enough to draw the fillet's triangular section swept along
    # the joint, rather than showing the weld as a bare point.
    direction: tuple[float, float, float] | None = None
    # One of the two faces the fillet's legs lie along; with `direction` this
    # fixes the triangle into the joint corner rather than an arbitrary quadrant.
    leg_axis: tuple[float, float, float] | None = None
    leg_axis2: tuple[float, float, float] | None = None
    # Exact weld solid from an authoritative model, in assembly-local mm.
    brep_faces: list[list[tuple[float, float, float]]] | None = None
    # Measured share of the fillet lying inside a part; 0 means it sits cleanly
    # on the joint, which is what an assembly view should show.
    penetration_fraction: float | None = None
    # FILLET sits in a re-entrant corner; FLUSH_BEAD is laid over a joint line
    # where the two surfaces are flush and there is no corner to fill.
    profile_kind: str = "FILLET"
    # Whether the fillet actually lands on both parts. Zero penetration on its
    # own does not prove this - a weld floating clear of the steel also scores 0.
    in_contact: bool | None = None
    standard: str | None = None
    source: Literal["DRAWING_NOTE", "DRAWING_SYMBOL", "TEKLA_MODEL", "UNKNOWN"] = "UNKNOWN"
    validation_status: ReleaseState = ReleaseState.EXTRACTED
    # Why this weld is not simply a fillet of the stated size - a joint too far
    # off square for one, or a fill past the reinforcement the standard allows.
    block_reason: str | None = None
    evidence: SourceEvidence = Field(default_factory=SourceEvidence)


class EndCut(BaseModel):
    """A non-square end on a rolled member, as a plane.

    ``normal`` points out of the member and ``x_at_centre`` is where the plane
    crosses the member axis, so the cut is fully defined without reference to
    which end it is. ``angle_deg`` is measured off square: 0 is a saw cut.
    """

    end: Literal["START", "FINISH"]
    normal: tuple[float, float, float]
    x_at_centre: float
    angle_deg: float
    source: str = "DRAWING"
    evidence: SourceEvidence = Field(default_factory=SourceEvidence)


class Cope(BaseModel):
    """A relief cut into a flange at one end of a member.

    ``length_mm`` runs along the member from that end and ``depth_mm`` in from
    the flange face, which is how a detailer dimensions it and how a saw-and-cope
    line is programmed. The flange it bites into is named rather than implied,
    because a beam framing into a girder is commonly coped top only, bottom only
    or both, and the three are not interchangeable.
    """

    end: Literal["START", "FINISH"]
    flange: Literal["TOP", "BOTTOM"]
    length_mm: float
    depth_mm: float
    radius_mm: float | None = None
    source: str = "DRAWING"
    evidence: SourceEvidence = Field(default_factory=SourceEvidence)


class CornerCut(BaseModel):
    """A corner clipped off the end of a part.

    Dimensioned on the drawing the way it is cut: ``along_mm`` runs along the
    member from that end and ``across_mm`` in from the edge, so a 50 x 50 clip
    reads as 50 and 50 whichever corner it is on.

    ``corner`` names the edge it bites into. An angle has a heel and a toe and
    the two are not interchangeable - a clip on the heel of one leg and on the
    toe of the other are different parts - so the drawing's own distinction is
    kept rather than being reduced to a count. ``face`` says which leg or face
    carries it, because an angle is detailed once per leg and each leg has its
    own ends: mark 560 is clipped 20 x 20 on the drilled leg and 50 x 50 on the
    other.
    """

    end: Literal["START", "FINISH"]
    corner: Literal["HEEL", "TOE", "TOP", "BOTTOM"]
    along_mm: float
    across_mm: float
    #: How the corner is relieved. A chamfer is sawn or sheared; a radius is
    #: cut on a profile machine or routed. They are different operations and a
    #: part detailed with one and modelled with the other is made wrong, so
    #: the distinction is carried rather than reduced to a setback. SP6 is the
    #: worked example: two 15 mm radii, printed "R 15" beside each.
    kind: Literal["CHAMFER", "RADIUS"] = "CHAMFER"
    #: Set only for a RADIUS, in millimetres.
    radius_mm: float | None = None
    face: str | None = None
    source: str = "DRAWING"
    evidence: SourceEvidence = Field(default_factory=SourceEvidence)


class Notch(BaseModel):
    """A bite taken out of an edge, with the material either side left intact.

    Not a corner cut. A corner relief leaves one edge and arrives at the
    adjacent one; a notch leaves an edge and returns to the *same* edge, which
    is a different operation - the machine drives in, runs along and drives
    out. F4083 is the worked example: a 103.20 x 38.73 bite out of the top
    edge of a 262.20 x 146 plate, starting 79.50 along.

    Everything is measured along the edge that is bitten, so ``start_mm`` and
    ``length_mm`` run along the part on a top or bottom edge and across the
    width on an end. ``depth_mm`` is always into the material.
    """

    edge: Literal["TOP", "BOTTOM", "HEEL", "TOE", "START", "FINISH"]
    start_mm: float
    length_mm: float
    depth_mm: float
    #: A fillet at the internal corners, where the drawing gives one.
    radius_mm: float | None = None
    face: str | None = None
    source: str = "DRAWING"
    evidence: SourceEvidence = Field(default_factory=SourceEvidence)


class Bend(BaseModel):
    """A fold: the plate stops lying in one plane and carries on at an angle.

    Not a cut. Nothing is removed - the blank is the full developed length
    and the forming happens after it leaves the cutting machine, which is why
    a bent plate that reaches a machine described as flat is cut to the right
    size and folded nowhere.

    ``at_mm`` is measured along the plate from its start, to the fold.
    ``angle_deg`` is how far the material turns through there, so a flat
    plate has no bend at all rather than one of zero degrees.

    ``developed_mm`` is the length before forming - the legs added up - and
    it is the figure a blank is cut to. The schedule states it, and this is
    read independently so the two can be compared.
    """

    bend_id: str
    at_mm: float
    angle_deg: float
    #: Which way the material turns, where the drawing shows it.
    direction: Literal["UP", "DOWN", "UNKNOWN"] = "UNKNOWN"
    #: Which of the plate's two sides the developed length runs along, so
    #: the fold line can be placed. A bend measured along the wrong side is
    #: drawn square to where it belongs.
    along: Literal["LENGTH", "WIDTH", "UNKNOWN"] = "UNKNOWN"
    #: The legs either side, in order along the plate.
    leg_mm: list[float] = Field(default_factory=list)
    inside_radius_mm: float | None = None
    developed_mm: float | None = None
    face: str | None = None
    source: str = "DRAWING"
    evidence: SourceEvidence = Field(default_factory=SourceEvidence)


def corner_cut_id(part_mark: str, cut: CornerCut, n: int) -> str:
    """A stable handle for one clip on one part.

    A cut carries no id in the model: it is identified by where it is, not by
    a name. The editor needs one anyway - selection needs a handle, and a
    correction made today has to find the same cut on a fresh read tomorrow.

    Formed here, in one place, because two places forming it is how a
    correction silently stops matching: the reviewer removes a cut, the id no
    longer resolves, and the answer is quietly ignored rather than failing.
    ``n`` is the cut's position among the part's cuts, counting from 1, so the
    id survives two identical clips on different legs.
    """
    return f"{part_mark}-CUT-{cut.end}-{cut.corner}-{n}"


class ManufacturingFeatures(BaseModel):
    holes: list[Hole] = Field(default_factory=list)
    contours: list[Contour] = Field(default_factory=list)
    end_cuts: list[EndCut] = Field(default_factory=list)
    cope_features: list[Cope] = Field(default_factory=list)
    corner_cuts: list[CornerCut] = Field(default_factory=list)
    notch_features: list[Notch] = Field(default_factory=list)
    bend_features: list[Bend] = Field(default_factory=list)
    copes: int = 0
    notches: int = 0
    bends: int = 0
    mitres: int = 0
    scribes: int = 0
    weld_instruction: str | None = None
    validation_status: ReleaseState = ReleaseState.EXTRACTED

    @property
    def round_hole_count(self) -> int:
        return sum(1 for h in self.holes if h.kind == "ROUND")

    @property
    def slot_count(self) -> int:
        return sum(1 for h in self.holes if h.kind == "SLOT")


# --------------------------------------------------------------------------
# Profile / material
# --------------------------------------------------------------------------

class ProfileDef(BaseModel):
    designation: str
    raw_text: str | None = None
    catalogue_id: str | None = None
    family: str | None = None          # IPE / HEA / PLT / RHS ...
    ifc_profile_class: str | None = None
    #: DSTV/NC1 profile code - B plate, I, U, RO round tube, M hollow, RU round
    #: bar. What a machine reads, so it is the backbone of the family rather
    #: than whatever designation a drawing happens to print.
    dstv_code: str | None = None
    resolved: bool = False
    depth_mm: float | None = None
    width_mm: float | None = None
    web_thickness_mm: float | None = None
    flange_thickness_mm: float | None = None
    fillet_radius_mm: float | None = None
    thickness_mm: float | None = None  # plates
    mass_per_m: float | None = None
    block_reason: str | None = None
    evidence: SourceEvidence = Field(default_factory=SourceEvidence)


class MaterialDef(BaseModel):
    grade: str
    raw_text: str | None = None
    standard: str | None = None
    density_kg_m3: float = 7850.0
    resolved: bool = False
    evidence: SourceEvidence = Field(default_factory=SourceEvidence)


# --------------------------------------------------------------------------
# Parts / assemblies
# --------------------------------------------------------------------------

class Part(BaseModel):
    part_mark: str
    assembly_mark: str
    #: The mark of the sub-assembly this piece belongs to, where the sheet
    #: builds one piece out of several. Poz 576 on ELTEL 00007662 is made of
    #: plates 1556 and 1558; without this the three arrive as siblings and a
    #: shop is told to make a plate that is really part of something else.
    parent_mark: str | None = None
    #: What the issuer's own marking convention calls this mark - "ASSEMBLY",
    #: "PART", or None where the piece carries no mark and is known only by
    #: its section. Carried rather than inferred downstream: a viewer guessing
    #: from the digits would contradict the convention the reader validated.
    mark_kind: str | None = None
    part_type: Literal["MAIN_MEMBER", "PLATE", "SECONDARY_MEMBER", "UNKNOWN"] = "UNKNOWN"
    ifc_class: str = "IfcBuildingElementPart"

    profile: ProfileDef | None = None
    material: MaterialDef | None = None

    quantity_per_assembly: int | None = None
    quantity_in_project: int | None = None

    manufacturing_length_mm: float | None = None
    width_mm: float | None = None
    height_mm: float | None = None
    thickness_mm: float | None = None
    mass_kg: float | None = None
    mass_kg_computed: float | None = None

    # Assembly-local placement of the part origin, in mm. None == not proven.
    placement_xyz: tuple[float, float, float] | None = None
    placement_status: str = "UNRESOLVED"
    # One entry per physical instance of this schedule row, in assembly-local mm.
    instance_placements: list[tuple[float, float, float]] = Field(default_factory=list)
    instance_labels: list[str] = Field(default_factory=list)
    instance_notes: list[str] = Field(default_factory=list)
    # Per-instance local frame as (axis, ref_direction), i.e. where the part's
    # thickness and width point. A plate is not always an end plate: the same
    # mark can sit flat against a web in one place and square across the member
    # in another, and a single assumed orientation gets one of them wrong.
    instance_axes: list[tuple[tuple[float, float, float], tuple[float, float, float]]] = Field(
        default_factory=list
    )

    local_datum_convention: str = "UNRESOLVED"
    profile_rotation_deg: float | None = None
    # End-plate fit against the member section. A fitted end plate is set down
    # from the section depth to leave a weld land at each flange tip; an extended
    # end plate deliberately projects past it for a moment connection.
    end_plate_class: str | None = None
    weld_land_top_mm: float | None = None
    weld_land_bottom_mm: float | None = None

    # How the plate's corner is relieved where it meets the root of the section.
    # A stiffener is never cut square into the fillet: it is either mitred off at
    # 45 degrees, notched with a routed radius, or fitted around the root radius
    # itself - and the weld stops at whichever it is, so the treatment is carried
    # rather than assumed. MITRE and RADIUS take their size from the sheet;
    # ROOT_RADIUS falls back to the section's own fillet.
    corner_relief: Literal["MITRE", "RADIUS", "ROOT_RADIUS", "NONE"] | None = None
    corner_relief_mm: float | None = None

    end1_condition: str = "UNKNOWN"
    end2_condition: str = "UNKNOWN"

    features: ManufacturingFeatures = Field(default_factory=ManufacturingFeatures)

    geometry_status: GeometryStatus = GeometryStatus.BASE_SOLID_ONLY
    release_state: ReleaseState = ReleaseState.EXTRACTED
    nc_block_reasons: list[str] = Field(default_factory=list)
    machine_route: str | None = None

    evidence: SourceEvidence = Field(default_factory=SourceEvidence)
    validation_messages: list[str] = Field(default_factory=list)


class Assembly(BaseModel):
    assembly_mark: str
    welds: list[Weld] = Field(default_factory=list)
    quantity: int | None = None
    overall_length_mm: float | None = None
    total_mass_kg: float | None = None
    total_mass_kg_computed: float | None = None
    finish: str | None = None
    parts: list[Part] = Field(default_factory=list)
    release_state: ReleaseState = ReleaseState.EXTRACTED
    validation_messages: list[str] = Field(default_factory=list)
    evidence: SourceEvidence = Field(default_factory=SourceEvidence)

    @property
    def main_part(self) -> Part | None:
        """The piece the rest of the assembly is fitted to.

        Asked in order of how directly the sheet says it:

        1. a row typed ``MAIN_MEMBER`` - the schedule said so outright
        2. the row carrying the assembly's own mark
        3. the row the assembly's length is built on
        4. the longest row

        Three and four are the same fact seen with and without the envelope
        to check it against: **a fitting cannot be longer than the thing it
        is fitted to.** A cleat, a cap, a gusset or a base plate spans part
        of the assembly; the main piece spans all of it, less whatever sits
        on its ends. So the longest row is the only one that *can* be the
        main piece, and where the overall length is printed the residue says
        whether that reading holds.

        Falling through to whichever row the schedule happened to list first
        made a 110 mm plate the main part of SP8, a 295 mm assembly, and the
        length reconciliation was then asked to explain 185 mm of nothing.
        It did it again on every KOLOM column in VS21-0097: a 500 mm base
        plate was called the main piece of an 11,690 mm column, and with the
        datum on the wrong part not one fitting could be placed.

        Ties are not broken by length, because there is nothing to break
        them with - two rows of equal length are equally able to span the
        assembly. A member is preferred to a plate there, and only then does
        the schedule's own order decide.
        """
        for p in self.parts:
            if p.part_type == "MAIN_MEMBER":
                return p
        # An assembly can be built from plates alone, and a plate is typed as a
        # plate whatever else it is - so none of its rows is a MAIN_MEMBER. The
        # part carrying the assembly's own mark is still its main part.
        mark = (self.assembly_mark or "").strip().upper()
        if mark:
            for p in self.parts:
                if (p.part_mark or "").strip().upper() == mark:
                    return p
        return self._longest_part() or (self.parts[0] if self.parts else None)

    #: How far a part may overrun the printed envelope and still be read as
    #: the piece inside it. The sheets print to the millimetre and the
    #: envelope carries its own rounding, so this is the printing, not a
    #: tolerance on the steel.
    _ENVELOPE_SLACK_MM = 2.0

    def _longest_part(self) -> Part | None:
        """The longest row, where one row is longer than all the others.

        Rows with no length say nothing and are passed over - a part the
        reader could not measure is not evidence about the envelope. Where
        the overall length is printed, a row longer than the envelope cannot
        be the piece inside it and is passed over too: that is a misread
        length, and letting it win would move the datum onto the misread.
        """
        envelope = self.overall_length_mm
        best: Part | None = None
        best_len = -1.0
        tied = False
        for p in self.parts:
            length = p.manufacturing_length_mm
            if length is None:
                continue
            length = float(length)
            if envelope is not None and length > float(envelope) + self._ENVELOPE_SLACK_MM:
                continue
            if length > best_len:
                best, best_len, tied = p, length, False
            elif length == best_len:
                tied = True
        if best is None or best_len <= 0.0:
            return None
        if not tied:
            return best
        # Equal longest rows: nothing in the lengths decides, so prefer a
        # member over a plate and leave the rest to the schedule's order.
        for p in self.parts:
            if (p.manufacturing_length_mm is not None
                    and float(p.manufacturing_length_mm) == best_len
                    and p.part_type in ("MAIN_MEMBER", "SECONDARY_MEMBER")):
                return p
        return best


class DrawingSheet(BaseModel):
    sheet_id: str
    provenance: Provenance
    views: list[dict[str, Any]] = Field(default_factory=list)
    general_notes: list[str] = Field(default_factory=list)
    scale_pt_per_mm: float | None = None
    scale_evidence: list[str] = Field(default_factory=list)
    assemblies: list[Assembly] = Field(default_factory=list)


class FabricationProject(BaseModel):
    project_name: str | None = None
    project_number: str | None = None
    client: str | None = None
    exchange_view: str = "LogicSteel Fabrication Manufacturing View v0.1"
    ifc_schema: str = "IFC2X3"
    source_status: str = "DRAWING_DERIVED_DRAFT"
    coordinate_system: str = "Local fabrication coordinates in millimetres"
    nc_generation_policy: str = "Released NC only from APPROVED_FOR_NC features"
    sheets: list[DrawingSheet] = Field(default_factory=list)
    dimensions: list[Dimension] = Field(default_factory=list)
    conflicts: list[Conflict] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    blockers: list[str] = Field(default_factory=list)
    #: Title-block unknowns a reviewer has answered: {field: {value, by, utc,
    #: decision, sheet_still_says}}. The sheet's own value is never overwritten.
    reviewer_answers: dict[str, Any] = Field(default_factory=dict)
    #: Words on the sheet nobody recognised, in the shape a reviewer can answer
    #: them: {"key": "column:Ilosc", "asks": ..., "options": [...]}.
    notation_questions: list[dict[str, Any]] = Field(default_factory=list)

    def all_parts(self) -> list[tuple[Assembly, Part]]:
        out: list[tuple[Assembly, Part]] = []
        for sheet in self.sheets:
            for asm in sheet.assemblies:
                for part in asm.parts:
                    out.append((asm, part))
        return out
