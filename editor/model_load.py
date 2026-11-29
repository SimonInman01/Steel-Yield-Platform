"""Load a part model back out of what the reader wrote.

The fabricator's first requirement is "Load IFC". In practice a part needs two
files: the IFC carries the shape and the identity, and the feature-evidence
sidecar beside it carries each hole's own station, gauge and - the thing the
IFC has no place for - the box on the drawing it was read from. The IFC names
that sidecar in ``Pset_DrawingEvidence.EvidenceJSONURI``, so loading one finds
the other.

A part is loaded whether or not the reader was happy with it. The ones it
refused are the ones needing work, and a loader that quietly skipped them would
hide exactly the parts this tool exists for.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Hole:
    feature_id: str
    diameter_mm: float | None
    x_mm: float | None
    y_mm: float | None
    face: str
    coordinate_status: str | None = None
    #: The reader's own statement of which edge this gauge is measured from.
    #: The view needs it to know which way across the face the value runs.
    datum: str | None = None
    raw_value: str | None = None
    ink: tuple[float, float, float, float] | None = None
    #: ROUND or SLOT, and how far a slot travels. Appended rather than
    #: slotted in beside the diameter: these are built positionally in
    #: places, and inserting a field in the middle silently moved every
    #: argument after it along by one.
    kind: str = "ROUND"
    slot_length_mm: float | None = None


@dataclass
class CornerCut:
    """A corner clipped off one end of a part.

    ``along_mm`` runs along the part from that end and ``across_mm`` in from
    the edge, which is how the drawing dimensions it - so a 50 x 50 clip reads
    as 50 and 50 whichever corner it sits on.

    ``face`` is the reader's own word for the view it was read from
    ("DRILLED_LEG", "SECOND_LEG"), not a DSTV code. The editor keeps that word
    and maps it to a view only for drawing, because an angle is detailed once
    per leg and which DSTV face the second leg is was never read.
    """

    cut_id: str
    end: str                 # START | FINISH
    corner: str              # HEEL | TOE | TOP | BOTTOM
    along_mm: float
    across_mm: float
    #: CHAMFER (a straight clip) or RADIUS (an arc tangent to both edges).
    kind: str = "CHAMFER"
    radius_mm: float | None = None
    face: str | None = None
    source: str = "DRAWING"
    raw_value: str | None = None
    note: str | None = None
    ink: tuple[float, float, float, float] | None = None

    @property
    def label(self) -> str:
        """What a fabricator would call it, in one line."""
        leg = (self.face or "").replace("_", " ").lower()
        where = f"{self.end.lower()} {self.corner.lower()}"
        size = (f"R{self.radius_mm:g}" if self.kind == "RADIUS" and self.radius_mm
                else f"{self.along_mm:g} x {self.across_mm:g}")
        return f"{size} on the {where}" + (f", {leg}" if leg else "")


@dataclass
class EndCut:
    """A non-square end on a member, as the plane that makes it.

    ``angle_deg`` is measured off square - 0 is a saw cut - and on C1 it is
    read twice over, from the end ordinates and from the printed callout, and
    the two agree to 0.118 degrees. ``direction_read`` says whether which
    flange carries the long side was ever established. On a drawing-derived
    cut it was not: the reader builds the plane's normal with a fixed sign, so
    the side it rakes towards is a convention, not a measurement. The editor
    draws it and says so rather than letting a convention pass for a reading.
    """

    cut_id: str
    end: str                 # START | FINISH
    angle_deg: float
    x_at_centre: float
    normal: tuple[float, float, float] = (1.0, 0.0, 0.0)
    source: str = "DRAWING"
    direction_read: bool = False
    raw_value: str | None = None
    note: str | None = None
    ink: tuple[float, float, float, float] | None = None

    @property
    def rake_mm(self) -> float:
        """How far the end travels across the section, in millimetres.

        Taken from the plane rather than from the angle and the depth, so it
        stays right if the two ever disagree.
        """
        import math

        return abs(math.tan(math.radians(self.angle_deg)))

    @property
    def long_side_is_first(self) -> bool:
        """Whether the long side is at the ``y = 0`` edge of the drawn face.

        True when the plane leans so that the member reaches furthest at the
        edge the view draws first. Which physical flange that is was not read -
        see ``direction_read``.
        """
        return (self.normal[2] or 0.0) <= 0.0

    @property
    def label(self) -> str:
        return (f"{self.end.lower()} end raked {self.angle_deg:g}° off square"
                + ("" if self.direction_read else ", direction not read"))


@dataclass
class Notch:
    """A bite out of an edge, with full-width material either side of it.

    Not a corner cut: a corner relief leaves one edge and arrives at the
    adjacent one, a notch leaves an edge and comes back to it. On a member
    that is the web cut back against the flange so the beam fits past another.
    Everything is measured along the edge that is bitten.
    """

    notch_id: str
    edge: str
    start_mm: float
    length_mm: float
    depth_mm: float
    radius_mm: float | None = None
    face: str | None = None
    source: str = "DRAWING"
    raw_value: str | None = None
    note: str | None = None
    ink: tuple[float, float, float, float] | None = None

    @property
    def label(self) -> str:
        size = f"{self.length_mm:g} x {self.depth_mm:g}"
        return f"{size} notch in the {self.edge.lower()} edge at {self.start_mm:g}"


@dataclass
class Bend:
    """A fold. Nothing is cut here - the blank is the full developed length
    and the plate is formed after it leaves the cutting machine."""

    bend_id: str
    at_mm: float
    angle_deg: float
    along: str = "UNKNOWN"
    leg_mm: list = field(default_factory=list)
    developed_mm: float | None = None
    evidence: str | None = None

    @property
    def label(self) -> str:
        return (f"{self.angle_deg:g}° fold at {self.at_mm:g} along the "
                f"{self.along.lower()}")


@dataclass
class Part:
    part_mark: str
    assembly_mark: str
    parent_mark: str | None
    part_type: str
    designation: str | None
    length_mm: float | None
    thickness_mm: float | None
    width_mm: float | None
    quantity: int
    #: What the issuer's own convention calls this mark - "ASSEMBLY", "PART",
    #: or None where the piece carries no mark. From the reader, which
    #: validated that convention against the sheet.
    mark_kind: str | None = None
    profile_width_mm: float | None = None
    profile_depth_mm: float | None = None
    profile_family: str | None = None
    #: The grade as the sheet states it, confirmed against EN 10025-2 rather
    #: than taken on trust - see src/materials.py.
    grade: str | None = None
    web_thickness_mm: float | None = None
    flange_thickness_mm: float | None = None
    fillet_radius_mm: float | None = None
    holes: list[Hole] = field(default_factory=list)
    corner_cuts: list[CornerCut] = field(default_factory=list)
    end_cuts: list[EndCut] = field(default_factory=list)
    notches: list[Notch] = field(default_factory=list)
    bends: list[Bend] = field(default_factory=list)
    contours: list[dict] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)
    ink: tuple[float, float, float, float] | None = None

    @property
    def has_own_mark(self) -> bool:
        """Whether the sheet gives this piece a mark, or only a section.

        On these drawings the angles carry no piece mark at all - they are
        identified by the assembly they are, and the reader falls back to the
        section. Showing that fallback in the place a mark goes reads as a
        mark, which is why a fabricator looking at the viewer said there were
        no mark identifiers: what was there was a designation wearing a mark's
        clothes.
        """
        return self.part_mark != (self.designation or "")

    @property
    def kind(self) -> str:
        """What this mark is, in the issuer's own terms.

        Taken from the reader, which validated the convention against the
        sheet. Inferring it here from the digit count would let the viewer
        contradict the thing that was checked - 577 is three digits and this
        issuer calls that an assembly, whatever it looks like on its own.
        """
        if self.mark_kind:
            return self.mark_kind.lower()
        return "piece" if self.has_own_mark else "unmarked"

    @property
    def identity(self) -> str:
        """What to call this piece, in the order the shop would say it."""
        if self.has_own_mark:
            return self.part_mark
        return self.assembly_mark or self.part_mark

    @property
    def faces(self) -> list[str]:
        """Which face views to draw.

        Three for an angle, four for an I or a channel - the fabricator was
        explicit. A plate is one view: it has a front and nothing else worth
        laying out flat.
        """
        if self.part_type == "PLATE":
            return ["v"]
        if (self.profile_family or "").upper() == "L":
            return ["v", "o", "u"]
        return ["v", "o", "u", "h"]

    #: Messages that record something settled rather than something open.
    #: Kept as a rule rather than a list, because the list kept growing and
    #: every addition missed put an answered question back in front of the
    #: reviewer - 578 was asked again the moment it had been answered.
    SETTLED_PREFIXES = ("PLATE_READ_FROM_ITS_DETAIL",
                        "ASSEMBLY_MARK_FROM_ITS_BALLOON",
                        "NO_HOLES_DRAWN",
                        "OUTLINE_FROM_A_REGION_A_REVIEWER_POINTED_AT",
                        "HOLE_MOVED_BY_REVIEWER",
                        "HOLE_ADDED_BY_REVIEWER",
                        "MATERIAL_SET_BY_REVIEWER",
                        "THICKNESS_SET_BY_REVIEWER",
                        "CORNER_CUT_REMOVED_BY_REVIEWER",
                        "CORNER_CUT_RESIZED_BY_REVIEWER",
                        "END_CUT_DIRECTION_SET_BY_REVIEWER",
                        "END_CUT_RE_ANGLED_BY_REVIEWER")

    @property
    def open_questions(self) -> list[str]:
        """The reader's own account of what it could not read.

        This is the worklist. A reviewer should never have to hunt for the
        problems on a part, because the reader already knows what they are -
        and a message recording a success, or an answer already given, is not
        a question. Anything a reviewer has confirmed says so in its own name.
        """
        return [m for m in self.messages
                if not m.startswith(self.SETTLED_PREFIXES)
                and "CONFIRMED_BY_REVIEWER" not in m
                and not m.startswith("OUTLINE_IS_ON_ANOTHER_DRAWING")]


@dataclass
class Sheet:
    sheet_id: str
    source_path: str
    parts: list[Part] = field(default_factory=list)
    #: Every plate detail drawn on the sheet, matched to a part or not. A
    #: plate whose detail did not match cannot be resolved without seeing what
    #: *is* drawn, so the unmatched ones have to travel with the model.
    plate_details: list[dict] = field(default_factory=list)
    #: The IFC this sheet was loaded from, where it came from one. The flat
    #: views are rebuilt from the evidence file, but the solid has to come
    #: from the model the writer actually built - that is the whole point of
    #: showing it: it is what gets handed over, not what we think we read.
    ifc_path: str | None = None

    def by_mark(self, mark: str) -> Part | None:
        return next((p for p in self.parts if p.part_mark == mark), None)


def _hole(d: dict) -> Hole:
    ev = d.get("evidence") or {}
    ink = ev.get("ink")
    return Hole(feature_id=d.get("feature_id") or "?",
                kind=(d.get("kind") or "ROUND"),
                slot_length_mm=d.get("slot_length_mm"),
                diameter_mm=d.get("diameter_mm"),
                x_mm=d.get("x_mm"), y_mm=d.get("y_mm"),
                face=d.get("face") or "v",
                coordinate_status=d.get("coordinate_status"),
                datum=d.get("datum"),
                raw_value=ev.get("raw_value"),
                ink=tuple(ink) if ink else None)


def _corner_cut(d: dict, mark: str, n: int) -> CornerCut:
    ev = d.get("evidence") or {}
    ink = ev.get("ink")
    # The id is the model's, carried in the sidecar, so a correction made here
    # finds the same cut when the sheet is read again. The fallback is for a
    # sidecar written before ids were carried; ``src.fabrication_schema.
    # corner_cut_id`` is the definition and a test holds the two to it.
    cut_id = d.get("cut_id") or (
        f"{mark}-CUT-{d.get('end', '?')}-{d.get('corner', '?')}-{n}")
    return CornerCut(cut_id=cut_id,
                     end=d.get("end") or "START",
                     corner=d.get("corner") or "TOP",
                     along_mm=float(d.get("along_mm") or 0.0),
                     across_mm=float(d.get("across_mm") or 0.0),
                     kind=d.get("kind") or "CHAMFER",
                     radius_mm=d.get("radius_mm"),
                     face=d.get("face"),
                     source=d.get("source") or "DRAWING",
                     raw_value=ev.get("raw_value"),
                     note=ev.get("note"),
                     ink=tuple(ink) if ink else None)


def _end_cut(d: dict, mark: str, n: int) -> EndCut:
    ev = d.get("evidence") or {}
    ink = ev.get("ink")
    nrm = d.get("normal") or [1.0, 0.0, 0.0]
    return EndCut(cut_id=f"{mark}-END-{d.get('end', '?')}-{n}",
                  end=d.get("end") or "FINISH",
                  angle_deg=float(d.get("angle_deg") or 0.0),
                  x_at_centre=float(d.get("x_at_centre") or 0.0),
                  normal=tuple(float(v) for v in nrm),
                  source=d.get("source") or "DRAWING",
                  direction_read=bool(d.get("direction_read")),
                  raw_value=ev.get("raw_value"),
                  note=ev.get("note"),
                  ink=tuple(ink) if ink else None)


def _notch(d: dict, mark: str, n: int) -> Notch:
    ev = d.get("evidence") or {}
    ink = ev.get("ink")
    return Notch(notch_id=f"{mark}-NOTCH-{d.get('edge', '?')}-{n}",
                 edge=d.get("edge") or "TOP",
                 start_mm=float(d.get("start_mm") or 0.0),
                 length_mm=float(d.get("length_mm") or 0.0),
                 depth_mm=float(d.get("depth_mm") or 0.0),
                 radius_mm=d.get("radius_mm"),
                 face=d.get("face"),
                 source=d.get("source") or "DRAWING",
                 raw_value=ev.get("raw_value"), note=ev.get("note"),
                 ink=tuple(ink) if ink else None)


def _part(d: dict) -> Part:
    ev = d.get("evidence") or {}
    ink = ev.get("ink")
    return Part(part_mark=d["part_mark"], assembly_mark=d.get("assembly_mark") or "",
                parent_mark=d.get("parent_mark"),
                mark_kind=d.get("mark_kind"),
                part_type=d.get("part_type") or "",
                designation=d.get("designation"),
                grade=d.get("grade"),
                length_mm=d.get("length_mm"),
                thickness_mm=d.get("thickness_mm"),
                width_mm=d.get("width_mm"),
                quantity=d.get("quantity") or 1,
                profile_width_mm=d.get("profile_width_mm"),
                profile_depth_mm=d.get("profile_depth_mm"),
                profile_family=d.get("profile_family"),
                web_thickness_mm=d.get("web_thickness_mm"),
                flange_thickness_mm=d.get("flange_thickness_mm"),
                fillet_radius_mm=d.get("fillet_radius_mm"),
                holes=[_hole(h) for h in d.get("holes") or []],
                corner_cuts=[_corner_cut(c, d["part_mark"], n)
                             for n, c in enumerate(d.get("corner_cuts") or [], 1)],
                end_cuts=[_end_cut(c, d["part_mark"], n)
                          for n, c in enumerate(d.get("end_cuts") or [], 1)],
                bends=[Bend(bend_id=b.get("bend_id") or "",
                            at_mm=float(b.get("at_mm") or 0),
                            angle_deg=float(b.get("angle_deg") or 0),
                            along=b.get("along") or "UNKNOWN",
                            leg_mm=list(b.get("leg_mm") or []),
                            developed_mm=b.get("developed_mm"),
                            evidence=b.get("evidence"))
                       for b in (d.get("bends") or [])],
                notches=[_notch(c, d["part_mark"], n)
                         for n, c in enumerate(d.get("notches") or [], 1)],
                contours=list(d.get("contours") or []),
                messages=list(d.get("validation_messages") or []),
                ink=tuple(ink) if ink else None)


def load_sidecar(path: str | Path) -> Sheet:
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    s = d["sheets"][0]
    sheet = Sheet(sheet_id=s["sheet_id"], source_path=s.get("source_path") or "",
                  plate_details=list(s.get("plate_details") or []))
    for a in s.get("assemblies") or []:
        sheet.parts.extend(_part(p) for p in a.get("parts") or [])
    return sheet


def sidecar_for(ifc_path: str | Path) -> Path | None:
    """The evidence file an IFC names, found beside it.

    Read out of the IFC rather than guessed from the filename: the sidecar is
    named after the *source drawing*, which carries Polish diacritics here and
    does not match the IFC's own stem.
    """
    ifc_path = Path(ifc_path)
    try:
        import ifcopenshell
    except ImportError:
        return None
    f = ifcopenshell.open(str(ifc_path))
    for ps in f.by_type("IfcPropertySet"):
        if ps.Name != "Pset_DrawingEvidence":
            continue
        for p in ps.HasProperties:
            if p.Name == "EvidenceJSONURI" and p.NominalValue:
                cand = ifc_path.parent / str(p.NominalValue.wrappedValue)
                if cand.is_file():
                    return cand
    hits = sorted(ifc_path.parent.glob("*.Fabrication_Features.json"))
    return hits[0] if hits else None


def load(ifc_path: str | Path) -> Sheet:
    """Load a sheet from its IFC, by way of the evidence file the IFC names."""
    side = sidecar_for(ifc_path)
    if side is None:
        raise FileNotFoundError(
            f"{ifc_path} names no feature-evidence file that exists beside it; "
            f"the part model cannot be loaded from the IFC alone")
    sheet = load_sidecar(side)
    sheet.ifc_path = str(ifc_path)
    return sheet
