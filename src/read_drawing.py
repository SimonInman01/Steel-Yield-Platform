"""Pick the reader a drawing actually needs, and say which one was used.

There is more than one kind of sheet in this work and they do not read the
same way. The Tekla MERK sheets carry real text and go through the ordinary
pipeline; the Polish SC34 sheets are drawn with outlined glyphs - no fonts, no
extractable text - and have their own reader.

Until this existed the application ran the pipeline on everything. An SC34
sheet came back with nothing, the part list was empty, and the window said
so in no way at all: thirty-three parts were on the sheet and the answer was
a blank page.

So the sheet is identified first, the right reader is used, and the choice is
reported. Where the identification is wrong the fallback catches it - a reader
that returns nothing is not accepted while another has not been tried - and
where *both* return nothing that is said out loud rather than shown as an
empty list.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

#: Below this many characters of extractable text, the sheet is drawn rather
#: than typed: the glyphs are outlines and there is nothing to read with
#: get_text. The SC34 sheets return almost nothing; a Tekla sheet returns
#: hundreds of characters of title block alone.
TEXT_FLOOR = 120


@dataclass
class Reading:
    """What was read, by which reader, and whether it amounts to anything."""

    project: object | None
    diag: dict = field(default_factory=dict)
    reader: str = "none"
    parts: int = 0
    tried: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return self.parts == 0

    @property
    def why_empty(self) -> str:
        return (f"Nothing could be read from this drawing. Tried: "
                f"{', '.join(self.tried) or 'nothing'}. The sheet may be from "
                f"an issuer with no notation profile yet - the reader needs to "
                f"be taught its schedule headings and its words before it can "
                f"find any parts.")


def looks_outlined(pdf: Path) -> bool:
    """Whether the sheet's text is drawn as outlines rather than set in a font."""
    import pymupdf

    with pymupdf.open(pdf) as doc:
        return len(doc[0].get_text().strip()) < TEXT_FLOOR


def _count(project) -> int:
    return sum(len(a.parts) for s in project.sheets for a in s.assemblies)


def _eltel(pdf: Path):
    """The SC34 reader, wrapped so it returns a project like the pipeline does."""
    import hashlib

    import pymupdf

    from .eltel_sheet import build, lay_out
    from .fabrication_schema import (DrawingSheet, FabricationProject,
                                     Provenance)

    data = pdf.read_bytes()
    mark = "".join(c for c in pdf.stem if c.isdigit())[:8] or pdf.stem[:8]
    assembly, report = build(pymupdf.open(pdf)[0], mark)
    # This sheet is a part list: there is no erection position on it, so each
    # piece is laid on a nominal rack. Without it every instance sits at the
    # origin, which the writer correctly reads as "position unknown" and
    # writes without a solid.
    lay_out(assembly)
    sheet = DrawingSheet(
        sheet_id=mark,
        provenance=Provenance(source_file=pdf.name, source_path=str(pdf),
                              sha256=hashlib.sha256(data).hexdigest(),
                              file_size=len(data), page_count=1,
                              source_system="ELTEL"),
        assemblies=[assembly])
    return FabricationProject(sheets=[sheet]), {"eltel_report": report}


def read(pdf: str | Path) -> Reading:
    """Read a drawing with whichever reader suits it.

    Identification first, fallback second. Neither reader is trusted to have
    been the right choice just because it ran: one that comes back with no
    parts while the other has not been tried is not an answer.
    """
    pdf = Path(pdf)
    from .pipeline import run

    order = [("eltel", _eltel), ("pipeline", lambda p: run(p, schema="IFC2X3"))]
    if not looks_outlined(pdf):
        order.reverse()

    out = Reading(project=None)
    for name, fn in order:
        out.tried.append(name)
        try:
            project, diag = fn(pdf)
        except Exception as exc:                      # noqa: BLE001
            out.diag.setdefault("errors", {})[name] = f"{type(exc).__name__}: {exc}"
            continue
        n = _count(project)
        if n or out.project is None:
            out.project, out.diag, out.reader, out.parts = project, diag, name, n
        if n:
            break
    return out
