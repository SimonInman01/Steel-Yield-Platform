"""Reading numerals off a drawing that arrived as pixels.

A scanned or exported drawing has no text layer, so every dimension on it has to
be recovered from ink. General OCR is the obvious reach and the wrong one here:
these sheets plot at about 1.7 pixels per millimetre, which puts a numeral at
seven pixels tall and roughly fourteen grey pixels per digit, well under what an
engine trained on documents expects.

What makes it tractable is that a CAD plot is not handwriting. One stroke font,
two or three sizes, axis-aligned, rendered by the same plotter every time - so
the same number produces very nearly the same pixels wherever it appears. The
"very nearly" is sub-pixel placement: a numeral at x=99.2 antialiases
differently from the same numeral at x=253.7, which is why raw bitmaps cluster
badly and registered ones cluster cleanly. On drawing 00007662, registering on
the intensity centroid took the largest group from seven members to twenty-six,
and the six largest clusters came out pure: 50, 25, 80, 90, 40 and 20.

So nothing here recognises a digit. It groups ink that renders identically, and
a reviewer says once what each group reads - after which every later sheet from
that issuer inherits the answer. A group nobody has named is reported as
unnamed, never guessed, because a misread station puts a hole somewhere the
detailer did not ask for, and a hole in the wrong place is worse than a hole
nobody placed.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

_DIR = Path(__file__).resolve().parent.parent / "rules" / "glyphs"

#: Registration grid. The patch is upsampled by SCALE and centred in BOX, so a
#: numeral placed a third of a pixel to the right still lands on the same cell.
SCALE = 6
BOX = (48, 36)

#: A run of ink this long in one direction is a drawn line, not part of a
#: numeral - the rules a dimension sits on, the extension lines, the contour.
#: Twelve pixels is about two numeral widths at these plot scales.
RULE_LEN = 12

INK_FLOOR = 45          # below this a pixel is paper, after the rules are gone
MIN_AREA = 6            # a mark smaller than this carries no shape to match on


@dataclass
class Glyph:
    """One connected piece of ink that looks like a numeral group.

    Not one digit. At these sizes the digits of a number touch, so the unit that
    segments cleanly is the whole number - ``50`` comes out as a single piece.
    """

    x: int
    y: int
    w: int
    h: int
    signature: np.ndarray = field(repr=False)
    vertical: bool = False

    @property
    def cx(self) -> float:
        return self.x + self.w / 2.0

    @property
    def cy(self) -> float:
        return self.y + self.h / 2.0


def strip_rules(grey: np.ndarray, rule_len: int = RULE_LEN) -> np.ndarray:
    """Ink with the drawn lines removed, leaving the lettering.

    A numeral sitting on its dimension line shares ink with it, and the two come
    out of a component search as one blob a hundred pixels wide. Opening along
    each axis keeps only what is long and thin in that direction - which is what
    a rule is and what a numeral is not - and subtracting it parts them.
    """
    ink = 255 - grey
    horizontal = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((1, rule_len), np.uint8))
    vertical = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((rule_len, 1), np.uint8))
    return cv2.subtract(ink, cv2.max(horizontal, vertical))


def signature(patch: np.ndarray, vertical: bool = False) -> np.ndarray | None:
    """A patch of ink as something two instances of it can be compared on.

    Upsampled, centred on its own intensity centroid, and normalised to zero
    mean and unit variance. The centring is the part that matters: without it
    the comparison is dominated by where the numeral happened to fall between
    two pixels rather than by which numeral it is.
    """
    if patch.size == 0:
        return None
    p = patch.astype(np.float32)
    if vertical:
        p = cv2.rotate(p, cv2.ROTATE_90_CLOCKWISE)
    p = cv2.resize(p, None, fx=SCALE, fy=SCALE, interpolation=cv2.INTER_CUBIC)
    m = cv2.moments(p)
    if m["m00"] <= 0:
        return None
    shift = np.float32([[1, 0, BOX[0] / 2 - m["m10"] / m["m00"]],
                        [0, 1, BOX[1] / 2 - m["m01"] / m["m00"]]])
    p = cv2.warpAffine(p, shift, BOX)
    sd = float(p.std())
    if sd < 1e-6:
        return None
    return (p - p.mean()) / sd


def find_glyphs(text: np.ndarray, min_wh: int = 3, max_w: int = 40,
                max_h: int = 14) -> list[Glyph]:
    """Every piece of ink on the sheet shaped like a numeral group.

    Orientation is read from the shape rather than assumed: these sheets set
    hole callouts and cross dimensions on their side, and a numeral rotated a
    quarter turn is a different picture of the same thing.
    """
    binary = cv2.threshold(text, INK_FLOOR, 255, cv2.THRESH_BINARY)[1]
    count, _labels, stats, _cent = cv2.connectedComponentsWithStats(binary, 8)
    out: list[Glyph] = []
    for i in range(1, count):
        x, y, w, h, area = (int(v) for v in stats[i])
        if area < MIN_AREA or w < min_wh or h < min_wh:
            continue
        upright = w <= max_w and h <= max_h
        sideways = h <= max_w and w <= max_h
        if not (upright or sideways):
            continue
        vertical = h > w * 1.6 and h > max_h * 0.6
        pad = text[max(0, y - 1):y + h + 1, max(0, x - 1):x + w + 1]
        sig = signature(pad, vertical)
        if sig is None:
            continue
        out.append(Glyph(x=x, y=y, w=w, h=h, signature=sig, vertical=vertical))
    return out


def cluster(glyphs: list[Glyph], threshold: float = 0.90
            ) -> list[tuple[np.ndarray, list[int]]]:
    """Group ink that renders the same way.

    Greedy and order-dependent by design: the first member of a group becomes
    its exemplar, so a group is defined by a real piece of ink off the sheet
    rather than by an average nothing on it looks like.
    """
    reps: list[np.ndarray] = []
    members: list[list[int]] = []
    for n, gl in enumerate(glyphs):
        for k, rep in enumerate(reps):
            if float((gl.signature * rep).mean()) >= threshold:
                members[k].append(n)
                break
        else:
            reps.append(gl.signature)
            members.append([n])
    return list(zip(reps, members))


class GlyphBook:
    """What a reviewer has said each shape reads, kept per issuer.

    The same standing arrangement as the notation profiles: confirmed once,
    inherited by every later sheet from that issuer, and detached - no book on
    disk means nothing is read rather than something being invented.
    """

    def __init__(self, issuer: str, sigs: np.ndarray | None = None,
                 labels: list[str] | None = None):
        self.issuer = issuer
        self.sigs = sigs if sigs is not None else np.empty((0, BOX[1], BOX[0]), np.float32)
        self.labels = list(labels or [])

    # -- persistence ------------------------------------------------------

    @classmethod
    def load(cls, issuer: str) -> "GlyphBook":
        path = _DIR / f"{issuer}.npz"
        if not path.is_file():
            return cls(issuer)
        blob = np.load(path, allow_pickle=False)
        return cls(issuer, blob["signatures"],
                   json.loads(bytes(blob["labels"]).decode("utf-8")))

    def save(self) -> Path:
        _DIR.mkdir(parents=True, exist_ok=True)
        path = _DIR / f"{self.issuer}.npz"
        np.savez_compressed(
            path, signatures=self.sigs.astype(np.float32),
            labels=np.frombuffer(json.dumps(self.labels).encode("utf-8"), np.uint8))
        return path

    # -- using it ---------------------------------------------------------

    def teach(self, sig: np.ndarray, reads: str) -> None:
        self.sigs = np.concatenate([self.sigs, sig[None, ...].astype(np.float32)])
        self.labels.append(reads)

    def read(self, sig: np.ndarray, threshold: float = 0.90
             ) -> tuple[str | None, float]:
        """What this shape reads, and how well it matched.

        Below the threshold nothing is returned. A near miss is not a weak
        answer to be used cautiously downstream - it is an unread numeral, and
        the caller is expected to ask rather than to round.
        """
        if not len(self.sigs):
            return None, 0.0
        scores = (self.sigs * sig[None, ...]).mean(axis=(1, 2))
        best = int(np.argmax(scores))
        return (self.labels[best], float(scores[best])) if scores[best] >= threshold \
            else (None, float(scores[best]))

    def __len__(self) -> int:
        return len(self.labels)


def prepare(path: str | Path) -> tuple[np.ndarray, np.ndarray]:
    """A drawing that arrived as pixels, as (grey, ink-with-the-rules-removed)."""
    grey = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if grey is None:
        raise ValueError(f"not a readable image: {path}")
    return grey, strip_rules(grey)
