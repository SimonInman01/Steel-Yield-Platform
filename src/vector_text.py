"""Recover text from a PDF whose text was converted to vector outlines.

Some detailing packages - SDS2 among them - emit every dimension, label and
table cell as filled paths rather than as text. Such a sheet reports one text
object where a Tekla sheet reports a hundred and sixty, and every reader built
on native text sees an empty drawing.

The outlines are still exact, so the text is recovered by shape rather than by
OCR:

  * each filled path is one text run, and splits into contours where the pen
    lifts;
  * contours that overlap along the reading axis belong to one character - an
    "8" is three contours, a "7" is one;
  * a character's shape, normalised to its own box, is a stable fingerprint, so
    the same character anywhere on any sheet in that font hashes identically.

A fingerprint table maps those hashes to characters. Building it is a one-time
job per font and the result is *exact*: a glyph either matches a known shape or
it does not, and an unknown one is reported rather than guessed. That matters
more here than the convenience of OCR would - a 3/8 silently read as 5/8 is
invisible on the page and scrap steel in the shop.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

# A run taller than this multiple of its width is rotated text.
VERTICAL_RATIO = 1.6
# Contours overlapping by more than this fraction of the smaller one are one character.
CHAR_OVERLAP = 0.35
# Gap between characters wider than this fraction of character height is a space.
SPACE_GAP = 0.30
CONTOUR_BREAK = 0.01


@dataclass
class Glyph:
    """One character: its box, its shape hash, and what it decodes to."""

    fingerprint: str
    x0: float
    y0: float
    x1: float
    y1: float
    char: str | None = None

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0


@dataclass
class TextRun:
    """A decoded text run, in page coordinates."""

    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    vertical: bool
    glyphs: list[Glyph] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        return all(g.char is not None for g in self.glyphs)

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2.0

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2.0


def _contours(path) -> list[list]:
    """Split a path where the pen lifts - each run of joined segments is one."""
    out: list[list] = []
    cur: list = []
    last = None
    for item in path["items"]:
        pts = [p for p in item[1:] if hasattr(p, "x")]
        if not pts:
            continue
        start = pts[0]
        if last is not None and (abs(start.x - last.x) > CONTOUR_BREAK
                                 or abs(start.y - last.y) > CONTOUR_BREAK):
            if cur:
                out.append(cur)
                cur = []
        cur.extend(pts)
        last = pts[-1]
    if cur:
        out.append(cur)
    return out


def _box(pts):
    xs = [p.x for p in pts]
    ys = [p.y for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


class _P:
    """A rotated point. Light enough to make a copy of a whole run cheap."""

    __slots__ = ("x", "y")

    def __init__(self, x, y):
        self.x = x
        self.y = y


def _characters(contours: list[list], tol: float = 0.25) -> list[list[int]]:
    """Contour indices grouped into characters, by overlap in *both* axes.

    Orientation-free, and it has to be: the contours of one glyph overlap each
    other whichever way the glyph is turned, while neighbouring glyphs overlap
    in neither axis. Deciding the reading direction first and grouping along it
    is the wrong way round - an 8 is an outer ring with two counters stacked
    inside it, and reading that stack as a direction of travel classified every
    8, B, 0, 6 and 9 on the sheet as rotated text.
    """
    boxes = [_box(c) for c in contours]
    parent = list(range(len(boxes)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            a, b = boxes[i], boxes[j]
            ox = min(a[2], b[2]) - max(a[0], b[0])
            oy = min(a[3], b[3]) - max(a[1], b[1])
            if ox > tol * min(a[2] - a[0], b[2] - b[0]) and                oy > tol * min(a[3] - a[1], b[3] - b[1]):
                parent[find(i)] = find(j)

    groups: dict[int, list[int]] = {}
    for i in range(len(boxes)):
        groups.setdefault(find(i), []).append(i)
    return list(groups.values())


def _orientation(char_boxes: list[tuple]) -> bool:
    """True when the run reads down the page rather than across it.

    Judged from where the *characters* sit, once they are known. A single
    character has no direction of travel and its aspect says nothing - an
    upright digit is twice as tall as it is wide and so is a rotated one - so it
    is called upright, which cannot matter: one glyph decodes the same either
    way and where it belongs is settled later by proximity.
    """
    if len(char_boxes) < 2:
        return False
    cx = [(b[0] + b[2]) / 2.0 for b in char_boxes]
    cy = [(b[1] + b[3]) / 2.0 for b in char_boxes]
    return (max(cy) - min(cy)) > (max(cx) - min(cx))


def _upright(contours: list[list], vertical: bool) -> list[list]:
    """Turn a rotated run upright so its glyphs hash like any other.

    Without this every character has one fingerprint per orientation, the table
    doubles, and - worse - the character grouper works along the wrong axis and
    fuses neighbours: on drawing 10 the rotated "16" of an 11/16 came through as
    a single indivisible shape.
    """
    if not vertical:
        return contours
    # 90 degrees: page (x, y) -> (y, -x). Only the shape matters, so the
    # translation that keeps it on the page is not needed.
    return [[_P(p.y, -p.x) for p in c] for c in contours]


def _group_characters(contours: list[list]) -> list[list[int]]:
    """Contour indices grouped into characters, by horizontal overlap.

    Always horizontal: the run has been turned upright first. A glyph's counter -
    the hole in an 8 or a Q - is a separate contour sitting inside the outer one,
    so grouping by overlap keeps them together while leaving genuinely adjacent
    characters apart.
    """
    boxed = sorted(((_box(c), i) for i, c in enumerate(contours)),
                   key=lambda t: t[0][0])
    groups: list[dict] = []
    for box, idx in boxed:
        a0, a1 = box[0], box[2]
        for g in groups:
            g0, g1 = g["span"]
            overlap = min(a1, g1) - max(a0, g0)
            if overlap > CHAR_OVERLAP * min(a1 - a0, g1 - g0):
                g["idx"].append(idx)
                g["span"] = (min(a0, g0), max(a1, g1))
                break
        else:
            groups.append({"span": (a0, a1), "idx": [idx]})
    return [g["idx"] for g in groups]


def _hash_shape(pts, turn: int) -> str:
    """Hash the shape in the unit box after ``turn`` quarter turns (0, 1 or 3).

    A quarter turn is (u, v) -> (v, 1 - u). Merely swapping the axes is a
    transpose - a rotation *and* a mirror - which matches nothing and leaves the
    table exactly as large as it was.
    """
    x0, y0, x1, y1 = _box(pts)
    w = max(x1 - x0, 1e-6)
    h = max(y1 - y0, 1e-6)
    shape = []
    for p in pts:
        u, v = (p.x - x0) / w, (p.y - y0) / h
        if turn == 1:
            u, v = v, 1.0 - u
        elif turn == 3:
            u, v = 1.0 - v, u
        shape.append((round(u, 2), round(v, 2)))
    return hashlib.md5(str(sorted(shape)).encode()).hexdigest()[:10]


def fingerprint(contours: list[list]) -> tuple[str, tuple[float, float, float, float]]:
    """Shape hash of a character, normalised to its own box and to rotation.

    Normalising to the box makes the hash independent of position and of the
    size the character is drawn at, so one table serves every text height on the
    sheet. Quarter-turn invariance is then had by hashing the shape both ways
    round and keeping the smaller - which beats deciding the rotation first,
    because the sign convention depends on the page's y direction and getting it
    backwards silently doubles the table instead of halving it.

    Only the quarter turn is folded in, never the half turn: 6 and 9 are the
    same shape upside down, and so are M and W.
    """
    pts = [p for c in contours for p in c]
    x0, y0, x1, y1 = _box(pts)
    # Normalising to the box scales the aspect away, and then a dot and a dash
    # are the same shape - a filled rectangle - so the i of "Dia" decoded as a
    # hyphen. The slenderness is put back, in the one form that survives a
    # quarter turn: the ratio of the shorter side to the longer.
    w, h = max(x1 - x0, 1e-6), max(y1 - y0, 1e-6)
    # Two buckets, not a measurement: rendering jitter makes a finer scale
    # fragment one character across several fingerprints - at a tenth it turned
    # 74 shapes into 122.
    slender = "thin" if min(w, h) / max(w, h) < 0.30 else "full"
    # Both quarter turns, never the half turn.
    core = min(_hash_shape(pts, t) for t in (0, 1, 3))
    return f"{core}:{slender}", (x0, y0, x1, y1)


def decode_run(path, table: dict[str, str]) -> TextRun | None:
    """Decode one filled path into a text run, as far as the table allows."""
    rect = path["rect"]
    if rect.width <= 0 or rect.height <= 0:
        return None
    contours = _contours(path)
    if not contours:
        return None
    groups = _characters(contours)
    boxes = [_box([p for i in idx for p in contours[i]]) for idx in groups]
    vertical = _orientation(boxes)

    glyphs: list[Glyph] = []
    for idx, (x0, y0, x1, y1) in zip(groups, boxes):
        fp, _ = fingerprint([contours[i] for i in idx])
        glyphs.append(Glyph(fp, x0, y0, x1, y1, table.get(fp)))
    if not glyphs:
        return None

    # Reading order runs up the page for rotated text, across it otherwise.
    glyphs.sort(key=(lambda g: -g.y0) if vertical else (lambda g: g.x0))

    # Word breaks are judged against this run's own letter spacing, not against
    # a fixed fraction of the character height. A fixed threshold has to be
    # wrong at least one way round: at 0.42 of the height it split "27-3" at the
    # dash and ran "ONEBEAM44B1" together, on the same sheet.
    gaps = []
    for a, b in zip(glyphs, glyphs[1:]):
        gaps.append((a.y0 - b.y1) if vertical else (b.x0 - a.x1))
    typical = sorted(gaps)[len(gaps) // 2] if gaps else 0.0
    ref = max(g.width if vertical else g.height for g in glyphs)
    threshold = max(typical * 2.5, SPACE_GAP * ref)

    text, prev = [], None
    for g in glyphs:
        if prev is not None:
            gap = (prev.y0 - g.y1) if vertical else (g.x0 - prev.x1)
            if gap > threshold:
                text.append(" ")
        text.append(g.char if g.char is not None else "�")
        prev = g
    return TextRun("".join(text), rect.x0, rect.y0, rect.x1, rect.y1, vertical, glyphs)


def text_runs(page, table: dict[str, str] | None = None,
              max_pt: float = 400.0) -> list[TextRun]:
    """Every filled path on the page, decoded as far as the table allows."""
    table = table or {}
    out: list[TextRun] = []
    for path in page.get_drawings():
        if path.get("type") not in ("f", "fs"):
            continue
        r = path["rect"]
        if not (0.5 < r.width < max_pt and 0.5 < r.height < max_pt):
            continue
        run = decode_run(path, table)
        if run is not None:
            out.append(run)
    return out


def glyph_inventory(page) -> dict[str, list[Glyph]]:
    """Distinct character shapes on the page, for building the table."""
    inventory: dict[str, list[Glyph]] = {}
    for run in text_runs(page, {}):
        for g in run.glyphs:
            inventory.setdefault(g.fingerprint, []).append(g)
    return inventory


def load_table(path: str | Path) -> dict[str, str]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return {k: v for k, v in data.items() if not k.startswith("_")}


# Runs closer than this fraction of the body height belong to one string.
JOIN_GAP = 1.15
# A run this much shorter than the body text is a fraction numerator or denominator.
FRACTION_SIZE = 0.85


def assemble(runs: list[TextRun]) -> list[TextRun]:
    """Join runs that form one logical string.

    Clustered on proximity, not gathered into lines. A drawing is not a page of
    prose: text at one height appears all over the sheet with no relation
    between the pieces, so any line model either splits a dimension or swallows
    its neighbours. What a dimension actually is, is a small isolated island of
    runs - and that is what is looked for.

    Islands are formed without regard to orientation, then each island decides
    its own from whichever of its members have more than one glyph. A lone
    solidus or digit has no direction of its own, and sorting it into a
    horizontal pile up front stranded every fraction inside a rotated dimension.
    """
    if not runs:
        return []
    # Character height, taken per glyph as its larger dimension - a character is
    # taller than it is wide whichever way the run is turned. Measuring a run's
    # smaller side instead lets a narrow glyph like a 1 or a solidus drag the
    # figure down, and every proximity test downstream tightens with it.
    heights = sorted(max(g.width, g.height) for r in runs for g in r.glyphs)
    body = (heights[len(heights) // 2] if heights else 1.0) or 1.0
    out: list[TextRun] = []
    for island in _islands_any(runs, body):
        voters = [r for r in island if len(r.glyphs) > 1]
        vertical = (sum(r.vertical for r in voters) * 2 > len(voters)) if voters else False
        for r in island:
            r.vertical = vertical
        out.append(_merge(_fractions(island, body, vertical), vertical))
    return out


def _islands_any(runs: list[TextRun], body: float) -> list[list[TextRun]]:
    """Single-link clustering on plain 2-D proximity, orientation ignored."""
    parent = list(range(len(runs)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, a in enumerate(runs):
        for j in range(i + 1, len(runs)):
            b = runs[j]
            dx = max(a.x0 - b.x1, b.x0 - a.x1, 0.0)
            dy = max(a.y0 - b.y1, b.y0 - a.y1, 0.0)
            if dx < JOIN_GAP * body and dy < JOIN_GAP * body:
                parent[find(i)] = find(j)

    islands: dict[int, list[TextRun]] = {}
    for i, r in enumerate(runs):
        islands.setdefault(find(i), []).append(r)
    return list(islands.values())


def _fractions(line: list[TextRun], body: float, vertical: bool) -> list[TextRun]:
    """Numerator + solidus + denominator into one run reading "a/b".

    Told apart by where they sit, not by how big they are: SDS2 sets a fraction
    at full body size and simply raises the numerator and drops the denominator,
    so a size test finds nothing - the numerator of drawing 10's 5/8 measures
    10.72 pt against a body of 10.51.
    """
    along = (lambda r: -r.y1) if vertical else (lambda r: r.x0)
    base = (lambda r: r.x0) if vertical else (lambda r: r.y0)
    order = sorted(line, key=along)
    if not order:
        return []
    # The median baseline of the island. A mode was needed while lines spanned
    # the whole sheet, but an island is local and its four runs - inches,
    # numerator, solidus, denominator - each sit at their own height, so a mode
    # has nothing to count and tie-breaks arbitrarily.
    bases = sorted(base(r) for r in order)
    baseline = bases[len(bases) // 2] if len(bases) % 2 else         (bases[len(bases) // 2 - 1] + bases[len(bases) // 2]) / 2.0
    raised = lambda r: base(r) < baseline - 0.08 * body
    dropped = lambda r: base(r) > baseline + 0.08 * body

    out: list[TextRun] = []
    used: set[int] = set()
    for i, run in enumerate(order):
        if run.text.strip() != "/" or i in used:
            continue
        num = next((j for j in range(i - 1, -1, -1)
                    if j not in used and raised(order[j])
                    and along(run) - along(order[j]) < body * 1.4), None)
        den = next((j for j in range(i + 1, len(order))
                    if j not in used and dropped(order[j])
                    and along(order[j]) - along(run) < body * 1.4), None)
        if num is None or den is None:
            continue
        used.update({num, i, den})
        frac = _merge([order[num], run, order[den]], vertical)
        # Separate the fraction from the inches that precede it. Run together,
        # "7-1" and "13/16" read as "7-11 3/16" - a plausible dimension, 4 3/4
        # inches from the truth, and nothing downstream could tell.
        frac.text = " " + frac.text
        out.append(frac)
    out.extend(r for j, r in enumerate(order) if j not in used)
    return out


def _join(line: list[TextRun], vertical: bool, body: float) -> list[TextRun]:
    along = (lambda r: -r.y1) if vertical else (lambda r: r.x0)
    order = sorted(line, key=along)
    out: list[TextRun] = []
    cur: list[TextRun] = []
    for r in order:
        if cur:
            prev = cur[-1]
            gap = (prev.y0 - r.y1) if vertical else (r.x0 - prev.x1)
            if not (-0.5 * body <= gap <= JOIN_GAP * body):
                out.append(_merge(cur, vertical))
                cur = []
        cur.append(r)
    if cur:
        out.append(_merge(cur, vertical))
    return out


def _merge(runs: list[TextRun], vertical: bool) -> TextRun:
    if len(runs) == 1:
        return runs[0]
    along = (lambda r: -r.y1) if vertical else (lambda r: r.x0)
    runs = sorted(runs, key=along)
    return TextRun(
        "".join(r.text for r in runs),
        min(r.x0 for r in runs), min(r.y0 for r in runs),
        max(r.x1 for r in runs), max(r.y1 for r in runs),
        vertical, [g for r in runs for g in r.glyphs],
    )
