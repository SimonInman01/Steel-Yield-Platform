"""Stage 1 - native PDF extraction.

Builds the source-object index. Every engineering datum produced downstream
must cite one or more of these IDs. Native vectors are read directly; the page
is never rasterised here.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable

import pymupdf

# PDF renders a circle as four cubic Beziers; a 3/4 arc uses three, etc.
_CIRCLE_ROUNDNESS_TOL = 0.08


@dataclass
class TextObj:
    id: str
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    size: float
    font: str
    dir: tuple[float, float]

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2.0

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2.0

    @property
    def vertical(self) -> bool:
        return abs(self.dir[1]) > abs(self.dir[0])


@dataclass
class LineObj:
    id: str
    x0: float
    y0: float
    x1: float
    y1: float
    width: float = 0.0
    # The stroke's dash pattern, exactly as the page states it. A detailer draws
    # what is on the side being viewed as a solid line and what is behind as a
    # chain dot, so this is the sheet saying which face a fitting sits on - the
    # one fact no dimension gives.
    dashes: str = ""
    # The stroke colour, exactly as the page states it, or None where the page
    # sets none. A Tekla sheet draws the part outline in black and everything
    # that talks *about* the part - dimension lines, extension lines, centre
    # lines, section arrows - in its own colour, so this is what separates a
    # contour cut from a dimension that happens to run along one. Without it a
    # 105 mm dimension line at a flange face reads exactly like a 105 mm cope.
    colour: tuple[float, float, float] | None = None

    @property
    def is_contour(self) -> bool:
        """Black, or no colour set: the part outline rather than an annotation."""
        c = self.colour
        return c is None or max(c) <= 0.12

    @property
    def hidden(self) -> bool:
        """Drawn as a chain dot: the feature is behind, not on the viewed side."""
        d = (self.dashes or "").strip()
        return bool(d) and d not in ("[] 0", "[]0", "[ ] 0")

    @property
    def length(self) -> float:
        return math.hypot(self.x1 - self.x0, self.y1 - self.y0)

    @property
    def horizontal(self) -> bool:
        return abs(self.y1 - self.y0) < 0.5 and self.length > 0.5

    @property
    def vertical(self) -> bool:
        return abs(self.x1 - self.x0) < 0.5 and self.length > 0.5


@dataclass
class CircleObj:
    id: str
    cx: float
    cy: float
    r: float
    n_curves: int
    closed: bool

    @property
    def d(self) -> float:
        return 2.0 * self.r


@dataclass
class SourceIndex:
    page_rect: tuple[float, float, float, float]
    texts: list[TextObj] = field(default_factory=list)
    lines: list[LineObj] = field(default_factory=list)
    circles: list[CircleObj] = field(default_factory=list)
    #: Filled round marks, (cx, cy, r): drilled holes drawn solid, and the dots a
    #: dimension puts on each point it measures. Kept apart from ``circles`` so
    #: no reader built on those sees anything new.
    dots: list[tuple[float, float, float]] = field(default_factory=list)
    images: int = 0

    def by_id(self, oid: str):
        for coll in (self.texts, self.lines, self.circles):
            for o in coll:
                if o.id == oid:
                    return o
        return None

    def texts_in(self, x0: float, y0: float, x1: float, y1: float) -> list[TextObj]:
        return [t for t in self.texts if x0 <= t.cx <= x1 and y0 <= t.cy <= y1]

    def lines_in(self, x0: float, y0: float, x1: float, y1: float) -> list[LineObj]:
        out = []
        for l in self.lines:
            if (x0 <= l.x0 <= x1 and y0 <= l.y0 <= y1) and (x0 <= l.x1 <= x1 and y0 <= l.y1 <= y1):
                out.append(l)
        return out

    def circles_in(self, x0: float, y0: float, x1: float, y1: float) -> list[CircleObj]:
        return [c for c in self.circles if x0 <= c.cx <= x1 and y0 <= c.cy <= y1]

    def summary(self) -> dict:
        return {
            "text_objects": len(self.texts),
            "line_objects": len(self.lines),
            "circle_objects": len(self.circles),
            "image_objects": self.images,
        }


def _extract_text(page: pymupdf.Page) -> list[TextObj]:
    out: list[TextObj] = []
    raw = page.get_text("dict")
    n = 0
    for block in raw["blocks"]:
        if block.get("type") != 0:
            continue
        for line in block["lines"]:
            direction = tuple(line.get("dir", (1.0, 0.0)))
            for span in line["spans"]:
                txt = span.get("text", "")
                if not txt.strip():
                    continue
                n += 1
                x0, y0, x1, y1 = span["bbox"]
                out.append(
                    TextObj(
                        id=f"text_{n:04d}",
                        text=txt,
                        x0=x0, y0=y0, x1=x1, y1=y1,
                        size=round(span.get("size", 0.0), 2),
                        font=span.get("font", ""),
                        dir=direction,
                    )
                )
    return out


def _circle_from_path(path: dict) -> tuple[float, float, float] | None:
    """Return (cx, cy, r) when a curve-only path is round within tolerance."""
    items = path["items"]
    if len(items) < 2 or not all(it[0] == "c" for it in items):
        return None
    rect = path["rect"]
    w, h = rect.width, rect.height
    if w <= 0 or h <= 0:
        return None
    if abs(w - h) / max(w, h) > _CIRCLE_ROUNDNESS_TOL:
        return None
    return ((rect.x0 + rect.x1) / 2.0, (rect.y0 + rect.y1) / 2.0, (w + h) / 4.0)


def _dot(path: dict) -> tuple[float, float, float] | None:
    """A filled round mark. A dimension dot is drawn as a hair of line and four
    arcs, so a leading line no longer than the mark itself is allowed."""
    if not path.get("fill") or path.get("type") not in ("f", "fs"):
        return None
    items = path["items"]
    curves = [it for it in items if it[0] == "c"]
    if len(curves) < 3 or any(it[0] not in ("c", "l") for it in items):
        return None
    rect = path["rect"]
    w, h = rect.width, rect.height
    if not (0 < w < 30 and 0 < h < 30) or abs(w - h) / max(w, h) > 0.15:
        return None
    if any(it[0] == "l" and abs(it[1].x - it[2].x) + abs(it[1].y - it[2].y) > max(w, h)
           for it in items):
        return None
    return ((rect.x0 + rect.x1) / 2.0, (rect.y0 + rect.y1) / 2.0, (w + h) / 4.0)


def _extract_paths(page: pymupdf.Page, dots: list | None = None) -> tuple[list[LineObj], list[CircleObj]]:
    lines: list[LineObj] = []
    circles: list[CircleObj] = []
    nl = nc = 0
    for path in page.get_drawings():
        if dots is not None:
            d = _dot(path)
            if d:
                dots.append(d)
        circ = _circle_from_path(path)
        if circ is not None:
            nc += 1
            cx, cy, r = circ
            circles.append(
                CircleObj(
                    id=f"circle_{nc:04d}",
                    cx=cx, cy=cy, r=r,
                    n_curves=len(path["items"]),
                    closed=bool(path.get("closePath")) or len(path["items"]) >= 4,
                )
            )
            continue
        width = path.get("width") or 0.0
        dashes = path.get("dashes") or ""
        colour = path.get("color")
        for it in path["items"]:
            if it[0] != "l":
                continue
            a, b = it[1], it[2]
            if abs(a.x - b.x) < 1e-9 and abs(a.y - b.y) < 1e-9:
                continue  # degenerate
            nl += 1
            lines.append(LineObj(id=f"line_{nl:04d}", x0=a.x, y0=a.y, x1=b.x, y1=b.y,
                                 width=width, dashes=dashes,
                                 colour=tuple(colour) if colour else None))
    return lines, circles


def extract(page: pymupdf.Page) -> SourceIndex:
    dots: list = []
    lines, circles = _extract_paths(page, dots)
    r = page.rect
    return SourceIndex(
        page_rect=(r.x0, r.y0, r.x1, r.y1),
        texts=_extract_text(page),
        lines=lines,
        circles=circles,
        dots=dots,
        images=len(page.get_images(full=True)),
    )


def cluster_circles(circles: Iterable[CircleObj], rel_tol: float = 0.02) -> dict[float, list[CircleObj]]:
    """Group circles by radius so a hole pattern reads as one diameter family."""
    groups: dict[float, list[CircleObj]] = {}
    for c in sorted(circles, key=lambda z: z.r):
        for key in groups:
            if abs(c.r - key) / max(c.r, key) <= rel_tol:
                groups[key].append(c)
                break
        else:
            groups[c.r] = [c]
    return groups
