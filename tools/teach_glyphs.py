"""Name shapes a reviewer has read, from a blockers file and a mapping.

    py tools/teach_glyphs.py blockers.json 0=6 1=0 2=6 ...

Refuses to rename a shape that is already named: a shape means one character,
and a second opinion about it is a signal that something else is wrong.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from src.vector_glyphs import VectorGlyphBook            # noqa: E402


def main(js: str, pairs: list[str], issuer: str = "eltel_pl") -> None:
    data = json.load(open(js))
    book = VectorGlyphBook.load(issuer)
    before = len(book)
    for p in pairs:
        n, reads = p.split("=", 1)
        key = tuple((q[0], q[1]) for q in data[int(n)][0])
        was = book.read(key)
        if was is not None:
            raise SystemExit(f"shape {n} is already named {was!r} - refusing")
        book.teach(key, reads)
        print(f"  shape {n} -> {reads!r}")
    print(f"{before} -> {len(book)} shapes; saved {book.save()}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
