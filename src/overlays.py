"""Stage 10 - source evidence overlay.

Draws what the pipeline actually used on top of a copy of the original sheet, so
a reviewer can see which circle became which hole and which rectangle became
which contour. The source PDF itself is never modified.
"""

from __future__ import annotations

from pathlib import Path

import pymupdf

from .fabrication_schema import FabricationProject, ReleaseState
from .pdf_layout import Layout
from .pdf_vector import SourceIndex

RED = (0.85, 0.10, 0.10)
GREEN = (0.05, 0.55, 0.20)
BLUE = (0.10, 0.35, 0.85)
ORANGE = (0.95, 0.55, 0.05)
GREY = (0.45, 0.45, 0.45)


def build_overlay(pdf_path: str | Path, out_path: str | Path, idx: SourceIndex,
                  layout: Layout, project: FabricationProject, diag: dict,
                  page_index: int = 0) -> Path:
    doc = pymupdf.open(str(pdf_path))
    page = doc[page_index]
    shape = page.new_shape()

    if layout.frame:
        shape.draw_rect(pymupdf.Rect(*layout.frame))
        shape.finish(color=GREY, width=1.0, dashes="[6 6] 0")
    if layout.title_block:
        shape.draw_rect(pymupdf.Rect(*layout.title_block))
        shape.finish(color=BLUE, width=1.5, dashes="[4 4] 0")

    for v in layout.views:
        if not v.bbox:
            continue
        shape.draw_rect(pymupdf.Rect(*v.bbox))
        shape.finish(color=ORANGE, width=1.2)

    # Circles the pipeline consumed as holes, coloured by validation state.
    validated_ids: set[str] = set()
    candidate_ids: set[str] = set()
    for _asm, part in project.all_parts():
        for h in part.features.holes:
            target = validated_ids if h.validation_status == ReleaseState.VALIDATED else candidate_ids
            target.update(h.evidence.source_object_ids)
    for c in idx.circles:
        if c.id in validated_ids:
            colour, width = GREEN, 2.2
        elif c.id in candidate_ids:
            colour, width = RED, 2.2
        else:
            continue
        shape.draw_circle(pymupdf.Point(c.cx, c.cy), c.r + 3.0)
        shape.finish(color=colour, width=width)

    shape.commit()

    # Annotations - drawn after commit so text sits on top.
    for v in layout.views:
        if v.bbox:
            page.insert_text(
                pymupdf.Point(v.bbox[0], max(v.bbox[1] - 6, 10)),
                f"{v.view_id} {v.label} [{v.kind}]",
                fontsize=13, color=ORANGE,
            )
    y_note = 60
    for g in diag.get("geometry") or []:
        if g.get("contour") == "NOT_FOUND":
            continue
        hc = g.get("hole_check") or {}
        if g.get("contour") == "SCHEDULE_DERIVED":
            text = (f"{g['part']}: {g.get('contour_mm')} mm from schedule "
                    f"(face not drawn) - base solid only")
            colour = ORANGE
        else:
            text = (f"{g['part']}: contour {g.get('contour_mm')} mm | "
                    f"holes {g.get('holes', 0)} | dims corroborated "
                    f"{hc.get('corroborated')}/{hc.get('checked')}")
            colour = GREEN
        page.insert_text(pymupdf.Point(40, y_note), text, fontsize=15, color=colour)
        y_note += 20

    legend = [
        ("green circle", "hole VALIDATED against explicit dimensions", GREEN),
        ("red circle", "hole CANDIDATE - not fully corroborated", RED),
        ("orange box", "segmented view", ORANGE),
        ("blue box", "title block / schedule band", BLUE),
    ]
    y = 90
    for name, desc, colour in legend:
        page.insert_text(pymupdf.Point(40, y), f"{name}: {desc}", fontsize=12, color=colour)
        y += 18
    page.insert_text(
        pymupdf.Point(40, y + 6),
        f"SOURCE EVIDENCE OVERLAY - {project.source_status} - not for manufacture",
        fontsize=14, color=RED,
    )

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_path))
    doc.close()
    return out_path
