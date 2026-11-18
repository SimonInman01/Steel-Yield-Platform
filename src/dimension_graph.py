"""Stage 5 - dimensional semantic model.

Each printed number becomes a constraint carrying its view, authority and
evidence - not a bare float. Numbers are never re-associated to geometry by
nearest-distance alone; view membership comes from Stage 2.
"""

from __future__ import annotations

import re

from .fabrication_schema import AUTHORITY_RANK, Dimension, DimensionStatus, SourceEvidence
from .pdf_layout import Layout
from .pdf_vector import SourceIndex
from .profile_normalise import repair_glyphs, to_float

_PURE_NUMBER_RE = re.compile(r"^[ØR]?\s*\d+(?:[.,]\d+)?$")
_REFERENCE_RE = re.compile(r"[()\[\]]|REF|TYP|NTS", re.IGNORECASE)
_LIMIT_RE = re.compile(r"MAX|MIN|±", re.IGNORECASE)


def _classify(text: str) -> tuple[str, DimensionStatus]:
    t = repair_glyphs(text).strip()
    if t.startswith("Ø"):
        kind = "diameter"
    elif t.upper().startswith("R"):
        kind = "radius"
    else:
        kind = "linear"
    if _REFERENCE_RE.search(t):
        status = DimensionStatus.REFERENCE
    elif _LIMIT_RE.search(t):
        status = DimensionStatus.LIMIT
    else:
        status = DimensionStatus.CONTROLLING
    return kind, status


def build_dimensions(idx: SourceIndex, layout: Layout) -> list[Dimension]:
    """Every numeric span in the drawing area becomes an explicit dimension.

    Title-block content is excluded by object id, not by a y threshold: a low
    section view can overlap the title-block band, and a threshold would either
    drop its dimensions or swallow schedule numbers.
    """
    claimed = layout.title_block_text_ids
    out: list[Dimension] = []
    n = 0
    for t in idx.texts:
        if t.id in claimed:
            continue
        raw = repair_glyphs(t.text).strip()
        if not _PURE_NUMBER_RE.match(raw):
            continue
        val = to_float(raw.lstrip("ØRr "))
        if val is None or val <= 0:
            continue
        kind, status = _classify(raw)
        view_id = None
        for v in layout.views:
            if t.id in v.text_ids:
                view_id = v.view_id
                break
        n += 1
        out.append(Dimension(
            dimension_id=f"DIM-{n:04d}",
            value_mm=val,
            kind=kind,
            status=status,
            view_id=view_id,
            authority="PART_DETAIL_EXPLICIT",
            authority_rank=AUTHORITY_RANK["PART_DETAIL_EXPLICIT"],
            confidence=1.0,
            evidence=SourceEvidence(
                source_object_ids=[t.id],
                extraction_method="NATIVE_TEXT",
                raw_value=t.text,
            ),
        ))
    return out


def schedule_dimension(dim_id: str, value_mm: float, basis: str, part_ref: str,
                       evidence_ids: list[str], raw: str | None = None) -> Dimension:
    return Dimension(
        dimension_id=dim_id,
        value_mm=value_mm,
        kind="linear",
        status=DimensionStatus.CONTROLLING,
        measurement_basis=basis,
        start_reference=part_ref,
        authority="SCHEDULE",
        authority_rank=AUTHORITY_RANK["SCHEDULE"],
        evidence=SourceEvidence(
            source_object_ids=evidence_ids,
            extraction_method="SCHEDULE_TABLE",
            raw_value=raw,
        ),
    )


def explicit_values(dims: list[Dimension], view_id: str | None = None) -> list[float]:
    """Controlling explicit values, optionally restricted to one view."""
    return sorted({
        d.value_mm for d in dims
        if d.status == DimensionStatus.CONTROLLING
        and (view_id is None or d.view_id == view_id)
    })
