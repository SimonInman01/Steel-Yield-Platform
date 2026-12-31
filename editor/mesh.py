"""The model as triangles, for the 3D view.

The geometry kernel is already in the bundle and already builds our own
output: a 52-part assembly tessellates in about two seconds. This turns that
into something a page can draw.

**One mesh per part, not per instance.** The writer makes a single
representation per schedule row and places it once per piece, so eight
copies of a cleat share one ``geometry.id``. Sending the triangles once and
a 4x4 per instance is the difference between a page that opens and one that
does not - on SC34 Wieżyczka it is 164 instances built from 52 meshes.

**Hold the shape object.** ``create_shape(s, el).geometry`` frees the shape
the instant the expression ends and hands back a buffer into freed memory,
which reads as zero vertices for everything. It cost me a wrong conclusion -
that our IFC did not tessellate at all - before the lifetime was the answer.
Bind it to a name and keep it alive while the arrays are copied.

Coordinates are rounded to a tenth of a millimetre. These drawings are read
to half a millimetre at best and the rounding roughly halves the payload.
"""

from __future__ import annotations

import math
from pathlib import Path

#: The kernel hands back **metres**, whatever the file's own length unit
#: says, so everything is scaled to millimetres on the way out. Rounding a
#: metre value to one decimal place quantises the model to 100 mm: F1101's
#: 550 mm length came back as a bounding box from 0.0 to 0.0, which is a
#: plate of no size at all and would have drawn as nothing.
TO_MM = 1000.0

#: Coordinates are written to this many decimal places, in millimetres.
PLACES = 1

#: Refuse to build anything larger than this. A page that will not open is
#: worse than one with no 3D in it, and the caller is told which it got.
MAX_TRIANGLES = 400_000


def _round(v: float) -> float:
    """Millimetres, to a tenth. The input is metres."""
    r = round(float(v) * TO_MM, PLACES)
    return 0.0 if r == 0 else r


def _plain(v: float) -> float:
    """A number that is already dimensionless - a matrix rotation term."""
    r = round(float(v), 6)
    return 0.0 if r == 0 else r


def _prism(points, thickness: float):
    """A flat part swept through its thickness: verts and triangle indices.

    Fan-triangulated from the first corner, which is sound for the convex
    and mildly concave outlines a plate has and costs nothing to compute.
    """
    ring = [(float(x), float(y)) for x, y in points]
    if len(ring) > 1 and abs(ring[0][0] - ring[-1][0]) < 1e-9             and abs(ring[0][1] - ring[-1][1]) < 1e-9:
        ring.pop()
    if len(ring) < 3 or thickness <= 0:
        return None
    t = float(thickness)
    verts: list[float] = []
    for x, y in ring:
        verts += [x, y, 0.0]
    for x, y in ring:
        verts += [x, y, t]
    n = len(ring)
    faces: list[int] = []
    for i in range(1, n - 1):                       # the two flat faces
        faces += [0, i, i + 1]
        faces += [n, n + i + 1, n + i]
    for i in range(n):                              # and the edge band
        j = (i + 1) % n
        faces += [i, n + i, n + j, i, n + j, j]
    return verts, faces


def nominal(parts, start_at: float = 0.0) -> dict:
    """Unplaced parts, laid on a rack so they can be seen.

    The writer refuses a solid to a part whose position was never solved,
    and it is right to: on an assembly the origin is the baseplate, and
    steel drawn there sits through the base detail. That rule is correct for
    the model and unhelpful for looking at one - K323 writes sixteen pieces
    and not one of them can be seen.

    So the rack is built **here, for the view only**, and every piece from it
    is flagged ``nominal`` so the page can say so. It is not an erection
    position, it is never written to the IFC, and nothing downstream reads
    it. The same distinction ``eltel_sheet.lay_out`` makes, kept on the
    viewing side of the line because on an assembly drawing an unsolved
    position is a reading failure and racking it in the model would hide
    that behind a picture.
    """
    meshes: dict[str, dict] = {}
    instances: list[dict] = []
    lo = [math.inf] * 3
    hi = [-math.inf] * 3
    y = start_at
    for part in sorted(parts, key=lambda p: -(getattr(p, "length_mm", 0) or 0)):
        thickness = getattr(part, "thickness_mm", None)
        contour = next((c for c in (getattr(part, "contours", None) or [])
                        if (c.get("points") if isinstance(c, dict) else None)),
                       None)
        points = contour.get("points") if contour else None
        length = float(getattr(part, "length_mm", 0) or 0)
        width = float(getattr(part, "width_mm", 0) or 0)
        if not points and length and width:
            points = [(0.0, 0.0), (length, 0.0), (length, width), (0.0, width)]
        if not points or not thickness:
            continue
        got = _prism(points, thickness)
        if got is None:
            continue
        verts, faces = got
        key = f"nominal-{part.part_mark}"
        meshes[key] = {"v": [round(v, PLACES) for v in verts], "f": faces,
                       "n": None}
        across = max((p[1] for p in points), default=100.0) or 100.0
        y += across + 120.0
        m = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0.0, round(y, PLACES), 0.0, 1]
        instances.append({"g": key, "m": m, "id": part.part_mark,
                          "name": part.part_mark, "kind": "nominal",
                          "nominal": True})
        for i in range(0, len(verts), 3):
            for axis, value in enumerate((verts[i] + m[12], verts[i + 1] + m[13],
                                          verts[i + 2] + m[14])):
                lo[axis] = min(lo[axis], value)
                hi[axis] = max(hi[axis], value)
    if not instances:
        return {}
    return {"meshes": meshes, "instances": instances,
            "bbox": [round(v, PLACES) for v in lo + hi]}


def build(ifc_path, max_triangles: int = MAX_TRIANGLES) -> dict:
    """Meshes and instances for every element that has geometry.

    Returns ``{"meshes": {...}, "instances": [...], "bbox": [...], "why": str}``
    and never raises: a page without a 3D view is a page, and a traceback
    out of the geometry kernel is not.
    """
    try:
        import ifcopenshell
        import ifcopenshell.geom
    except Exception as exc:                                # noqa: BLE001
        return _empty(f"the geometry kernel is not available: {exc}")

    try:
        model = ifcopenshell.open(str(Path(ifc_path)))
    except Exception as exc:                                # noqa: BLE001
        return _empty(f"the model could not be opened: {exc}")

    settings = ifcopenshell.geom.settings()
    meshes: dict[str, dict] = {}
    instances: list[dict] = []
    lo = [math.inf] * 3
    hi = [-math.inf] * 3
    triangles = 0
    skipped = 0

    for element in model.by_type("IfcProduct"):
        if not getattr(element, "Representation", None):
            continue
        if element.is_a("IfcOpeningElement"):
            continue                       # the void, not the steel
        try:
            shape = ifcopenshell.geom.create_shape(settings, element)
        except Exception:                                   # noqa: BLE001
            skipped += 1
            continue
        geometry = shape.geometry           # shape stays alive for this block
        verts = list(geometry.verts)
        faces = list(geometry.faces)
        if not verts or not faces:
            skipped += 1
            continue

        key = str(geometry.id)
        if key not in meshes:
            triangles += len(faces) // 3
            if triangles > max_triangles:
                return _empty(
                    f"the model is {triangles:,} triangles, past the "
                    f"{max_triangles:,} this page will draw")
            meshes[key] = {
                "v": [_round(x) for x in verts],
                "f": faces,
                # Normals are directions, not lengths: scaling them to
                # millimetres would be meaningless and they are already unit.
                "n": [_plain(x) for x in geometry.normals] or None,
            }

        matrix = list(getattr(shape.transformation, "matrix", ())) or None
        if matrix and len(matrix) == 16:
            # Column-major: the first twelve are rotation, the last four the
            # translation and the homogeneous row. Only the translation is a
            # length, so only it is scaled.
            m = [_plain(x) for x in matrix[:12]] +                 [_round(matrix[12]), _round(matrix[13]), _round(matrix[14]),
                 _plain(matrix[15])]
        else:
            m = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
        instances.append({
            "g": key, "m": m,
            "id": getattr(element, "Tag", None) or element.Name or "",
            "name": element.Name or "",
            "kind": element.is_a(),
        })

        # The box, in world space, so the view can frame the whole job.
        mesh = meshes[key]["v"]
        for i in range(0, len(mesh), 3):
            x, y, z = mesh[i], mesh[i + 1], mesh[i + 2]
            wx = m[0] * x + m[4] * y + m[8] * z + m[12]
            wy = m[1] * x + m[5] * y + m[9] * z + m[13]
            wz = m[2] * x + m[6] * y + m[10] * z + m[14]
            for axis, value in enumerate((wx, wy, wz)):
                lo[axis] = min(lo[axis], value)
                hi[axis] = max(hi[axis], value)

    if not instances:
        return _empty("nothing in this model has geometry to draw")
    return {
        "meshes": meshes, "instances": instances,
        # Already millimetres: these came out of the scaled vertices and the
        # scaled translation, so rounding them with _round would convert a
        # second time and report a 6 m beam as 6 km.
        "bbox": [round(v, PLACES) for v in lo + hi],
        "triangles": triangles,
        "why": (f"{len(instances)} piece(s) from {len(meshes)} mesh(es), "
                f"{triangles:,} triangles"
                + (f"; {skipped} element(s) had no geometry" if skipped else "")),
    }


def _empty(why: str) -> dict:
    return {"meshes": {}, "instances": [], "bbox": [0, 0, 0, 0, 0, 0],
            "triangles": 0, "why": why}
