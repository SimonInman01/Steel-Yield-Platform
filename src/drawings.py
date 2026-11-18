"""Finding the source drawings, wherever this copy happens to live.

Paths were written into the code as they were on the machine it was built on -
``C:\\Users\\s.inman\\Downloads`` and the like. That works exactly once. Moved
to another machine the tests skip in silence and the viewer loses its sheet
crops without saying why, which is worse than failing: a test that skips looks
like one that passes.

So a drawing is looked for by *name*, across the places it could reasonably be,
nearest first:

1. ``$FAB_DRAWINGS`` - an explicit answer, which always wins
2. ``drawings/`` beside the package - where a portable copy keeps them
3. the path recorded in the model, if it still exists
4. ``~/Downloads`` - where they were originally

Nothing here guesses at content. It matches on the drawing number, which is in
every one of these filenames, and returns None rather than the wrong sheet.
"""

from __future__ import annotations

import os
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent

#: Where a portable copy keeps its drawings.
BUNDLED = _ROOT / "drawings"


def roots(recorded: str | Path | None = None) -> list[Path]:
    """Every directory worth looking in, in the order to try them."""
    out: list[Path] = []
    env = os.environ.get("FAB_DRAWINGS")
    if env:
        out.append(Path(env))
    out.append(BUNDLED)
    if recorded:
        p = Path(recorded)
        out.append(p.parent if p.suffix else p)
    out.append(Path.home() / "Downloads")
    seen, unique = set(), []
    for r in out:
        key = str(r).lower()
        if key not in seen:
            seen.add(key)
            unique.append(r)
    return unique


def find(number: str, recorded: str | Path | None = None) -> Path | None:
    """The PDF for a drawing number, or None.

    Matched by glob rather than by a literal name: these filenames carry Polish
    diacritics and a literal written out by hand did not match what was on
    disk, which skipped a whole test module without a word.
    """
    for root in roots(recorded):
        try:
            hits = sorted(root.glob(f"*{number}*.pdf"))
        except OSError:
            continue
        if hits:
            return hits[0]
    return None


def resolve(recorded: str | Path | None) -> Path | None:
    """The drawing a model refers to, found wherever this copy lives.

    Takes the recorded path if it is still there, and otherwise looks for a
    file of the same name in the places drawings live. A model carried to
    another machine keeps working without being rewritten.
    """
    if not recorded:
        return None
    p = Path(recorded)
    if p.is_file():
        return p
    for root in roots():
        cand = root / p.name
        if cand.is_file():
            return cand
    # Last resort: the drawing number out of the filename.
    import re
    m = re.search(r"\b(\d{7,8})\b", p.name)
    return find(m.group(1)) if m else None


#: Where built models and their evidence sidecars land. Searched rather than
#: fixed, for the same reason the drawings are: a copy of this work does not
#: keep its output where the machine that built it did, and a test that cannot
#: find one skips in silence.
BUILT_DIRS = ("eltel_out", "built", "out")


def built_models() -> list[Path]:
    """Every feature-evidence sidecar this copy can see, newest first."""
    import os
    roots: list[Path] = []
    env = os.environ.get("FAB_BUILT")
    if env:
        roots.append(Path(env))
    for name in BUILT_DIRS:
        roots.append(_ROOT / name)
        roots.append(_ROOT.parent / name)
    out: list[Path] = []
    for r in roots:
        try:
            out.extend(r.glob("*.Fabrication_Features.json"))
        except OSError:
            continue
    return sorted(set(out), key=lambda p: -p.stat().st_mtime)
