"""Combined PDFs: one file holding many drawing sheets.

The drawing reader reads one sheet. A combined PDF is split into one PDF
per page, named ``<file> p01.pdf``, ``<file> p02.pdf`` ..., and each is
read as the drawing it is - so every sheet keeps its own title block,
parts list, welds and checks, and a sheet that cannot be read does not
lose the others.
"""

from __future__ import annotations

from pathlib import Path

import pymupdf

MAX_PAGES = 2000


def page_count(pdf: Path) -> int:
    with pymupdf.open(pdf) as doc:
        return doc.page_count


def split(pdf: Path, dest: Path) -> list[Path]:
    """One PDF per page in ``dest``; a one-page PDF is returned as it is."""
    pdf = Path(pdf)
    with pymupdf.open(pdf) as doc:
        n = doc.page_count
        if n <= 1:
            return [pdf]
        if n > MAX_PAGES:
            raise ValueError(f"{pdf.name} has {n} pages; more than {MAX_PAGES} is not read")
        dest.mkdir(parents=True, exist_ok=True)
        width = max(2, len(str(n)))
        out = []
        for i in range(n):
            one = pymupdf.open()
            one.insert_pdf(doc, from_page=i, to_page=i)
            p = dest / f"{pdf.stem} p{i + 1:0{width}d}.pdf"
            one.save(p, garbage=3, deflate=True)
            one.close()
            out.append(p)
        return out
