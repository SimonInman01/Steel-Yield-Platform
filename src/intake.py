"""Stage 0 - intake and provenance.

Hashes the source, records document control metadata, and classifies the page
as VECTOR / RASTER / MIXED. The raw source is never modified.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pymupdf

from .fabrication_schema import GeometryMode, Provenance

# Tekla writes the project into the PDF subject as "<project> - <number>".
_SUBJECT_RE = re.compile(r"^(?P<name>.+?)\s*-\s*(?P<number>[\w\-/]+)\s*$")
_PDF_DATE_RE = re.compile(r"D:(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})")


def sha256_of(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while block := fh.read(chunk):
            h.update(block)
    return h.hexdigest()


def _iso_date(raw: str | None) -> str | None:
    if not raw:
        return None
    m = _PDF_DATE_RE.search(raw)
    if not m:
        return None
    y, mo, d, hh, mm, ss = m.groups()
    return f"{y}-{mo}-{d}T{hh}:{mm}:{ss}"


def classify_page(page: pymupdf.Page) -> GeometryMode:
    """VECTOR when real drawing paths dominate; RASTER when only images carry content."""
    n_paths = len(page.get_drawings())
    n_images = len(page.get_images(full=True))
    n_text = len(page.get_text("text").strip())

    if n_paths >= 20 and (n_text > 0 or n_paths > 100):
        # Images may still be present (logos, stamps) - that is still vector content.
        return GeometryMode.VECTOR if n_images <= 5 else GeometryMode.MIXED
    if n_images and n_paths < 20:
        return GeometryMode.RASTER
    return GeometryMode.MIXED


def detect_language(page: pymupdf.Page) -> str | None:
    text = page.get_text("text").lower()
    nl_markers = ("vooraanzicht", "bovenaanzicht", "aantal", "gewicht", "lengte", "merk")
    en_markers = ("front view", "top view", "quantity", "weight", "length", "mark")
    nl = sum(1 for m in nl_markers if m in text)
    en = sum(1 for m in en_markers if m in text)
    if nl > en:
        return "nl"
    if en > nl:
        return "en"
    return None


def intake(pdf_path: str | Path, page_index: int = 0) -> tuple[Provenance, pymupdf.Document]:
    path = Path(pdf_path)
    if not path.is_file():
        raise FileNotFoundError(f"Source PDF not found: {path}")

    doc = pymupdf.open(path)
    page = doc[page_index]
    meta = doc.metadata or {}

    project_name = None
    project_number = None
    subject = (meta.get("subject") or "").strip()
    if subject:
        m = _SUBJECT_RE.match(subject)
        if m:
            project_name = m.group("name").strip()
            project_number = m.group("number").strip()
        else:
            project_name = subject

    prov = Provenance(
        source_file=path.name,
        source_path=str(path.resolve()),
        sha256=sha256_of(path),
        file_size=path.stat().st_size,
        page_count=doc.page_count,
        page=page_index + 1,
        source_system=(meta.get("creator") or None),
        producer=(meta.get("producer") or None),
        drawing_title=(meta.get("title") or None),
        drawing_date=_iso_date(meta.get("creationDate")),
        project_name=project_name,
        project_number=project_number,
        # Revision and status are document-control facts. They must come from the
        # title block, not from file metadata - left UNKNOWN until Stage 2 proves them.
        drawing_revision=None,
        drawing_status="UNKNOWN",
        geometry_mode=classify_page(page),
        language=detect_language(page),
    )
    return prov, doc
