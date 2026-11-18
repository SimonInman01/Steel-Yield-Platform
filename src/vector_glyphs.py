"""Reading text that was exported as geometry.

Some CAD exports carry no font at all: every character has been converted to the
strokes that draw it, so the sheet has 40,000 lines and not one selectable word.
Drawing 00007662 is like this - ``get_text`` returns nothing while
``get_drawings`` returns eleven thousand paths.

The saving grace is that a plotter is not a typewriter. The same character is
emitted as the same strokes every time, translated to wherever it sits, so two
instances differ by their origin and nothing else. Subtract the origin and the
geometry is *identical* - not similar, identical - which makes grouping exact
rather than statistical. On that drawing it takes 4,343 glyph paths down to 351
distinct shapes with only 122 seen once.

The one subtlety is rounding. Exported coordinates carry sub-point jitter, and at
two decimal places the same character splits into 2,410 shapes instead of 351.
Rounded to whole points it collapses cleanly, which is comfortably finer than
the 4-point pitch these glyphs are set at.

Nothing here decides what a shape *reads*. A reviewer says that once per shape
and it is stored, the same standing arrangement as the notation profiles and the
raster glyph book. A shape nobody has named is reported unnamed rather than
guessed - see :mod:`src.raster_glyphs` for why that rule is absolute.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pymupdf

_DIR = Path(__file__).resolve().parent.parent / "rules" / "glyphs"

#: Coordinates are rounded to whole points before a shape is compared. Finer
#: than this and export jitter splits one character into many shapes; coarser
#: and different characters start to collide.
QUANT = 0

#: A glyph on these sheets is a few points across. Anything outside this is
#: member geometry, a leader or a border.
MIN_SIDE, MAX_SIDE = 0.5, 16.0

#: Fewer points than this is a tick, a leader end or a fragment, not a letter.
MIN_POINTS = 4

#: What a reviewer says for a shape that is not lettering at all - a hole centre
#: mark, an arrow head, a leader tick. Named rather than ignored, because the
#: distinction between "this is not a character" and "nobody has looked at this
#: yet" is exactly the distinction the book exists to keep.
NOT_TEXT = "∅"


@dataclass(frozen=True)
class Glyph:
    """One character, as the strokes that draw it."""

    key: tuple                    # its shape, independent of where it sits
    turns: int                    # quarter-turns applied to reach the canonical shape
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2.0

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2.0


def path_points(path: dict) -> list[tuple[float, float]]:
    """Every point of a path, relative to its own top-left corner."""
    r = path["rect"]
    out: list[tuple[float, float]] = []
    for item in path["items"]:
        for part in item[1:]:
            if isinstance(part, pymupdf.Point):
                out.append((part.x - r.x0, part.y - r.y0))
            elif isinstance(part, pymupdf.Rect):
                out.append((part.x0 - r.x0, part.y0 - r.y0))
                out.append((part.x1 - r.x0, part.y1 - r.y0))
    return out


def _contains(outer, inner, slack: float = 0.35) -> bool:
    return (outer[0] - slack <= inner[0] and outer[1] - slack <= inner[1]
            and outer[2] + slack >= inner[2] and outer[3] + slack >= inner[3]
            and (outer[2] - outer[0]) * (outer[3] - outer[1])
            > (inner[2] - inner[0]) * (inner[3] - inner[1]))


def drop_wipeouts(boxes: list[tuple[float, float, float, float]]) -> list[int]:
    """Which paths are blanking boxes rather than characters.

    CAD prints a dimension across its own line and masks the line behind the
    figures with a box the size of the text. Tested by shape it is missed -
    these sheets set their text oblique, so the "box" is a parallelogram and not
    the axis-aligned rectangle the obvious test looks for. On drawing 00007662
    the two commonest shapes on the whole sheet were both wipeouts, one for the
    upright numbers and one for the callouts set on their side, and between them
    they turned every ``50`` into a three-character string.

    Containment is the test that does not care about shape: a path that encloses
    another path is behind it, and nothing behind a character is a character.
    """
    order = sorted(range(len(boxes)),
                   key=lambda i: -((boxes[i][2] - boxes[i][0])
                                   * (boxes[i][3] - boxes[i][1])))
    out: list[int] = []
    for n, i in enumerate(order):
        for j in order[n + 1:]:
            if _contains(boxes[i], boxes[j]):
                out.append(i)
                break
    return out


def _turned(points: list[tuple[float, float]], turns: int,
            w: float, h: float) -> list[tuple[float, float]]:
    for _ in range(turns % 4):
        points = [(y, w - x) for x, y in points]
        w, h = h, w
    return points


def shape_key(points: list[tuple[float, float]], w: float, h: float
              ) -> tuple[tuple, int]:
    """A character's shape, exactly as it was set.

    Deliberately *not* normalised over rotation. Folding the four quarter-turns
    into one canonical form looks like it saves a reviewer from naming ``5``
    four times, and on this font it silently merges ``6`` with ``9`` - they are
    the same strokes turned through 180 degrees. It was caught because shape 11
    read ``6`` in 526 and ``9`` in 692 on the same chain; had the two digits been
    less common it would have reached the model as a wrong dimension.

    So a character set on its side is a different shape and gets its own name.
    That is more naming and no ambiguity, which is the right way round.
    """
    key = tuple(sorted((round(x, QUANT) + 0.0, round(y, QUANT) + 0.0)
                       for x, y in points))
    return key, 0


def find_glyphs(page) -> list[Glyph]:
    """Every path on the page shaped like a character."""
    out: list[Glyph] = []
    for path in page.get_drawings():
        r = path["rect"]
        if not (MIN_SIDE < r.width < MAX_SIDE and MIN_SIDE < r.height < MAX_SIDE):
            continue
        pts = path_points(path)
        if len(pts) < MIN_POINTS:
            continue
        key, turns = shape_key(pts, r.width, r.height)
        out.append(Glyph(key=key, turns=turns,
                         x0=r.x0, y0=r.y0, x1=r.x1, y1=r.y1))
    masks = set(drop_wipeouts([(g.x0, g.y0, g.x1, g.y1) for g in out]))
    return [g for n, g in enumerate(out) if n not in masks]


def group_shapes(glyphs: list[Glyph]) -> dict[tuple, list[int]]:
    """Which glyphs share a shape. Exact - no threshold, nothing to tune."""
    out: dict[tuple, list[int]] = {}
    for n, g in enumerate(glyphs):
        out.setdefault(g.key, []).append(n)
    return out


class VectorGlyphBook:
    """What a reviewer has said each shape reads, kept per issuer."""

    def __init__(self, issuer: str, table: dict[str, str] | None = None):
        self.issuer = issuer
        self.table: dict[str, str] = dict(table or {})

    @staticmethod
    def _slug(key: tuple) -> str:
        return json.dumps([[float(x), float(y)] for x, y in key],
                          separators=(",", ":"))

    @classmethod
    def load(cls, issuer: str) -> "VectorGlyphBook":
        path = _DIR / f"{issuer}.vector.json"
        if not path.is_file():
            return cls(issuer)
        return cls(issuer, json.loads(path.read_text(encoding="utf-8")))

    def save(self) -> Path:
        _DIR.mkdir(parents=True, exist_ok=True)
        path = _DIR / f"{self.issuer}.vector.json"
        path.write_text(json.dumps(self.table, indent=1, ensure_ascii=False),
                        encoding="utf-8")
        return path

    def teach(self, key: tuple, reads: str) -> None:
        self.table[self._slug(key)] = reads

    def read(self, key: tuple) -> str | None:
        return self.table.get(self._slug(key))

    def __len__(self) -> int:
        return len(self.table)


# -- strings ----------------------------------------------------------------

def runs(glyphs: list[Glyph], advance: float = 1.15, lane: float = 1.2
         ) -> list[list[Glyph]]:
    """Characters gathered into the strings they were set as.

    Adjacency is measured origin to origin, not by the gap between the ink.
    This text is oblique, so a narrow glyph leaves a wide gap after it and a
    wide one leaves none: inside a single number the ink gap ranged from -7 to
    +2.2 points, which overlaps the gaps *between* numbers and cannot separate
    them. Every Poz balloon on drawing 00007662 came apart at the ``1`` for
    exactly this reason - ``1554`` read as ``1`` and ``554`` - and so did the
    length in ``L65*5..3472``.

    Origin to origin, scaled by the character height, separates cleanly: within
    a string it never exceeded 1.10, while the median between strings was 3.2.
    The threshold is in units of character height so it holds at both the 1:15
    and the 1:5 text sizes on the sheet.

    Grouped on where the glyphs sit, never on their shape. ``turns`` is a fact
    about the shape and not about the page, and splitting on it once put every
    character in a string of its own.
    """
    def gather(items, lo, hi, along_lo, size):
        lanes: dict[float, list[Glyph]] = {}
        for g in items:
            v = (lo(g) + hi(g)) / 2.0
            key = next((k for k in lanes if abs(k - v) <= lane), round(v, 2))
            lanes.setdefault(key, []).append(g)
        found = []
        for row in lanes.values():
            row.sort(key=along_lo)
            run = [row[0]]
            for g in row[1:]:
                reach = advance * max(size(run[-1]), size(g))
                if along_lo(g) - along_lo(run[-1]) <= reach:
                    run.append(g)
                else:
                    found.append(run)
                    run = [g]
            found.append(run)
        return found

    across = gather(glyphs, lambda g: g.y0, lambda g: g.y1,
                    lambda g: g.x0, lambda g: g.height)
    horizontal = [r for r in across if len(r) > 1]
    claimed = {id(g) for r in horizontal for g in r}
    left = [g for g in glyphs if id(g) not in claimed]
    down = gather(left, lambda g: g.x0, lambda g: g.x1,
                  lambda g: g.y0, lambda g: g.width)
    return horizontal + down


def read_run(run: list[Glyph], book: VectorGlyphBook) -> tuple[str | None, int]:
    """What a string reads, and how many of its characters were unnamed.

    A string with any unnamed character comes back as ``None``. Half a dimension
    is not a dimension, and a partial reading is exactly the kind of thing that
    looks usable and puts a hole in the wrong place.

    Reading order follows the run's own geometry. A string set on its side runs
    up the sheet on these drawings, so it is taken bottom-to-top.
    """
    chars = [book.read(g.key) for g in run]
    missing = sum(1 for c in chars if c is None)
    if missing:
        return None, missing
    if any(c == NOT_TEXT for c in chars):
        return None, 0                    # a centre mark caught in a text lane
    sideways = (len(run) > 1
                and abs(run[-1].cy - run[0].cy) > abs(run[-1].cx - run[0].cx))
    return ("".join(reversed(chars)) if sideways else "".join(chars)), 0
