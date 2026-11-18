"""Stage 2 - layout and view segmentation.

Finds the sheet frame, the title-block band, labelled views, and key/value pairs.

View membership is decided by *horizontal overlap plus nearest label below*, not
by raw nearest-distance, so a dimension chain sitting between two views is not
silently captured by the wrong one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .pdf_vector import LineObj, SourceIndex, TextObj

VIEW_LABELS = {
    "bovenaanzicht": "TOP",
    "vooraanzicht": "FRONT",
    "onderaanzicht": "BOTTOM",
    "zijaanzicht": "SIDE",
    "achteraanzicht": "REAR",
    "top view": "TOP",
    "front view": "FRONT",
    "side view": "SIDE",
    "plan": "TOP",
    "elevation": "FRONT",
}
_SECTION_LABEL_RE = re.compile(r"^\s*([A-Z])\s*[-–—]\s*([A-Z])\s*$")

# Label text that introduces a value elsewhere in the title block.
_KEYVALUE_RE = re.compile(r"^(?P<key>[^:]{2,60}):\s*$")

# Title-block label vocabulary (Dutch / English), lowercased. Used to recognise
# title-block content anywhere on the sheet - a section view may overlap the
# title block band vertically, so a y threshold cannot separate them.
TB_KEYS: dict[str, tuple[str, ...]] = {
    "assembly_mark": ("merk", "mark", "assembly", "assembly mark"),
    "overall_length": ("lengte (mm)", "lengte", "length (mm)", "length", "overall length"),
    "assembly_qty": ("aantal", "quantity", "qty", "number off"),
    "finish": ("conservering", "finish", "surface treatment", "coating"),
    "status": ("status", "drawing status"),
    "drawing_number": ("tekening", "drawing", "drawing no", "drawing number", "dwg"),
    "revision": ("revisie", "revision", "rev", "wijziging"),
    "date": ("datum", "date"),
    "drawn_by": ("getekend", "drawn", "drawn by", "getekend door"),
    "scale": ("schaal", "scale"),
    "sheet_format": ("formaat", "format", "sheet size"),
    "project_number": ("project", "project no", "projectnummer", "werknummer"),
    "project_name": ("werk", "project name", "works"),
    "client": ("opdrachtgever", "client", "customer"),
    "execution_class": ("uitvoeringsklasse", "execution class", "exc"),
    "tolerance_class": ("functionele tolerantie klasse", "tolerance class"),
    "subject": ("onderwerp", "subject"),
    "projection": ("projectie", "projection"),
}
_ALL_TB_SPELLINGS = {s for v in TB_KEYS.values() for s in v}


@dataclass
class View:
    view_id: str
    kind: str                 # TOP / FRONT / SECTION / DETAIL / UNKNOWN
    label: str
    label_bbox: tuple[float, float, float, float]
    line_ids: list[str] = field(default_factory=list)
    circle_ids: list[str] = field(default_factory=list)
    text_ids: list[str] = field(default_factory=list)
    bbox: tuple[float, float, float, float] | None = None

    def to_dict(self) -> dict:
        return {
            "view_id": self.view_id,
            "kind": self.kind,
            "label": self.label,
            "bbox": self.bbox,
            "line_count": len(self.line_ids),
            "circle_count": len(self.circle_ids),
            "text_count": len(self.text_ids),
        }


@dataclass
class Layout:
    frame: tuple[float, float, float, float] | None
    title_block: tuple[float, float, float, float] | None
    # Everything below the lowest view: the title block plus any note panels that
    # sit above its top rule. Key/value and note harvesting use this wider zone;
    # schedule detection uses the strict title block.
    annotation_zone: tuple[float, float, float, float] | None = None
    views: list[View] = field(default_factory=list)
    key_values: dict[str, str] = field(default_factory=dict)
    key_value_evidence: dict[str, list[str]] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    note_ids: list[str] = field(default_factory=list)
    # Text consumed as title block / schedule / notes - excluded from dimensions.
    title_block_text_ids: set[str] = field(default_factory=set)

    def view_of(self, x: float, y: float) -> str | None:
        for v in self.views:
            if v.bbox and v.bbox[0] <= x <= v.bbox[2] and v.bbox[1] <= y <= v.bbox[3]:
                return v.view_id
        return None


#: How much of the page a drawing border spans. The sheet edge and the
#: border both clear this; a beam drawn nearly full width does not.
FRAME_SPAN = 0.95


def detect_frame(idx: SourceIndex) -> tuple[float, float, float, float] | None:
    """Innermost full-width/full-height rectangle - the drawing border."""
    px0, py0, px1, py1 = idx.page_rect
    pw, ph = px1 - px0, py1 - py0
    # A border frames the sheet, so its rules run within a few percent of the
    # page. Content never does - and at 80% it did: B31's IPE300 is 3810 mm at
    # 1:10, which draws 3057 pt across a 3370 pt page, so the beam's own flanges
    # were taken for the border and the frame came out a 121 pt sliver. Its
    # elevation and its A-A fell outside it and were never built, which is why
    # six fully dimensioned holes went missing. AN1 lost its elevation the same
    # way, to the 6125 overall dimension line.
    h = [l for l in idx.lines if l.horizontal and l.length > FRAME_SPAN * pw]
    v = [l for l in idx.lines if l.vertical and l.length > FRAME_SPAN * ph]
    if not h or not v:
        return None
    tops = sorted({round(l.y0, 2) for l in h})
    lefts = sorted({round(l.x0, 2) for l in v})
    # Innermost border: largest top, smallest bottom, largest left, smallest right.
    y0 = max(t for t in tops if t < py0 + ph / 2)
    y1 = min(t for t in tops if t > py0 + ph / 2)
    x0 = max(t for t in lefts if t < px0 + pw / 2)
    x1 = min(t for t in lefts if t > px0 + pw / 2)
    return (x0, y0, x1, y1)


def detect_title_block(idx: SourceIndex, frame: tuple[float, float, float, float] | None,
                       view_labels: list[TextObj] | None = None
                       ) -> tuple[float, float, float, float] | None:
    """Bottom band of the frame holding the title block, schedule and notes.

    Anchored to the *view labels*: the band starts at the highest long horizontal
    rule that lies below every labelled view. Keying off long rules alone would
    catch the overall dimension line under the lowest view and swallow that view;
    keying off panel walls alone misses templates whose panels are drawn as
    separate segments.
    """
    if not frame:
        return None
    fx0, fy0, fx1, fy1 = frame
    fh, fw = fy1 - fy0, fx1 - fx0

    floor = fy0
    if view_labels:
        floor = max(t.y1 for t in view_labels) + 0.005 * fh
    else:
        floor = fy1 - 0.25 * fh

    rules = [
        l.y0 for l in idx.lines
        if l.horizontal and l.length > 0.15 * fw and floor <= l.y0 < fy1 - 1.0
    ]
    if rules:
        return (fx0, min(rules), fx1, fy1)

    # No rule below the lowest view: fall back to text that sits under it.
    below = [t.y0 for t in idx.texts if t.cy > floor]
    return (fx0, min(below) - 0.01 * fh, fx1, fy1) if below else None


def _is_view_label(t: TextObj) -> tuple[str, str] | None:
    s = t.text.strip()
    low = s.lower().strip(": ")
    from .notation import active

    kind = active().view_kind(low) or VIEW_LABELS.get(low)
    if kind:
        return kind, s
    m = _SECTION_LABEL_RE.match(s)
    if m and m.group(1) == m.group(2) or (m and m.group(1) != m.group(2)):
        return "SECTION", s
    return None


def find_view_labels(idx: SourceIndex, frame, exclude_below: float | None = None
                     ) -> list[tuple[str, str, TextObj]]:
    """View labels from the controlled vocabulary. Independent of the title block,
    so the title block can be anchored to them rather than the other way round."""
    out: list[tuple[str, str, TextObj]] = []
    fy1 = frame[3] if frame else 1e9
    for t in idx.texts:
        if t.cy >= fy1:
            continue
        if exclude_below is not None and t.cy >= exclude_below:
            continue
        hit = _is_view_label(t)
        if hit:
            out.append((hit[0], hit[1], t))
    return out


def detect_views(idx: SourceIndex, frame, title_block,
                 labels: list[tuple[str, str, TextObj]] | None = None,
                 overlap_margin: float = 200.0,
                 exclude_ids: set[str] | None = None) -> list[View]:
    """Assign geometry to labelled views.

    A section view may sit low enough to overlap the title-block band, so views
    are not cut off at it. Instead, sheet furniture is excluded explicitly:
    border lines and any text already claimed as title-block content.
    """
    exclude_ids = exclude_ids or set()
    if labels is None:
        labels = find_view_labels(idx, frame)

    views = [
        View(view_id=f"view_{i + 1:03d}", kind=kind, label=label,
             label_bbox=(t.x0, t.y0, t.x1, t.y1))
        for i, (kind, label, t) in enumerate(labels)
    ]
    if not views:
        return views

    def pick(gx0: float, gx1: float, gy: float) -> View | None:
        best, best_cost = None, None
        for v, (_, _, t) in zip(views, labels):
            lx0, lx1 = t.x0 - overlap_margin, t.x1 + overlap_margin
            if gx1 < lx0 or gx0 > lx1:      # no horizontal overlap -> not this view
                continue
            if t.cy <= gy:                  # label must sit below its view
                continue
            cost = t.cy - gy
            if best_cost is None or cost < best_cost:
                best, best_cost = v, cost
        return best

    def inside_frame(x0: float, y0: float, x1: float, y1: float, inset: float = 2.0) -> bool:
        if not frame:
            return True
        fx0, fy0, fx1, fy1 = frame
        return (x0 >= fx0 + inset and x1 <= fx1 - inset
                and y0 >= fy0 + inset and y1 <= fy1 - inset)

    for l in idx.lines:
        lx0, lx1 = sorted((l.x0, l.x1))
        ly0, ly1 = sorted((l.y0, l.y1))
        if not inside_frame(lx0, ly0, lx1, ly1):
            continue                        # sheet border and furniture
        v = pick(lx0, lx1, ly1)
        if v:
            v.line_ids.append(l.id)
    for c in idx.circles:
        if not inside_frame(c.cx - c.r, c.cy - c.r, c.cx + c.r, c.cy + c.r):
            continue
        v = pick(c.cx - c.r, c.cx + c.r, c.cy)
        if v:
            v.circle_ids.append(c.id)
    for t in idx.texts:
        if t.id in exclude_ids or not inside_frame(t.x0, t.y0, t.x1, t.y1):
            continue
        v = pick(t.x0, t.x1, t.cy)
        if v:
            v.text_ids.append(t.id)

    lines_by_id = {l.id: l for l in idx.lines}
    circles_by_id = {c.id: c for c in idx.circles}

    def recompute_bboxes() -> None:
        for v in views:
            xs: list[float] = []
            ys: list[float] = []
            for lid in v.line_ids:
                l = lines_by_id[lid]
                xs += [l.x0, l.x1]
                ys += [l.y0, l.y1]
            for cid in v.circle_ids:
                c = circles_by_id[cid]
                xs += [c.cx - c.r, c.cx + c.r]
                ys += [c.cy - c.r, c.cy + c.r]
            v.bbox = (min(xs), min(ys), max(xs), max(ys)) if xs else None

    recompute_bboxes()

    # Grow pass. The seed rule keys off the label's own x-range, which is far
    # narrower than a long elevation - on B48 that orphaned 28 of the beam's web
    # holes. Anything still unassigned is now claimed by the smallest view whose
    # seeded extent already contains it, which cannot pull geometry across the
    # sheet because the extent came from geometry the label itself anchored.
    def contains(v: View, x0: float, y0: float, x1: float, y1: float) -> bool:
        if not v.bbox:
            return False
        bx0, by0, bx1, by1 = v.bbox
        return bx0 <= x0 and x1 <= bx1 and by0 <= y0 and y1 <= by1

    def area(v: View) -> float:
        bx0, by0, bx1, by1 = v.bbox
        return max(bx1 - bx0, 1e-6) * max(by1 - by0, 1e-6)

    def claim(x0: float, y0: float, x1: float, y1: float) -> View | None:
        hits = [v for v in views if contains(v, x0, y0, x1, y1)]
        return min(hits, key=area) if hits else None

    assigned_l = {i for v in views for i in v.line_ids}
    assigned_c = {i for v in views for i in v.circle_ids}
    assigned_t = {i for v in views for i in v.text_ids}

    for c in idx.circles:
        if c.id in assigned_c or not inside_frame(c.cx - c.r, c.cy - c.r, c.cx + c.r, c.cy + c.r):
            continue
        v = claim(c.cx - c.r, c.cy - c.r, c.cx + c.r, c.cy + c.r)
        if v:
            v.circle_ids.append(c.id)
    for l in idx.lines:
        lx0, lx1 = sorted((l.x0, l.x1))
        ly0, ly1 = sorted((l.y0, l.y1))
        if l.id in assigned_l or not inside_frame(lx0, ly0, lx1, ly1):
            continue
        v = claim(lx0, ly0, lx1, ly1)
        if v:
            v.line_ids.append(l.id)
    for t in idx.texts:
        if t.id in assigned_t or t.id in exclude_ids or not inside_frame(t.x0, t.y0, t.x1, t.y1):
            continue
        v = claim(t.x0, t.y0, t.x1, t.y1)
        if v:
            v.text_ids.append(t.id)

    recompute_bboxes()
    return views


def extract_key_values(idx: SourceIndex, region: tuple[float, float, float, float] | None,
                       known_only: bool = True) -> tuple[dict[str, str], dict[str, list[str]]]:
    """Pair 'Label:' spans with their value - same row to the right, else directly below.

    Searched over the whole sheet by default. ``known_only`` keeps just the
    title-block vocabulary, so a stray colon inside a view cannot invent a field.
    """
    texts = idx.texts if region is None else idx.texts_in(*region)
    kv: dict[str, str] = {}
    ev: dict[str, list[str]] = {}
    label_ids = set()

    labelled = []
    for t in texts:
        m = _KEYVALUE_RE.match(t.text.strip())
        if not m:
            continue
        key = m.group("key").strip()
        if known_only and key.lower() not in _ALL_TB_SPELLINGS:
            continue
        labelled.append((key, t))
        label_ids.add(t.id)

    for key, lt in labelled:
        size = lt.size or 12.0
        right = [
            t for t in texts
            if t.id not in label_ids
            and abs(t.cy - lt.cy) < 0.6 * size
            and t.x0 >= lt.x1 - 1.0
            and t.x0 - lt.x1 < 30 * size
        ]
        chosen = None
        if right:
            chosen = min(right, key=lambda t: t.x0 - lt.x1)
        else:
            below = [
                t for t in texts
                if t.id not in label_ids
                and 0 < t.cy - lt.cy <= 2.2 * size
                and abs(t.x0 - lt.x0) <= 4.0 * size
            ]
            if below:
                chosen = min(below, key=lambda t: (t.cy - lt.cy, abs(t.x0 - lt.x0)))
        if chosen is not None:
            kv[key] = chosen.text.strip()
            ev[key] = [lt.id, chosen.id]
        else:
            kv[key] = ""                       # present but empty - a real finding
            ev[key] = [lt.id]
    return kv, ev


def collect_notes(idx: SourceIndex, region, min_words: int = 4) -> tuple[list[str], list[str]]:
    """Free-text sentences in the title block band - the 'general notes' scope."""
    texts = idx.texts if region is None else idx.texts_in(*region)
    notes, ids = [], []
    for t in sorted(texts, key=lambda z: (round(z.cy), z.x0)):
        s = t.text.strip()
        if len(s.split()) >= min_words and not _KEYVALUE_RE.match(s):
            notes.append(s)
            ids.append(t.id)
    return notes, ids


def build_layout(idx: SourceIndex, schedule_ids: set[str] | None = None) -> Layout:
    """Segment the sheet.

    Title-block content is identified by *what it is* (known key vocabulary,
    schedule header signature, prose notes) rather than by where it sits, because
    a low section view can overlap the title-block band vertically. The band is
    still reported, but only as a descriptive extent.
    """
    frame = detect_frame(idx)
    labels = find_view_labels(idx, frame)

    kv, ev = extract_key_values(idx, None, known_only=True)
    notes, note_ids = collect_notes(idx, None)

    claimed: set[str] = set(note_ids) | set(schedule_ids or set())
    for ids in ev.values():
        claimed.update(ids)

    views = detect_views(idx, frame, None, labels, exclude_ids=claimed)

    # Descriptive band: from the highest piece of claimed title-block content
    # in the lower half of the sheet, down to the frame bottom.
    tb = None
    zone = None
    if frame:
        fx0, fy0, fx1, fy1 = frame
        mid = fy0 + 0.5 * (fy1 - fy0)
        ys = [t.y0 for t in idx.texts if t.id in claimed and t.cy > mid]
        if ys:
            tb = (fx0, min(ys), fx1, fy1)
            zone = tb

    return Layout(frame=frame, title_block=tb, annotation_zone=zone, views=views,
                  key_values=kv, key_value_evidence=ev, notes=notes, note_ids=note_ids,
                  title_block_text_ids=claimed)
