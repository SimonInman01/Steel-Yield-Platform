"""Which shapes on a sheet nobody has named yet, and which of them matter.

The glyph book is taught once per issuer and inherited by every later sheet,
so the honest measure of whether that is working is this number on a drawing
the book has never seen. Restricted to shapes inside part labels, because the
title block and the notes carry no fabrication data and naming them buys
nothing.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import pymupdf                                                  # noqa: E402

from src.eltel_sheet import _strings                            # noqa: E402
from src.vector_glyphs import (VectorGlyphBook, find_glyphs,    # noqa: E402
                               read_run, runs)


def blockers(page, issuer="eltel_pl", out_json=None):
    book = VectorGlyphBook.load(issuer)
    glyphs = find_glyphs(page)
    labels = [(r[0].x0, r[0].y0) for r, t in _strings(page) if t == "x"]

    found: dict = {}
    for run in runs(glyphs):
        _text, missing = read_run(run, book)
        if not missing:
            continue
        y, x0 = run[0].y0, run[0].x0
        # The title block sits bottom right and is name blocks for engineers.
        if x0 > 2280 and y > 1770:
            continue
        if not any(abs(y - ly) < 50 and -80 < x0 - lx < 200 for lx, ly in labels):
            continue
        for g in run:
            if book.read(g.key) is None:
                found.setdefault(g.key, []).append(g)

    order = sorted(found.items(), key=lambda kv: -len(kv[1]))
    print(f"book holds {len(book)} shapes; {len(glyphs)} glyphs on this sheet")
    print(f"{len(order)} unnamed shapes sit inside part labels, "
          f"{sum(len(v) for v in order and found.values())} glyphs")
    for n, (k, gs) in enumerate(order):
        g = gs[0]
        print(f"  {n:>2}  seen {len(gs):>3}x  {g.width:.1f}x{g.height:.1f}  "
              f"at {[(round(q.x0), round(q.y0)) for q in gs[:5]]}")
    if out_json:
        json.dump([[[list(map(float, p)) for p in k],
                    [[g.x0, g.y0, g.x1, g.y1] for g in v]] for k, v in order],
                  open(out_json, "w"))
    return order


if __name__ == "__main__":
    blockers(pymupdf.open(sys.argv[1])[0],
             out_json=sys.argv[2] if len(sys.argv) > 2 else None)
