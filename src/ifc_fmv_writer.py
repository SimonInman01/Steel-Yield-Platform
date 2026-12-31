"""Stage 8 - IFC Fabrication Manufacturing View writer.

Default target is IFC2X3 (IFC4 also supported). Everything the writer emits is
tagged with its geometry status, release state and drawing evidence, so a
consumer can tell a proven solid from a candidate one without leaving the file.

Geometry policy
  * Holes are cut only when every hole on the part is VALIDATED. Candidate holes
    stay as metadata and the solid stays BASE_SOLID_ONLY (hard rule 5).
  * Validated round holes become inner curves of the extruded profile, which is
    geometrically exact and survives IFC2X3 round-trips better than Booleans.
  * NCReleaseState is never written as APPROVED_FOR_NC by this module.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from pathlib import Path

import ifcopenshell
import ifcopenshell.guid

from .weld_geometry import build_material_tester, orient_fillet
from .weld_rules import is_unplaced, on_a_member
from .fabrication_schema import (
    Assembly,
    FabricationProject,
    GeometryStatus,
    Part,
    ReleaseState,
)

OPENING_OVERSHOOT_MM = 0.5   # so a flange void clears its faces cleanly
FACE_LABELS = {"v": "web", "o": "top flange", "u": "bottom flange", "h": "rear web"}

APPLICATION_NAME = "pdf_fabrication_interpreter"
APPLICATION_VERSION = "0.1.0"
UNRESOLVED = "UNRESOLVED"


def _guid() -> str:
    return ifcopenshell.guid.new()


UNLOCATED_STATUSES = {
    "PENDING_VECTOR_DIMENSION_ASSOCIATION",
    "UNRESOLVED",
}


def _locatable(hole) -> bool:
    """Is this hole's position actually known, whatever the cross-checks said?"""
    return (
        hole.x_mm is not None
        and hole.y_mm is not None
        and bool(hole.diameter_mm)
        and (hole.coordinate_status or "") not in UNLOCATED_STATUSES
    )


def _clean(value) -> str:
    """Unknowns are written as an explicit token, never as 0 or an empty string."""
    if value is None or value == "":
        return UNRESOLVED
    return str(value)



#: Hollow sections, by the family names this reader uses. ``KK`` and ``KW``
#: are both koker - Dutch for a box section - and SHS/RHS are the same steel
#: under its English name.
#:
#: One list, read by both the profile dispatch and the dimension gate. They
#: were written separately and drifted: the dispatch learned ``KK`` when the
#: notation reader did, the gate did not, and so K323's column was sent down
#: the I-section path, asked for a web thickness it has no such thing as,
#: refused - and written into the IFC with no solid at all.
HOLLOW_FAMILIES = ("KK", "KW", "SHS", "RHS")

#: Angles, by the family names the catalogues use. ``L`` is the EN block's
#: name and ``RSA`` the UK table's, for the very same steel - and the UK table
#: is where every angle the EN block does not enumerate comes from, so a
#: drawing's L60/10 arrives here carrying ``RSA``.
#:
#: Dispatching on ``"L"`` alone sent it to the I-section writer, which asks a
#: profile for a web thickness an angle has no such thing as. Written out as
#: one list for the same reason as the hollow families above: the dispatch and
#: the dimension gate must agree about what an angle is.
ANGLE_FAMILIES = ("L", "RSA")

#: Channels. ``UNP`` is the Dutch sheets' spelling of the DIN 1026-1 tapered
#: flange channel; ``UPN`` is the same section and ``UPE`` the parallel
#: flange one, both written the same way in IFC. ``PFC`` and ``RSC`` are the
#: UK table's names.
#:
#: Without this a channel went to the I-section writer, which is the third
#: time that trap has been found in this file: an I-section writer asks a
#: profile for an overall width and a web, and will happily build a channel
#: as a symmetrical beam - wrong steel, no error.
CHANNEL_FAMILIES = ("UNP", "UPN", "UPE", "PFC", "RSC", "U")


class FmvWriter:
    def __init__(self, project: FabricationProject, schema: str = "IFC2X3",
                 author: str | None = None, organisation: str = "Voortman Steel Group") -> None:
        self.schema = schema.upper()
        if self.schema not in ("IFC2X3", "IFC4"):
            raise ValueError(f"Unsupported schema: {schema}")
        self.p = project
        self.f = ifcopenshell.file(schema=self.schema)
        self.author = author or "unknown"
        self.organisation = organisation
        self._setup_header()
        self._setup_units_and_contexts()
        self._setup_spatial()

    # ------------------------------------------------------------------
    # Foundations
    # ------------------------------------------------------------------
    def _setup_header(self) -> None:
        src = self.p.sheets[0].provenance if self.p.sheets else None
        self.f.header.file_name.name = "Fabrication_Manufacturing_View_Draft.ifc"
        self.f.header.file_name.author = (self.author,)
        self.f.header.file_name.organization = (self.organisation,)
        self.f.header.file_name.preprocessor_version = (
            f"{APPLICATION_NAME} {APPLICATION_VERSION}"
        )
        self.f.header.file_name.originating_system = (
            f"{APPLICATION_NAME} from {src.source_file}" if src else APPLICATION_NAME
        )
        self.f.header.file_description.description = (
            f"ViewDefinition [{self.p.exchange_view}]",
            f"ExchangeRequirement [Fabrication Manufacturing View]",
            f"SourceStatus [{self.p.source_status}]",
            f"NCGenerationPolicy [{self.p.nc_generation_policy}]",
        )

    def _person_org(self):
        person = self.f.create_entity("IfcPerson", Identification=self.author, FamilyName=self.author) \
            if self.schema == "IFC4" else \
            self.f.create_entity("IfcPerson", Id=self.author, FamilyName=self.author)
        org = self.f.create_entity("IfcOrganization", Name=self.organisation) \
            if self.schema == "IFC4" else \
            self.f.create_entity("IfcOrganization", Id=None, Name=self.organisation)
        return self.f.create_entity("IfcPersonAndOrganization", ThePerson=person, TheOrganization=org), org

    def _setup_units_and_contexts(self) -> None:
        po, org = self._person_org()
        app = self.f.create_entity(
            "IfcApplication",
            ApplicationDeveloper=org,
            Version=APPLICATION_VERSION,
            ApplicationFullName=APPLICATION_NAME,
            ApplicationIdentifier=APPLICATION_NAME,
        )
        self.owner = self.f.create_entity(
            "IfcOwnerHistory",
            OwningUser=po,
            OwningApplication=app,
            ChangeAction="ADDED",
            CreationDate=int(datetime.now(timezone.utc).timestamp()),
        )

        mm = self.f.create_entity("IfcSIUnit", UnitType="LENGTHUNIT", Prefix="MILLI", Name="METRE")
        m2 = self.f.create_entity("IfcSIUnit", UnitType="AREAUNIT", Name="SQUARE_METRE")
        m3 = self.f.create_entity("IfcSIUnit", UnitType="VOLUMEUNIT", Name="CUBIC_METRE")
        kg = self.f.create_entity("IfcSIUnit", UnitType="MASSUNIT", Prefix="KILO", Name="GRAM")
        rad = self.f.create_entity("IfcSIUnit", UnitType="PLANEANGLEUNIT", Name="RADIAN")
        units = self.f.create_entity("IfcUnitAssignment", Units=[mm, m2, m3, kg, rad])

        origin = self.f.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0))
        axis_z = self.f.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0))
        axis_x = self.f.create_entity("IfcDirection", DirectionRatios=(1.0, 0.0, 0.0))
        wcs = self.f.create_entity("IfcAxis2Placement3D", Location=origin, Axis=axis_z, RefDirection=axis_x)

        self.ctx = self.f.create_entity(
            "IfcGeometricRepresentationContext",
            ContextType="Model",
            CoordinateSpaceDimension=3,
            Precision=1e-5,
            WorldCoordinateSystem=wcs,
            TrueNorth=self.f.create_entity("IfcDirection", DirectionRatios=(0.0, 1.0, 0.0)),
        )
        self.body = self.f.create_entity(
            "IfcGeometricRepresentationSubContext",
            ContextIdentifier="Body",
            ContextType="Model",
            ParentContext=self.ctx,
            TargetView="MODEL_VIEW",
        )

        self.project = self.f.create_entity(
            "IfcProject",
            GlobalId=_guid(),
            OwnerHistory=self.owner,
            Name=_clean(self.p.project_name),
            Description=_clean(self.p.project_number),
            RepresentationContexts=[self.ctx],
            UnitsInContext=units,
        )
        self._origin_pt = origin

    def _placement(self, parent=None, location=(0.0, 0.0, 0.0),
                   axis=(0.0, 0.0, 1.0), ref=(1.0, 0.0, 0.0)):
        a2p = self.f.create_entity(
            "IfcAxis2Placement3D",
            Location=self.f.create_entity("IfcCartesianPoint", Coordinates=tuple(float(v) for v in location)),
            Axis=self.f.create_entity("IfcDirection", DirectionRatios=tuple(float(v) for v in axis)),
            RefDirection=self.f.create_entity("IfcDirection", DirectionRatios=tuple(float(v) for v in ref)),
        )
        return self.f.create_entity("IfcLocalPlacement", PlacementRelTo=parent, RelativePlacement=a2p)

    def _declare_exchange_on_project(self) -> None:
        """Exchange declaration at project level.

        Without this a consumer has to open an element to discover what view it is
        reading. IfcProject accepts a property set in both IFC2X3 (via IfcObject)
        and IFC4 (via IfcObjectDefinition).
        """
        src = self.p.sheets[0].provenance if self.p.sheets else None
        self._pset(self.project, "Pset_FabricationManufacturingView", [
            ("ExchangeView", self.p.exchange_view, "label"),
            ("ExchangeViewVersion", "0.1", "label"),
            ("IfcSchema", self.schema, "label"),
            ("GeometryIntent", "Fabrication final-part geometry where validated", "label"),
            ("SourceStatus", self.p.source_status, "label"),
            ("CoordinateSystem", self.p.coordinate_system, "label"),
            ("NCGenerationPolicy", self.p.nc_generation_policy, "label"),
            ("SourceDocument", src.source_file if src else None, "label"),
            ("SourceHash", src.sha256 if src else None, "label"),
            ("GeneratedBy", f"{APPLICATION_NAME} {APPLICATION_VERSION}", "label"),
            ("IsCertifiedReferenceView", "FALSE", "label"),
            ("ProjectReleaseState",
             "BLOCKED" if self.p.blockers else "NO_PROJECT_BLOCKERS", "label"),
            ("ProjectBlockerCount", len(self.p.blockers), "count"),
        ])

    def _setup_spatial(self) -> None:
        self._declare_exchange_on_project()
        self.site = self.f.create_entity(
            "IfcSite", GlobalId=_guid(), OwnerHistory=self.owner,
            Name="Local fabrication coordinate system",
            Description=self.p.coordinate_system,
            ObjectPlacement=self._placement(), CompositionType="ELEMENT",
        )
        self.building = self.f.create_entity(
            "IfcBuilding", GlobalId=_guid(), OwnerHistory=self.owner,
            Name="Drawing-derived fabrication model",
            Description=self.p.source_status,
            ObjectPlacement=self._placement(self.site.ObjectPlacement), CompositionType="ELEMENT",
        )
        self.storey = self.f.create_entity(
            "IfcBuildingStorey", GlobalId=_guid(), OwnerHistory=self.owner,
            Name="Unlocated assembly workspace",
            ObjectPlacement=self._placement(self.building.ObjectPlacement),
            CompositionType="ELEMENT", Elevation=0.0,
        )
        self._aggregate(self.project, [self.site], "ProjectContainer")
        self._aggregate(self.site, [self.building], "SiteContainer")
        self._aggregate(self.building, [self.storey], "BuildingContainer")

    def _aggregate(self, parent, children, name: str) -> None:
        self.f.create_entity(
            "IfcRelAggregates", GlobalId=_guid(), OwnerHistory=self.owner,
            Name=name, RelatingObject=parent, RelatedObjects=list(children),
        )

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------
    def _value(self, v, kind: str):
        if v is None:
            return self.f.create_entity("IfcLabel", UNRESOLVED)
        if kind == "length":
            return self.f.create_entity("IfcLengthMeasure", float(v))
        if kind == "mass":
            return self.f.create_entity("IfcMassMeasure", float(v))
        if kind == "count":
            return self.f.create_entity("IfcInteger", int(v))
        if kind == "real":
            return self.f.create_entity("IfcReal", float(v))
        if kind == "plane":
            # Degrees, as the drawing states them. IFC's own unit assignment
            # for this project declares degrees, so converting to radians
            # here would write the number twice in two different units.
            return self.f.create_entity("IfcPlaneAngleMeasure", float(v))
        return self.f.create_entity("IfcLabel", str(v))

    def _pset(self, element, name: str, props: list[tuple[str, object, str]]) -> None:
        entries = [
            self.f.create_entity(
                "IfcPropertySingleValue", Name=pname, NominalValue=self._value(pval, pkind)
            )
            for pname, pval, pkind in props
        ]
        pset = self.f.create_entity(
            "IfcPropertySet", GlobalId=_guid(), OwnerHistory=self.owner,
            Name=name, HasProperties=entries,
        )
        self.f.create_entity(
            "IfcRelDefinesByProperties", GlobalId=_guid(), OwnerHistory=self.owner,
            RelatedObjects=[element], RelatingPropertyDefinition=pset,
        )

    # ------------------------------------------------------------------
    # Geometry
    # ------------------------------------------------------------------
    def _axis2d(self, x: float = 0.0, y: float = 0.0):
        return self.f.create_entity(
            "IfcAxis2Placement2D",
            Location=self.f.create_entity("IfcCartesianPoint", Coordinates=(float(x), float(y))),
            RefDirection=self.f.create_entity("IfcDirection", DirectionRatios=(1.0, 0.0)),
        )

    def _i_profile(self, part: Part):
        pr = part.profile
        return self.f.create_entity(
            "IfcIShapeProfileDef",
            ProfileType="AREA",
            ProfileName=pr.designation,
            Position=self._axis2d(),
            OverallWidth=float(pr.width_mm),
            OverallDepth=float(pr.depth_mm),
            WebThickness=float(pr.web_thickness_mm),
            FlangeThickness=float(pr.flange_thickness_mm),
            FilletRadius=float(pr.fillet_radius_mm) if pr.fillet_radius_mm else None,
        )

    def _l_profile(self, part: Part):
        """A rolled steel angle. L70/7 is 70 x 70 x 7 - the leg is repeated."""
        pr = part.profile
        return self.f.create_entity(
            "IfcLShapeProfileDef",
            ProfileType="AREA",
            ProfileName=pr.designation,
            Position=self._axis2d(),
            Depth=float(pr.depth_mm),
            Width=float(pr.width_mm),
            Thickness=float(pr.thickness_mm),
            FilletRadius=float(pr.fillet_radius_mm) if pr.fillet_radius_mm else None,
        )

    def _hollow_profile(self, part: Part):
        """A koker: KW80/4 is a square hollow section 80 x 80 x 4.

        The corner radius is optional in IFC and genuinely unknown for a
        section read from its notation - ``KK250/8`` states its face and its
        wall and says nothing about its corners. Left absent rather than
        assumed: a square corner on a cold-formed koker is wrong by about a
        percent of its weight, and a weight that is wrong by a percent is
        worse than one that is missing, because it reconciles.
        """
        pr = part.profile
        r = float(pr.fillet_radius_mm) if pr.fillet_radius_mm else None
        return self.f.create_entity(
            "IfcRectangleHollowProfileDef",
            ProfileType="AREA",
            ProfileName=pr.designation,
            Position=self._axis2d(),
            XDim=float(pr.width_mm),
            YDim=float(pr.depth_mm),
            WallThickness=float(pr.thickness_mm),
            OuterFilletRadius=r,
            InnerFilletRadius=(r - float(pr.thickness_mm)
                               if r and r > float(pr.thickness_mm) else None),
        )

    def _u_profile(self, part: Part):
        """A channel. UNP240 is 240 deep with an 85 wide flange.

        ``IfcUShapeProfileDef`` takes the depth, the flange width, the web and
        flange thicknesses and two radii. The root radius is carried; the toe
        radius is optional and left absent where the catalogue has none.

        ``FlangeSlope`` is not written. A UNP's flange really is tapered - 8
        per cent on DIN 1026-1 - but the taper is a rolling detail that the
        schedule never states and nothing downstream measures, and a slope
        written here would change the section's area without changing the
        mass that is checked against it.
        """
        pr = part.profile
        edge = getattr(pr, "edge_radius_mm", None)
        return self.f.create_entity(
            "IfcUShapeProfileDef",
            ProfileType="AREA",
            ProfileName=pr.designation,
            Position=self._axis2d(),
            Depth=float(pr.depth_mm),
            FlangeWidth=float(pr.width_mm),
            WebThickness=float(pr.web_thickness_mm),
            FlangeThickness=float(pr.flange_thickness_mm),
            FilletRadius=float(pr.fillet_radius_mm) if pr.fillet_radius_mm else None,
            EdgeRadius=float(edge) if edge else None,
        )

    def _section_profile(self, part: Part):
        """The swept profile for a rolled section, whatever shape it is.

        Everything that was not a plate used to be run through the I-section
        writer, which asks a profile for its web thickness. An angle has a leg
        and a hollow section has a wall, so both raised a TypeError - and in a
        batch that is a drawing converting to nothing at all. Twelve sheets lost
        every part they had the moment their profiles started resolving.
        """
        family = (part.profile.family or "").upper()
        if family in ANGLE_FAMILIES:
            return self._l_profile(part)
        if family in HOLLOW_FAMILIES:
            return self._hollow_profile(part)
        if family in CHANNEL_FAMILIES:
            return self._u_profile(part)
        return self._i_profile(part)

    def _has_section_dimensions(self, part: Part) -> bool:
        """Whether there is enough of a section to extrude one.

        Belt and braces behind ``resolved``. A reader that sets that flag on
        the strength of a name alone - as the cutting-list reader did - sends
        a profile here with every dimension None, and ``float(None)`` ends
        the conversion of the entire drawing, not just that part. One part
        the writer cannot draw is a gap; a drawing that converts to nothing
        is a failure, and the two should not look the same.
        """
        pr = part.profile
        if pr is None:
            return False
        family = (pr.family or "").upper()
        if family in ANGLE_FAMILIES:
            need = ("depth_mm", "width_mm", "thickness_mm")
        elif family in CHANNEL_FAMILIES:
            # A channel has a web and a flange like an I, and is measured the
            # same way. It is named here rather than left to the I-section
            # default so that adding a family to one list and not the other
            # cannot silently send it down the wrong path again.
            need = ("depth_mm", "width_mm", "web_thickness_mm",
                    "flange_thickness_mm")
        elif family in HOLLOW_FAMILIES:
            # The wall is wanted as much as the face. ``_hollow_profile``
            # reads it unconditionally, so a hollow section admitted without
            # one reaches ``float(None)`` and takes the whole drawing down
            # with it - which is the failure this gate exists to prevent.
            need = ("depth_mm", "width_mm", "thickness_mm")
        else:
            need = ("depth_mm", "width_mm", "web_thickness_mm",
                    "flange_thickness_mm")
        return all(getattr(pr, f, None) for f in need)

    def _clip_end_cuts(self, solid, part: Part, shift: float = 0.0):
        """Trim a raked or mitred end off the member.

        The member is extruded square and then clipped, which is how a rolled
        section with an angled end is normally carried in IFC and what makes the
        cut a real face rather than a note. Without it C1's column ends square at
        5785 while its cap plate lies on an 80.5 degree rake, so the two simply do
        not meet.

        The extrusion frame is not the member frame - profile X is member Y and
        profile Y is member Z, with the sweep along member X - so the plane's
        normal is carried across rather than used as it stands.
        """
        cuts = getattr(part.features, "end_cuts", None) or []
        for cut in cuts:
            nx, ny, nz = cut.normal
            # Profile X is member Y: a cut skewed in plan tilts the plane that way.
            local_normal = (float(ny), float(nz), float(nx))
            # The blank was run long by "shift" at each end, so the plane sits
            # that much further along than the member coordinate it belongs to.
            local_point = (0.0, 0.0, float(cut.x_at_centre) + shift)
            # Any direction square to the normal will do to fix the plane's frame.
            ref = (1.0, 0.0, 0.0)
            if abs(local_normal[0]) > 0.9:
                ref = (0.0, 1.0, 0.0)
            plane = self.f.create_entity(
                "IfcPlane",
                Position=self.f.create_entity(
                    "IfcAxis2Placement3D",
                    Location=self.f.create_entity(
                        "IfcCartesianPoint", Coordinates=local_point),
                    Axis=self.f.create_entity(
                        "IfcDirection", DirectionRatios=local_normal),
                    RefDirection=self.f.create_entity(
                        "IfcDirection", DirectionRatios=ref),
                ),
            )
            solid = self.f.create_entity(
                "IfcBooleanClippingResult",
                Operator="DIFFERENCE",
                FirstOperand=solid,
                # The waste is the side the normal points to - outboard of the cut.
                SecondOperand=self.f.create_entity(
                    "IfcHalfSpaceSolid", BaseSurface=plane, AgreementFlag=False),
            )
        return solid

    def _obround(self, cx: float, cy: float, radius: float, travel: float,
                 axis: str = "LENGTH"):
        """A slot: two half circles joined by their tangents.

        The profile's axes are transposed against the part's - see
        ``_plate_profile`` - so the slot travels along the profile's Y, which
        is the plate's length.

        Drawn as a closed polyline rather than trimmed arcs. The ends are
        swept in 1.5 degree steps, which stands less than a thousandth of a
        millimetre off the true arc on a 22 mm slot - far finer than the
        eighteen straight segments the drawing itself uses to draw it - and
        it is a curve every IFC viewer and the geometry kernel will take.
        """
        import math

        half = travel / 2.0
        steps = 60
        pts = []
        # Each cap is the half that bulges *away* along the travel, so the
        # two are joined by the tangents down either side. Sweeping the left
        # and right halves instead makes a figure that crosses itself and
        # removes about a fifth of the material - which a volume check
        # catches and a picture does not.
        for i in range(steps + 1):                      # far cap, 0 -> pi
            a = math.pi * i / steps
            pts.append((cx + radius * math.cos(a), cy + half + radius * math.sin(a)))
        for i in range(steps + 1):                      # near cap, pi -> 2pi
            a = math.pi + math.pi * i / steps
            pts.append((cx + radius * math.cos(a), cy - half + radius * math.sin(a)))
        if axis == "WIDTH":
            # Across the plate: the same shape turned a quarter about its
            # centre, so it travels along the profile's X.
            pts = [(cx - (b - cy), cy + (a - cx)) for a, b in pts]
        pts.append(pts[0])
        return self.f.create_entity(
            "IfcPolyline",
            Points=[self.f.create_entity("IfcCartesianPoint",
                                         Coordinates=(float(a), float(b)))
                    for a, b in pts])

    def _plate_profile(self, part: Part, cut_holes: bool):
        """Outer contour re-centred on the part centroid; validated holes as inner curves.

        The canonical part coordinates stay in the DSTV frame (X along the plate
        length, Y across its width) throughout the data model, JSON and property
        sets, because that is what an NC export and an NC1 audit speak. The IFC
        profile is a separate concern: here the axes are transposed and centred so
        that, with the placement below, an end plate's length runs up the member
        depth and its width across the flange. Only this local swap happens; no
        stored coordinate is changed.
        """
        contour = next((c for c in part.features.contours if c.is_outer), None)
        if contour is None or not contour.points:
            return None, (0.0, 0.0)
        length = max(p[0] for p in contour.points)
        width = max(p[1] for p in contour.points)
        w, h = width, length                      # profile X = width, Y = length
        cx, cy = w / 2.0, h / 2.0

        pts = [(p[1] - cx, p[0] - cy) for p in contour.points]
        # Close it once. A traced outline already ends where it began - the
        # member readers assert on exactly that - so appending the first
        # point again leaves a segment of no length in the profile, and the
        # kernel builds a solid of nothing from it: F1101 came out with a
        # representation attached that tessellated to zero triangles, which
        # looks like geometry everywhere except on screen.
        if (abs(pts[0][0] - pts[-1][0]) > 1e-9
                or abs(pts[0][1] - pts[-1][1]) > 1e-9):
            pts.append(pts[0])
        outer = self.f.create_entity(
            "IfcPolyline",
            Points=[self.f.create_entity("IfcCartesianPoint", Coordinates=(float(a), float(b))) for a, b in pts],
        )
        if not cut_holes:
            return self.f.create_entity(
                "IfcArbitraryClosedProfileDef", ProfileType="AREA",
                ProfileName=part.profile.designation if part.profile else part.part_mark,
                OuterCurve=outer,
            ), (cx, cy)

        inner = []
        for hole in part.features.holes:
            if hole.x_mm is None or hole.y_mm is None or not hole.diameter_mm:
                continue
            travel = float(getattr(hole, "slot_length_mm", None) or 0.0)
            if (hole.kind or "ROUND") == "SLOT" and travel > 0.0:
                # A slot, cut as a slot. Writing a circle here put a 22 mm
                # round hole where a 52 mm slot belongs: the right size in
                # the right place, with thirty millimetres of travel simply
                # gone. The part was read correctly and then built wrong.
                inner.append(self._obround(
                    hole.y_mm - cx, hole.x_mm - cy,
                    float(hole.diameter_mm) / 2.0, travel,
                    getattr(hole, "slot_axis", None) or "LENGTH"))
                continue
            inner.append(self.f.create_entity(
                "IfcCircle",
                Position=self._axis2d(hole.y_mm - cx, hole.x_mm - cy),
                Radius=float(hole.diameter_mm) / 2.0,
            ))
        # Cut-outs traced as inner contours (windows, notches through the plate)
        for c in part.features.contours:
            if c.is_outer or len(c.points) < 3:
                continue
            ring = [(q[1] - cx, q[0] - cy) for q in c.points]
            ring.append(ring[0])
            inner.append(self.f.create_entity(
                "IfcPolyline",
                Points=[self.f.create_entity("IfcCartesianPoint", Coordinates=(float(a), float(b)))
                        for a, b in ring]))
        if not inner:
            return self.f.create_entity(
                "IfcArbitraryClosedProfileDef", ProfileType="AREA",
                ProfileName=part.profile.designation if part.profile else part.part_mark,
                OuterCurve=outer,
            ), (cx, cy)
        return self.f.create_entity(
            "IfcArbitraryProfileDefWithVoids", ProfileType="AREA",
            ProfileName=part.profile.designation if part.profile else part.part_mark,
            OuterCurve=outer, InnerCurves=inner,
        ), (cx, cy)

    def _extrude(self, profile, depth: float, start: float = 0.0):
        """Sweep the profile, optionally starting behind the origin.

        A blank run long for a rake has to start *before* the member's own zero,
        not just finish after its length: swept from zero it has no steel at all
        on the far side of a raked start, and the far end then keeps a rake's
        worth of overhang the clip never reaches - C11's column ran 19 mm through
        its own cap plate, which is exactly (230/2)*tan(9.382).
        """
        return self.f.create_entity(
            "IfcExtrudedAreaSolid",
            SweptArea=profile,
            Position=self.f.create_entity(
                "IfcAxis2Placement3D",
                Location=self.f.create_entity("IfcCartesianPoint",
                                              Coordinates=(0.0, 0.0, float(start))),
            ),
            ExtrudedDirection=self.f.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0)),
            Depth=float(depth),
        )

    def _member_copes(self, element, part: Part, placement) -> int:
        """Cut the end reliefs as voids on the member.

        A cope takes the flange and the web with it, so the void spans the full
        section width and reaches in from the flange face by the cope depth. It
        is cut as an opening rather than folded into the swept profile because
        the profile is constant along the member and a cope, by definition, is
        not.
        """
        pr = part.profile
        copes = getattr(part.features, "cope_features", None) or []
        if not (pr and pr.depth_mm and pr.width_mm) or not copes:
            return 0
        depth, width = float(pr.depth_mm), float(pr.width_mm)
        length = float(part.manufacturing_length_mm or 0.0)
        over = OPENING_OVERSHOOT_MM
        made = 0
        for i, cope in enumerate(copes, 1):
            L = float(cope.length_mm)
            d = float(cope.depth_mm)
            if L <= 0 or d <= 0:
                continue
            # Member local: profile X is the width, profile Y the depth, the
            # sweep runs along the member.
            x0 = -width / 2.0 - over
            y0 = (depth / 2.0 - d) if cope.flange == "TOP" else (-depth / 2.0 - over)
            z0 = -over if cope.end == "START" else (length - L)
            profile = self.f.create_entity(
                "IfcRectangleProfileDef", ProfileType="AREA",
                ProfileName=f"Cope{i}",
                Position=self._axis2d(0.0, y0 + (d + over) / 2.0),
                XDim=float(width + 2 * over), YDim=float(d + over),
            )
            solid = self.f.create_entity(
                "IfcExtrudedAreaSolid",
                SweptArea=profile,
                Position=self.f.create_entity(
                    "IfcAxis2Placement3D",
                    Location=self.f.create_entity(
                        "IfcCartesianPoint", Coordinates=(0.0, 0.0, float(z0))),
                ),
                ExtrudedDirection=self.f.create_entity(
                    "IfcDirection", DirectionRatios=(0.0, 0.0, 1.0)),
                Depth=float(L + over),
            )
            opening = self.f.create_entity(
                "IfcOpeningElement",
                GlobalId=_guid(), OwnerHistory=self.owner,
                Name=f"{part.part_mark}-COPE{i:02d}",
                Description=(f"{cope.flange.lower()} flange cope at {cope.end.lower()}, "
                             f"{L:g} x {d:g} mm"),
                ObjectPlacement=self._placement(placement),
                Representation=self._shape(solid),
            )
            self.f.create_entity(
                "IfcRelVoidsElement", GlobalId=_guid(), OwnerHistory=self.owner,
                RelatingBuildingElement=element, RelatedOpeningElement=opening,
            )
            made += 1
        return made

    def _member_openings(self, element, part: Part, placement) -> int:
        """Cut a rolled member's holes as IfcOpeningElement voids.

        A member hole runs through the web or a flange - across the extrusion, not
        along it - so it cannot be expressed as an inner curve of the swept profile
        the way a plate hole can. IFC2X3 has no IfcVoidingFeature, so the correct
        construct is an opening plus IfcRelVoidsElement.

        Member local frame: Z along the member, X across the width, Y up the depth.
        DSTV gives x along the member and y measured up the face.
        """
        pr = part.profile
        if not pr or not pr.depth_mm or not pr.width_mm:
            return 0
        depth, width = float(pr.depth_mm), float(pr.width_mm)
        made = 0
        for hole in part.features.holes:
            # Cut every hole whose position is known, exactly as for a plate. The
            # old gate required a clean bill of health on every cross-check, so
            # B22's twelve member holes - all of them measured, and all agreeing
            # with the NC export to half a millimetre - were held back and the
            # beam came out solid. The doubt belongs in GeometryStatus and the
            # NC block reasons, which still carry it, not in a missing hole.
            if not _locatable(hole):
                continue
            face = (hole.face or "v").lower()
            r = float(hole.diameter_mm) / 2.0
            if face in ("v", "h"):
                # Through the web, along member-local X.
                loc = (-width / 2.0, hole.y_mm - depth / 2.0, hole.x_mm)
                axis, ref, through = (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), width
            elif face in ("o", "u"):
                # Through one flange only. Running the void the whole section
                # depth is the easy thing to do and it silently drills the
                # opposite flange too: C1's four DSTV face-'o' holes came out as
                # eight. The cut therefore starts at that flange's outer face and
                # goes just far enough to clear it.
                tf = float(pr.flange_thickness_mm or 0.0)
                if tf > 0.0:
                    cut = tf + 2.0 * OPENING_OVERSHOOT_MM
                    start = (depth / 2.0 - tf - OPENING_OVERSHOOT_MM if face == "o"
                             else -depth / 2.0 - OPENING_OVERSHOOT_MM)
                else:
                    # No catalogue flange thickness: cut through and say so
                    # rather than invent a depth.
                    cut, start = depth, -depth / 2.0
                    hole.block_reason = (
                        "OPENING_DEPTH_UNRESOLVED: flange thickness unknown, "
                        "void cut through the full section depth"
                    )
                loc = (hole.y_mm - width / 2.0, start, hole.x_mm)
                axis, ref, through = (0.0, 1.0, 0.0), (1.0, 0.0, 0.0), cut
            else:
                continue

            solid = self.f.create_entity(
                "IfcExtrudedAreaSolid",
                SweptArea=self.f.create_entity(
                    "IfcCircleProfileDef", ProfileType="AREA",
                    ProfileName=f"D{hole.diameter_mm:g}", Position=self._axis2d(), Radius=r,
                ),
                Position=self.f.create_entity(
                    "IfcAxis2Placement3D",
                    Location=self.f.create_entity(
                        "IfcCartesianPoint", Coordinates=tuple(float(v) for v in loc)),
                    Axis=self.f.create_entity("IfcDirection", DirectionRatios=axis),
                    RefDirection=self.f.create_entity("IfcDirection", DirectionRatios=ref),
                ),
                ExtrudedDirection=self.f.create_entity(
                    "IfcDirection", DirectionRatios=(0.0, 0.0, 1.0)),
                Depth=float(through),
            )
            opening = self.f.create_entity(
                "IfcOpeningElement",
                GlobalId=_guid(), OwnerHistory=self.owner,
                Name=hole.feature_id,
                Description=f"{FACE_LABELS.get(face, face)} hole D{hole.diameter_mm:g}",
                ObjectPlacement=self._placement(placement),
                Representation=self._shape(solid),
            )
            self.f.create_entity(
                "IfcRelVoidsElement", GlobalId=_guid(), OwnerHistory=self.owner,
                RelatingBuildingElement=element, RelatedOpeningElement=opening,
            )
            self._hole_evidence(opening, hole, face)
            made += 1
        return made

    def _hole_evidence(self, opening, hole, face: str) -> None:
        """What one hole is, and where on the sheet it was read from.

        The summary on the part - how many holes, which diameters - is enough to
        check a part and not enough to correct one. A reviewer moving a hole has
        to see that hole's own station, gauge and face, and the ink it came
        from; without the ink the model can say what a value is but never how it
        was read, and every teaching action needs the second.
        """
        ev = hole.evidence
        ink = getattr(ev, "ink", None) if ev else None
        self._pset(opening, "Pset_FabricationHole", [
            ("FeatureId", hole.feature_id, "label"),
            ("Diameter", hole.diameter_mm, "length"),
            ("StationX", hole.x_mm, "length"),
            ("GaugeY", hole.y_mm, "length"),
            ("Face", face, "label"),
            ("FaceMeaning", FACE_LABELS.get(face, face), "label"),
            ("CoordinateStatus", hole.coordinate_status, "label"),
            ("EvidenceRawValue", ev.raw_value if ev else None, "label"),
            ("EvidencePage", ev.page if ev else None, "count"),
            # PDF points, x0;y0;x1;y1 - the box on the sheet a reviewer is shown
            # when this hole is selected.
            ("EvidenceInk", ";".join(f"{v:g}" for v in ink) if ink else None, "label"),
            ("ReviewerDecision", None, "label"),
            ("ReviewerName", None, "label"),
        ])

    def _shape(self, solid, rep_type: str = "SweptSolid"):
        rep = self.f.create_entity(
            "IfcShapeRepresentation",
            ContextOfItems=self.body,
            RepresentationIdentifier="Body",
            RepresentationType=rep_type,
            Items=[solid],
        )
        return self.f.create_entity("IfcProductDefinitionShape", Representations=[rep])

    def _faceted_brep(self, loops):
        """A closed shell from explicit polygon loops, in assembly-local mm."""
        faces = []
        for loop in loops:
            pts = [
                self.f.create_entity("IfcCartesianPoint",
                                     Coordinates=tuple(float(v) for v in p))
                for p in loop
            ]
            poly = self.f.create_entity("IfcPolyLoop", Polygon=pts)
            bound = self.f.create_entity("IfcFaceOuterBound", Bound=poly, Orientation=True)
            faces.append(self.f.create_entity("IfcFace", Bounds=[bound]))
        if not faces:
            return None
        shell = self.f.create_entity("IfcClosedShell", CfsFaces=faces)
        return self.f.create_entity("IfcFacetedBrep", Outer=shell)

    # ------------------------------------------------------------------
    # Elements
    # ------------------------------------------------------------------
    def _material(self, element, part: Part) -> None:
        if not part.material:
            return
        mat = self.f.create_entity("IfcMaterial", Name=part.material.grade)
        self.f.create_entity(
            "IfcRelAssociatesMaterial", GlobalId=_guid(), OwnerHistory=self.owner,
            RelatedObjects=[element], RelatingMaterial=mat,
        )

    def _quantities(self, element, part: Part) -> None:
        qs = []
        if part.manufacturing_length_mm is not None:
            qs.append(self.f.create_entity(
                "IfcQuantityLength", Name="Length", LengthValue=float(part.manufacturing_length_mm)))
        if part.mass_kg is not None:
            qs.append(self.f.create_entity(
                "IfcQuantityWeight", Name="GrossWeight", WeightValue=float(part.mass_kg)))
        if not qs:
            return
        eq = self.f.create_entity(
            "IfcElementQuantity", GlobalId=_guid(), OwnerHistory=self.owner,
            Name="BaseQuantities", Quantities=qs,
        )
        self.f.create_entity(
            "IfcRelDefinesByProperties", GlobalId=_guid(), OwnerHistory=self.owner,
            RelatedObjects=[element], RelatingPropertyDefinition=eq,
        )

    def _write_psets(self, element, asm: Assembly, part: Part, sheet) -> None:
        prov = sheet.provenance
        pr = part.profile
        feats = part.features
        holes_validated = bool(feats.holes) and all(
            h.validation_status == ReleaseState.VALIDATED for h in feats.holes
        )

        self._pset(element, "Pset_FabricationManufacturingView", [
            ("ExchangeView", self.p.exchange_view, "label"),
            ("ExchangeViewVersion", "0.1", "label"),
            ("IfcSchema", self.schema, "label"),
            ("GeometryIntent", "Fabrication final-part geometry where validated", "label"),
            ("SourceStatus", self.p.source_status, "label"),
            ("CoordinateSystem", self.p.coordinate_system, "label"),
            ("NCGenerationPolicy", self.p.nc_generation_policy, "label"),
        ])

        # One property set per corner cut, not a count. A clip is a machining
        # instruction - which end, which edge, and its two legs - and a tally of
        # four says none of that. One set each also gives the ledger something
        # countable, so a cut that is read and then dropped on the way out is
        # caught the way a lost hole now is.
        for n, cut in enumerate(getattr(part.features, "corner_cuts", None) or [], 1):
            self._pset(element, f"Pset_FabricationCornerCut_{n:02d}", [
                ("End", cut.end, "label"),
                ("Corner", cut.corner, "label"),
                ("Face", cut.face, "label"),
                # A chamfer is sawn or sheared, a radius is profiled. Without
                # these two the two operations write identically and SP6's
                # printed R15 arrives as a square clip.
                ("Relief", cut.kind, "label"),
                ("Radius", cut.radius_mm, "length"),
                ("AlongMember", cut.along_mm, "length"),
                ("AcrossEdge", cut.across_mm, "length"),
                ("SourceOfRecord", cut.source, "label"),
                ("Evidence", cut.evidence.raw_value if cut.evidence else None, "label"),
            ])

        # A notch is a different operation again: material taken out of an
        # edge with full-width part either side of it, which on a member is
        # the web cut back against the flange so the beam fits past another.
        for n, nch in enumerate(part.features.notch_features or [], 1):
            self._pset(element, f"Pset_FabricationNotch_{n:02d}", [
                ("Edge", nch.edge, "label"),
                ("Face", nch.face, "label"),
                # Measured along the edge that is bitten, so on a flange this
                # runs along the member and on an end it runs across it.
                ("StartAlongEdge", nch.start_mm, "length"),
                ("LengthAlongEdge", nch.length_mm, "length"),
                ("DepthIntoPart", nch.depth_mm, "length"),
                ("Radius", nch.radius_mm, "length"),
                ("SourceOfRecord", nch.source, "label"),
                ("Evidence", nch.evidence.raw_value if nch.evidence else None, "label"),
            ])

        # A fold is not a cut and must not be written as one: the blank is
        # the full developed length and the forming happens off the machine.
        for n, bend in enumerate(part.features.bend_features or [], 1):
            self._pset(element, f"Pset_FabricationBend_{n:02d}", [
                ("AlongEdge", bend.along, "label"),
                ("DistanceAlong", bend.at_mm, "length"),
                ("Angle", bend.angle_deg, "plane"),
                ("Direction", bend.direction, "label"),
                ("DevelopedLength", bend.developed_mm, "length"),
                ("InsideRadius", bend.inside_radius_mm, "length"),
                ("SourceOfRecord", bend.source, "label"),
                ("Evidence", bend.evidence.raw_value if bend.evidence else None,
                 "label"),
            ])

        self._pset(element, "Pset_FabricationIdentity", [
            ("PartMark", part.part_mark, "label"),
            ("AssemblyMark", part.assembly_mark, "label"),
            ("PartType", part.part_type, "label"),
            ("DrawingNumber", prov.drawing_number, "label"),
            ("DrawingSheet", sheet.sheet_id, "label"),
            ("DrawingRevision", prov.drawing_revision, "label"),
            ("DrawingDate", prov.drawing_date, "label"),
            ("DrawingStatus", prov.drawing_status, "label"),
            ("SourceDocument", prov.source_file, "label"),
            ("SourceHash", prov.sha256, "label"),
            ("SourceModelSystem", prov.source_system, "label"),
            ("SourceModelReference", prov.drawing_title, "label"),
            ("QuantityPerAssembly", part.quantity_per_assembly, "count"),
            ("QuantityInProject", part.quantity_in_project, "count"),
        ])

        self._pset(element, "Pset_FabricationGeometry", [
            ("ManufacturingLength", part.manufacturing_length_mm, "length"),
            ("AssemblyOverallLength", asm.overall_length_mm, "length"),
            ("ProfileDesignation", pr.designation if pr else None, "label"),
            ("ProfileCatalogueID", pr.catalogue_id if pr else None, "label"),
            ("MaterialGrade", part.material.grade if part.material else None, "label"),
            ("Thickness", part.thickness_mm, "length"),
            ("Width", part.width_mm, "length"),
            ("Height", part.height_mm, "length"),
            ("PartMass", part.mass_kg, "mass"),
            ("PartMassComputed", part.mass_kg_computed, "mass"),
            ("LocalDatumConvention", part.local_datum_convention, "label"),
            ("MemberRotation", part.profile_rotation_deg, "real"),
            ("PartPlacementStatus", part.placement_status, "label"),
            ("EndPlateFit", part.end_plate_class, "label"),
            ("WeldLandTop", part.weld_land_top_mm, "length"),
            ("WeldLandBottom", part.weld_land_bottom_mm, "length"),
            ("End1Condition", part.end1_condition, "label"),
            ("End2Condition", part.end2_condition, "label"),
            ("GeometryStatus", part.geometry_status.value, "label"),
        ])

        diameters = sorted({h.diameter_mm for h in feats.holes if h.diameter_mm})
        self._pset(element, "Pset_FabricationFeatures", [
            ("HoleCount", len(feats.holes), "count"),
            ("RoundHoleCount", feats.round_hole_count, "count"),
            ("SlotCount", feats.slot_count, "count"),
            ("HoleDiameterList", ";".join(f"{d:g}" for d in diameters) if diameters else None, "label"),
            ("HoleCoordinateStatus",
             feats.holes[0].coordinate_status if feats.holes else "NO_HOLES_DETECTED", "label"),
            ("HolesCutIntoSolid", "TRUE" if holes_validated else "FALSE", "label"),
            ("ContourStatus", feats.contours[0].status if feats.contours else "NO_CONTOUR", "label"),
            ("CopesCount", feats.copes, "count"),
            ("NotchesCount", feats.notches, "count"),
            ("BendsCount", feats.bends, "count"),
            ("MitresCount", feats.mitres, "count"),
            ("ScribeCount", feats.scribes, "count"),
            ("WeldInstruction", feats.weld_instruction, "label"),
            ("FeatureValidationStatus", feats.validation_status.value, "label"),
        ])

        self._pset(element, "Pset_FabricationNC", [
            ("NCFormat", "DSTV-NC1", "label"),
            ("NCPartID", f"{part.assembly_mark}-{part.part_mark}", "label"),
            ("NCDatumEnd", part.local_datum_convention, "label"),
            ("NCProfileOrientation",
             f"{part.profile_rotation_deg:g}" if part.profile_rotation_deg is not None else None, "label"),
            ("NCMachineEligibility", part.machine_route, "label"),
            ("NCReleaseState", part.release_state.value, "label"),
            ("NCBlockReason", "; ".join(part.nc_block_reasons) if part.nc_block_reasons else None, "label"),
            ("NCValidationTimestamp", datetime.now(timezone.utc).isoformat(timespec="seconds"), "label"),
            ("NCReviewer", None, "label"),
        ])

        ev_ids = sorted(set(part.evidence.source_object_ids))
        dim_ids = sorted({
            d.dimension_id for d in self.p.dimensions
            if d.start_reference == part.part_mark
        })
        conflict_ids = [c.conflict_id for c in self.p.conflicts if part.part_mark in c.semantic_key]
        self._pset(element, "Pset_DrawingEvidence", [
            ("ExtractionMethod", part.evidence.extraction_method, "label"),
            ("EvidenceCount", len(ev_ids), "count"),
            ("EvidenceConfidence", part.evidence.confidence, "real"),
            ("EvidenceJSONURI", f"{prov.source_file}.Fabrication_Features.json", "label"),
            ("DrawingObjectIDs", ";".join(ev_ids) if ev_ids else None, "label"),
            ("DimensionIDs", ";".join(dim_ids) if dim_ids else None, "label"),
            ("VectorGeometryStatus", prov.geometry_mode.value, "label"),
            ("OCRFallbackUsed", "FALSE", "label"),
            ("ConflictStatus", "CONFLICTS_PRESENT" if conflict_ids else "NONE", "label"),
            ("ConflictIDs", ";".join(conflict_ids) if conflict_ids else None, "label"),
            ("ReviewerDecision", None, "label"),
            ("ReviewerName", None, "label"),
            ("ReviewTimestamp", None, "label"),
        ])

    def _part_geometry(self, part: Part):
        """One shared representation per schedule row; instances differ only in placement."""
        if part.part_type == "PLATE" and part.thickness_mm:
            # A hole is cut when its position is actually known, not when every
            # cross-check passed. F23's four holes are measured off the drawn
            # circles in a true-size section and agree with the NC export to a
            # thousandth of a millimetre, but its printed 67/100/67 chain does not
            # reconcile with the plate outline - so corroboration fails and, on
            # the old gate, four real holes silently vanished from the solid.
            # Losing measured geometry is the worse error: the doubt belongs in
            # GeometryStatus and the NC block reasons, which still carry it, not
            # in a plate that quietly comes out blank.
            cut = (bool(part.features.holes) and all(
                _locatable(h) for h in part.features.holes
            )) or any(not c.is_outer for c in part.features.contours)
            profile, _ = self._plate_profile(part, cut_holes=cut)
            if profile is not None:
                return self._shape(self._extrude(profile, part.thickness_mm))
        elif (part.profile and part.profile.resolved
              and part.manufacturing_length_mm
              and self._has_section_dimensions(part)):
            # A raked end needs material to cut away. Extruding exactly the
            # length and then clipping only ever shortens the piece - half the
            # rake forms and the other half falls outside the solid, which read
            # as a cut at half the angle. So the blank is run long by the rake's
            # own reach and the planes are set back into it, leaving the
            # centreline exactly the length it should be.
            # Run the blank long only at an end that is actually cut. Extra steel
            # at a square end is never trimmed, and C11 - raked at the top, sawn
            # at the base - came out 19 mm long under its own baseplate.
            head, tail = self._rake_allowance(part)
            solid = self._extrude(self._section_profile(part),
                                  part.manufacturing_length_mm + head + tail,
                                  start=-head)
            clipped = self._clip_end_cuts(solid, part, shift=0.0)
            return self._shape(
                clipped, "CSG" if clipped is not solid else "SweptSolid")
        return None

    def _rake_allowance(self, part: Part) -> tuple[float, float]:
        """How far each raked end reaches beyond square, at the section's extremes.

        Per end, not one figure for both: a member raked at one end and sawn at
        the other needs the blank run long at the raked end only.
        """
        cuts = getattr(part.features, "end_cuts", None) or []
        depth = float(part.profile.depth_mm or 0.0) if part.profile else 0.0
        width = float(part.profile.width_mm or 0.0) if part.profile else 0.0
        if not cuts or depth <= 0:
            return (0.0, 0.0)

        def reach(end: str) -> float:
            # How far the plane runs past where it crosses the axis, at the
            # section's corners: a rake reaches half the depth over, a plan
            # skew half the width.
            out = 0.0
            for c in cuts:
                if c.end != end:
                    continue
                nx, ny, nz = c.normal
                if abs(nx) < 1e-9:
                    continue
                out = max(out, (abs(nz) * depth / 2.0 + abs(ny) * width / 2.0) / abs(nx))
            return out

        return (reach("START"), reach("FINISH"))

    def _part_elements(self, part: Part, asm_placement, asm: Assembly, sheet) -> list:
        """Local frame maps profile X->global Y, profile Y->global Z, extrusion->global X.

        Emits one IFC element per physical instance of the schedule row, so a
        quantity-2 plate appears twice in the model without duplicating the BOM row.
        """
        shape = self._part_geometry(part)
        placements = part.instance_placements or [part.placement_xyz or (0.0, 0.0, 0.0)]
        labels = part.instance_labels or [part.part_mark]
        notes = part.instance_notes or [""] * len(placements)
        default_frame = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0))
        frames = part.instance_axes or [default_frame] * len(placements)

        out = []
        for i, loc in enumerate(placements):
            label = labels[i] if i < len(labels) else f"{part.part_mark}-{i + 1:02d}"
            note = notes[i] if i < len(notes) else ""
            # One placement object shared by the element and its openings, so a
            # void is positioned in exactly the frame its host is placed in.
            axis, ref = frames[i] if i < len(frames) else default_frame
            placement = self._placement(asm_placement, location=loc, axis=axis, ref=ref)
            # A fitting carried at the origin has no solved station, and the
            # origin is not a guess at where it goes - on a column it is the
            # baseplate. Drawing it there puts steel through the base detail and
            # makes every weld near it unreadable, so the part is listed with its
            # schedule data and no solid until its position is known.
            unplaced = is_unplaced(part, i, on_a_member(asm))
            element = self.f.create_entity(
                part.ifc_class,
                GlobalId=_guid(), OwnerHistory=self.owner,
                Name=label,
                Description=(
                    f"{part.part_type} / "
                    f"{part.profile.designation if part.profile else UNRESOLVED}"
                    + (f" / {note}" if note else "")
                    + (" / POSITION UNRESOLVED - no geometry written" if unplaced else "")
                ),
                ObjectType=part.part_type,
                ObjectPlacement=placement,
                Representation=None if unplaced else shape,
                Tag=part.part_mark,
            )
            self._material(element, part)
            self._quantities(element, part)
            if part.part_type != "PLATE":
                self._member_openings(element, part, placement)
                self._member_copes(element, part, placement)
            self._write_psets(element, asm, part, sheet)
            if note:
                self._pset(element, "Pset_FabricationInstance", [
                    ("InstanceLabel", label, "label"),
                    ("InstanceNote", note, "label"),
                    ("InstanceOriginX", loc[0], "length"),
                    ("InstanceOriginY", loc[1], "length"),
                    ("InstanceOriginZ", loc[2], "length"),
                ])
            out.append(element)
        return out

    def _assembly_psets(self, element, asm: Assembly, sheet) -> None:
        prov = sheet.provenance
        self._pset(element, "Pset_FabricationManufacturingView", [
            ("ExchangeView", self.p.exchange_view, "label"),
            ("ExchangeViewVersion", "0.1", "label"),
            ("IfcSchema", self.schema, "label"),
            ("GeometryIntent", "Fabrication assembly envelope", "label"),
            ("SourceStatus", self.p.source_status, "label"),
            ("CoordinateSystem", self.p.coordinate_system, "label"),
            ("NCGenerationPolicy", self.p.nc_generation_policy, "label"),
        ])

        self._pset(element, "Pset_FabricationIdentity", [
            ("AssemblyMark", asm.assembly_mark, "label"),
            ("QuantityInProject", asm.quantity, "count"),
            ("DrawingNumber", prov.drawing_number, "label"),
            ("DrawingRevision", prov.drawing_revision, "label"),
            ("DrawingStatus", prov.drawing_status, "label"),
            ("DrawingDate", prov.drawing_date, "label"),
            ("SourceDocument", prov.source_file, "label"),
            ("SourceHash", prov.sha256, "label"),
            ("SourceModelSystem", prov.source_system, "label"),
        ])
        self._pset(element, "Pset_FabricationGeometry", [
            ("AssemblyOverallLength", asm.overall_length_mm, "length"),
            ("AssemblyMass", asm.total_mass_kg, "mass"),
            ("WeldCount", len(asm.welds), "count"),
            ("WeldTotalLength", round(sum(w.length_mm or 0.0 for w in asm.welds), 1)
             if asm.welds else None, "length"),
            ("AssemblyMassComputed", asm.total_mass_kg_computed, "mass"),
            ("SurfaceTreatment", asm.finish, "label"),
            ("GeometryStatus", "ASSEMBLY_ENVELOPE", "label"),
        ])
        self._pset(element, "Pset_FabricationNC", [
            ("NCReleaseState", asm.release_state.value, "label"),
            ("NCBlockReason", "; ".join(self.p.blockers) if self.p.blockers else None, "label"),
            ("NCReviewer", None, "label"),
        ])

    @staticmethod
    def _perpendicular(v):
        """Any unit vector perpendicular to v, for a placement's RefDirection."""
        vx, vy, vz = v
        other = (0.0, 0.0, 1.0) if abs(vz) < 0.9 else (1.0, 0.0, 0.0)
        cx = vy * other[2] - vz * other[1]
        cy = vz * other[0] - vx * other[2]
        cz = vx * other[1] - vy * other[0]
        n = math.sqrt(cx * cx + cy * cy + cz * cz) or 1.0
        return (cx / n, cy / n, cz / n)

    def _weld_solid(self, weld):
        """A fillet weld as its triangular section swept along the run.

        Leg x leg right triangle, extruded by the weld length. This is the shape
        a fillet actually occupies, so the weld shows as metal in the assembly
        view and its volume is measurable, rather than being an invisible point
        with properties hanging off it.
        """
        leg = weld.leg_z_mm or weld.throat_a_mm
        length = weld.length_mm
        if not leg or not length:
            return None
        if getattr(weld, "profile_kind", "FILLET") == "FLUSH_BEAD":
            # Laid over the joint line, not into a corner: an even radiused cap
            # straddling the line and standing proud of the flush surface. The
            # fabricator's own description - "a smooth radiused profile just
            # like with any flush surfaces".
            import math as _m
            a = float(leg)
            rise = a * 0.6
            r = (a * a + rise * rise) / (2.0 * rise)      # arc through both toes
            half = _m.asin(min(1.0, a / r))
            pts = [(-a, 0.0)]
            n_arc = 10
            for i in range(n_arc + 1):
                t = -half + (2.0 * half) * i / n_arc
                pts.append((r * _m.sin(t), r * _m.cos(t) - (r - rise)))
            pts.append((a, 0.0))
            pts.append((-a, 0.0))
        else:
            pts = [(0.0, 0.0), (float(leg), 0.0), (0.0, float(leg)), (0.0, 0.0)]
        profile = self.f.create_entity(
            "IfcArbitraryClosedProfileDef",
            ProfileType="AREA",
            ProfileName=f"Fillet-{leg:g}",
            OuterCurve=self.f.create_entity(
                "IfcPolyline",
                Points=[self.f.create_entity("IfcCartesianPoint", Coordinates=p) for p in pts],
            ),
        )
        return self.f.create_entity(
            "IfcExtrudedAreaSolid",
            SweptArea=profile,
            Position=self.f.create_entity(
                "IfcAxis2Placement3D",
                Location=self.f.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0)),
            ),
            ExtrudedDirection=self.f.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0)),
            Depth=float(length),
        )

    def _write_welds(self, assembly_element, asm: Assembly, asm_placement) -> list:
        """Welds as IfcFastener, the IFC2X3 construct for a weld.

        Geometry is deliberately omitted: a weld run's path is not reliably known
        from a drawing symbol, and an invented solid would read as measured. The
        size, length and type carry in Pset_FabricationWeld, which is what a
        take-off or a welding cell actually consumes.
        """
        out = []
        inside = build_material_tester(asm)
        for weld in asm.welds:
            centre = weld.xyz or (0.0, 0.0, 0.0)
            run = weld.direction or (1.0, 0.0, 0.0)
            length = weld.length_mm or 0.0
            # The recorded point is the middle of the run, so the swept solid
            # starts half a length back along it.
            loc = tuple(centre[i] - 0.5 * length * run[i] for i in range(3))
            # A model stores a weld as deposited metal interpenetrating the parts
            # it joins, which reads wrongly in an assembly view. The fillet is
            # rebuilt on the joint instead, with the free quadrant measured
            # against the assembly's own solids rather than assumed.
            leg = weld.leg_z_mm or weld.throat_a_mm or 0.0
            # Judge the quadrant at the run's *midpoint*: an endpoint often sits
            # on a corner where one of the two faces has already run out, which
            # reads as no contact even for a correctly placed weld.
            _run, ref, ref2, pen, touching, flush = orient_fillet(
                centre, run, weld.leg_axis or self._perpendicular(run),
                weld.leg_axis2, leg, inside,
            )
            # IFC derives local Y from Z x X, so the only way to honour both leg
            # signs is to let the sweep direction take the handedness they imply.
            # It comes back as the run or its reverse; when it reverses, the
            # solid starts from the other end of the run.
            if flush is not None:
                # The bead's own frame: local X runs across the joint in the
                # flush surface, local Y stands out of it. Nothing is buried, so
                # the quadrant verdict does not apply.
                weld.profile_kind = "FLUSH_BEAD"
                pen, touching = 0.0, True
                ref2 = tuple(float(v) for v in flush)
                ref = (run[1] * ref2[2] - run[2] * ref2[1],
                       run[2] * ref2[0] - run[0] * ref2[2],
                       run[0] * ref2[1] - run[1] * ref2[0])
            axis = (ref[1] * ref2[2] - ref[2] * ref2[1],
                    ref[2] * ref2[0] - ref[0] * ref2[2],
                    ref[0] * ref2[1] - ref[1] * ref2[0])
            loc = tuple(centre[i] - 0.5 * length * axis[i] for i in range(3))
            weld.penetration_fraction = round(pen, 4)
            # No free quadrant means the weld cannot be laid on this joint from
            # what is modelled - usually a crowded connection or a position the
            # source placed inside a part. Say so rather than ship a weld buried
            # in the steel.
            weld.in_contact = touching
            if pen > 0.01 or not touching:
                weld.validation_status = ReleaseState.REVIEW_REQUIRED
            solid = self._weld_solid(weld)
            brep = None
            element = self.f.create_entity(
                "IfcFastener",
                GlobalId=_guid(), OwnerHistory=self.owner,
                Name=f"Weld-{weld.weld_id}",
                Description=(
                    f"{weld.weld_type} fillet"
                    + (f" a={weld.throat_a_mm:g}" if weld.throat_a_mm else "")
                    + (f" z={weld.leg_z_mm:g}" if weld.leg_z_mm else "")
                    + (f" l={weld.length_mm:g}" if weld.length_mm else "")
                ),
                ObjectType="WELD",
                ObjectPlacement=self._placement(
                    asm_placement, location=loc, axis=axis, ref=ref),
                Representation=self._shape(solid) if solid is not None else None,
                Tag=weld.weld_id,
            )
            self._pset(element, "Pset_FabricationWeld", [
                ("WeldID", weld.weld_id, "label"),
                ("WeldType", weld.weld_type, "label"),
                ("ThroatThickness_a", weld.throat_a_mm, "length"),
                ("LegLength_z", weld.leg_z_mm, "length"),
                ("WeldLength", weld.length_mm, "length"),
                ("Intermittent", "TRUE" if weld.intermittent else "FALSE", "label"),
                ("Staggered", "TRUE" if weld.staggered else "FALSE", "label"),
                ("Pitch", weld.pitch_mm, "length"),
                ("SegmentCount", weld.count, "count"),
                ("WeldStandard", weld.standard, "label"),
                ("SourceOfRecord", weld.source, "label"),
                ("GeometrySource",
                 "FLUSH_BEAD_OVER_THE_JOINT"
                 if getattr(weld, "profile_kind", "FILLET") == "FLUSH_BEAD"
                 else "FILLET_ON_JOINT", "label"),
                ("PenetrationFraction", weld.penetration_fraction, "real"),
                ("InContactWithBothParts", "TRUE" if weld.in_contact else "FALSE", "label"),
                ("GeometryCheck",
                 "ON_JOINT" if ((weld.penetration_fraction or 0) <= 0.01 and weld.in_contact)
                 else ("NOT_TOUCHING_REVIEW_REQUIRED" if weld.in_contact is False
                       else "PENETRATES_PART_REVIEW_REQUIRED"), "label"),
                ("ValidationStatus", weld.validation_status.value, "label"),
            ])
            out.append(element)
        return out

    # ------------------------------------------------------------------
    @staticmethod
    def _is_assembly(asm, sheet) -> bool:
        """Whether this is a thing somebody builds, or just a row of parts.

        An ``IfcElementAssembly`` says "these pieces are welded or bolted into
        one item that leaves the shop together". Two cases in the model are
        not that and were being written as one anyway:

        **The sheet.** A drawing that details twenty loose angles has them all
        under its own number, so the IFC claimed every angle belonged to an
        assembly called 00007662 - which is a drawing, not a thing anybody
        builds.

        **A single piece.** SP6 is one plate. Wrapping it in an assembly of
        one adds a level of nesting that says nothing and has to be clicked
        through in every viewer.

        Loose parts stay standalone and are grouped by the project number
        instead, which is the only thing they genuinely have in common.
        """
        mark = (asm.assembly_mark or "").strip()
        if mark and mark == (sheet.sheet_id or "").strip():
            return False
        pieces = [p for p in asm.parts if not p.parent_mark]
        if len(asm.parts) <= 1:
            return False
        return len(pieces) > 1 or any(p.parent_mark for p in asm.parts)

    def _group_loose(self, loose: list) -> None:
        """Gather the standalone parts under the project number.

        Not an assembly and not a spatial storey: an ``IfcGroup`` says these
        belong together administratively without claiming they are assembled
        together, which is exactly the relationship a job number describes.
        """
        if not loose:
            return
        name = (self.p.project_number or self.p.project_name or "").strip()
        if not name:
            # Standalone is still right - they are loose parts and they are
            # written as such. They simply have nothing to be grouped by, and
            # saying so beats grouping them under the drawing number, which
            # would claim they belong to a thing nobody builds.
            self.p.warnings.append(
                f"LOOSE_PARTS_UNGROUPED: {len(loose)} standalone part(s) are "
                f"written in their own right, but the title block gives no "
                f"project number to group them by")
            return
        group = self.f.create_entity(
            "IfcGroup", GlobalId=_guid(), OwnerHistory=self.owner,
            Name=name, Description="Loose parts on this project - standalone "
                                   "items, grouped by project number only")
        self.f.create_entity(
            "IfcRelAssignsToGroup", GlobalId=_guid(), OwnerHistory=self.owner,
            Name="ProjectLooseParts", RelatedObjects=loose, RelatingGroup=group)

    def build(self) -> ifcopenshell.file:
        elements, standalone = [], []
        for sheet in self.p.sheets:
            for asm in sheet.assemblies:
                asm_placement = self._placement(self.storey.ObjectPlacement)
                real = self._is_assembly(asm, sheet)
                assembly = None
                if real:
                    assembly = self.f.create_entity(
                        "IfcElementAssembly",
                        GlobalId=_guid(), OwnerHistory=self.owner,
                        Name=asm.assembly_mark,
                        Description=f"Fabrication assembly {asm.assembly_mark}",
                        ObjectPlacement=asm_placement,
                        Tag=asm.assembly_mark,
                        AssemblyPlace="FACTORY",
                        PredefinedType="NOTDEFINED",
                    )
                    self._assembly_psets(assembly, asm, sheet)

                # A part that holds other parts is a sub-assembly, and IFC says
                # so with a nested IfcElementAssembly rather than a flat list.
                # The parent keeps the material its own label names - on 576
                # the main plate - so that element goes inside the nest with
                # its children rather than beside it.
                children: dict[str, list] = {}
                for p in asm.parts:
                    if p.parent_mark:
                        children.setdefault(p.parent_mark, []).append(p)

                # ``loose`` are the elements the assembly aggregates directly;
                # ``held`` are the ones a nest aggregates, and an element must
                # appear under exactly one parent.
                loose, nested, nests = [], [], []
                for p in asm.parts:
                    if p.parent_mark:
                        continue                  # written inside its parent
                    own = self._part_elements(p, asm_placement, asm, sheet)
                    kids = children.get(p.part_mark)
                    if not kids:
                        loose.extend(own)
                        continue
                    inner = list(own)
                    for c in kids:
                        inner.extend(
                            self._part_elements(c, asm_placement, asm, sheet))
                    nest = self.f.create_entity(
                        "IfcElementAssembly",
                        GlobalId=_guid(), OwnerHistory=self.owner,
                        Name=p.part_mark,
                        Description=f"Sub-assembly {p.part_mark} of "
                                    f"{asm.assembly_mark}",
                        ObjectPlacement=asm_placement,
                        Tag=p.part_mark, AssemblyPlace="FACTORY",
                        PredefinedType="NOTDEFINED",
                    )
                    self._aggregate(nest, inner, f"{p.part_mark}Parts")
                    nests.append(nest)
                    nested.extend(inner)

                welds = self._write_welds(assembly or self.storey, asm,
                                          asm_placement)
                # What goes into the storey is what sits there in its own
                # right. An element aggregated into an assembly belongs to
                # the assembly and must NOT also be contained in the spatial
                # structure: IFC allows an element exactly one parent, and
                # the loop above says so in as many words.
                #
                # Both were being written. K323 came out with its 46 parts
                # aggregated into the assembly *and* listed in the storey
                # beside it, so a viewer walking the spatial tree found 46
                # loose pieces next to an assembly instead of an assembly
                # containing 46 pieces - the parts were all there, correctly
                # placed, and the thing simply did not read as one object.
                if real:
                    if loose or nests or welds:
                        self._aggregate(assembly, loose + nests + welds,
                                        f"{asm.assembly_mark}Parts")
                    # The assembly alone. Its children reach the storey
                    # through it.
                    elements.append(assembly)
                else:
                    # Standalone: placed in the structure in its own right and
                    # gathered under the project number, never nested inside
                    # an assembly that does not exist.
                    standalone.extend(loose + nests + welds)
                    elements.extend(nests)
                    elements.extend(loose)
                    elements.extend(welds)
                # ``nested`` is never listed either way: those elements are
                # aggregated into a sub-assembly, which is itself aggregated
                # or contained, so they already have their one parent.

        self._group_loose(standalone)
        elements = list(dict.fromkeys(elements))
        if elements:
            self.f.create_entity(
                "IfcRelContainedInSpatialStructure",
                GlobalId=_guid(), OwnerHistory=self.owner,
                Name="FabricationContents",
                RelatedElements=elements,
                RelatingStructure=self.storey,
            )
        return self.f

    def write(self, path: str | Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.f.write(str(path))
        return path
