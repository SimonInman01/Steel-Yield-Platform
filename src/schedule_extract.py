"""Stage 2/3 - part schedule (cutting list) extraction.

The schedule is authoritative for part identity, profile, material, quantity,
length and weight. Cells are bound to columns by header overlap, never by
column index, so a shifted or right-aligned numeric cell still lands correctly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .pdf_vector import SourceIndex, TextObj
from .profile_normalise import to_float

# Canonical column -> accepted header spellings (lowercased, accent-free enough for NL/EN).
COLUMN_VOCAB: dict[str, tuple[str, ...]] = {
    "pos": ("pos", "positie", "mark", "part", "part mark", "merk", "stuk"),
    "profile": ("profiel", "profile", "section", "sectie", "doorsnede"),
    "material": ("materiaal", "material", "grade", "kwaliteit", "staalsoort"),
    "qty": ("aantal", "qty", "quantity", "number", "no.", "stuks", "n"),
    "length": ("lengte (mm)", "lengte", "length (mm)", "length", "lengte(mm)"),
    "weight": ("gewicht (kg)", "gewicht", "weight (kg)", "weight", "massa", "mass"),
}
TOTAL_MARKERS = ("totaal", "total", "sum", "som")


def _vocab() -> dict[str, tuple[str, ...]]:
    """The headings this issuer uses, falling back to the built-in vocabulary."""
    from .notation import active

    return active().columns or COLUMN_VOCAB


@dataclass
class ScheduleRow:
    cells: dict[str, str] = field(default_factory=dict)
    evidence: dict[str, str] = field(default_factory=dict)   # column -> text object id
    y: float = 0.0

    def get(self, col: str) -> str | None:
        v = self.cells.get(col)
        return v.strip() if isinstance(v, str) and v.strip() else None


@dataclass
class Schedule:
    columns: dict[str, tuple[float, float]] = field(default_factory=dict)
    column_evidence: dict[str, str] = field(default_factory=dict)
    rows: list[ScheduleRow] = field(default_factory=list)
    totals: ScheduleRow | None = None
    header_y: float | None = None
    title: str | None = None

    @property
    def found(self) -> bool:
        return bool(self.columns) and bool(self.rows)

    #: The row that came closest to being a header when none was found, and the
    #: words on it nobody recognised. A sheet whose vocabulary is unknown has no
    #: header with three known columns and so has no schedule at all - reporting
    #: the near miss is what turns "no cutting list" into a question somebody can
    #: answer once.
    near_miss: dict = field(default_factory=dict)

    def text_ids(self) -> set[str]:
        """Every text object consumed by the schedule, so downstream stages can
        exclude it from dimension candidates."""
        ids = set(self.column_evidence.values())
        for r in self.rows:
            ids.update(r.evidence.values())
        if self.totals:
            ids.update(self.totals.evidence.values())
        return ids


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.strip().lower())


def _match_column(text: str) -> str | None:
    n = _norm(text).rstrip(":")
    for col, spellings in _vocab().items():
        if n in spellings:
            return col
    for col, spellings in _vocab().items():
        for sp in spellings:
            if n.startswith(sp) and len(n) - len(sp) <= 6:
                return col
    return None


def _rows_by_y(texts: list[TextObj], tol: float = 6.0) -> list[list[TextObj]]:
    out: list[list[TextObj]] = []
    for t in sorted(texts, key=lambda z: (z.cy, z.x0)):
        if out and abs(t.cy - out[-1][0].cy) <= tol:
            out[-1].append(t)
        else:
            out.append([t])
    for r in out:
        r.sort(key=lambda z: z.x0)
    return out


def extract_schedule(idx: SourceIndex, region: tuple[float, float, float, float] | None = None) -> Schedule:
    """Locate the cutting list by its header signature.

    Searched over the whole sheet by default: a header row carrying three or more
    known column names is a strong, self-validating signature, and unlike a
    geometric band it still works when a section view overlaps the title block.
    """
    texts = [t for t in (idx.texts if region is None else idx.texts_in(*region)) if not t.vertical]
    rows = _rows_by_y(texts)

    header_row = None
    header_map: dict[str, TextObj] = {}
    for row in rows:
        hits: dict[str, TextObj] = {}
        for t in row:
            col = _match_column(t.text)
            if col and col not in hits:
                hits[col] = t
        if len(hits) >= 3:
            header_row, header_map = row, hits
            break

    sched = Schedule()
    if header_row is None:
        best, best_hits = None, {}
        for row in rows:
            if not (2 <= len(row) <= 12):
                continue
            hits = {}
            for t in row:
                col = _match_column(t.text)
                if col and col not in hits:
                    hits[col] = t
            if hits and len(hits) > len(best_hits):
                best, best_hits = row, hits
        if best:
            sched.near_miss = {
                "recognised": {c: t.text.strip() for c, t in best_hits.items()},
                "unrecognised": [t.text.strip() for t in best
                                 if _match_column(t.text) is None and t.text.strip()],
                "row_y": round(best[0].cy, 1),
                "why": "a header needs three known column names; this row had "
                       f"{len(best_hits)}",
            }
        return sched

    sched.header_y = header_row[0].cy
    sched.columns = {c: (t.x0, t.x1) for c, t in header_map.items()}
    sched.column_evidence = {c: t.id for c, t in header_map.items()}

    # Widen each column to the midpoint between neighbouring headers so that
    # right-aligned numbers still fall inside their own column.
    ordered = sorted(sched.columns.items(), key=lambda kv: kv[1][0])
    bounds: dict[str, tuple[float, float]] = {}
    for i, (col, (x0, x1)) in enumerate(ordered):
        left = (ordered[i - 1][1][1] + x0) / 2.0 if i > 0 else x0 - 3.0 * (x1 - x0) - 20.0
        right = (x1 + ordered[i + 1][1][0]) / 2.0 if i + 1 < len(ordered) else x1 + 3.0 * (x1 - x0) + 20.0
        bounds[col] = (left, right)

    def assign(t: TextObj) -> str | None:
        best, best_ov = None, 0.0
        for col, (bx0, bx1) in bounds.items():
            ov = min(t.x1, bx1) - max(t.x0, bx0)
            if ov > best_ov:
                best, best_ov = col, ov
        return best

    for row in rows:
        if row[0].cy <= sched.header_y + 1.0:
            continue
        joined = _norm(" ".join(t.text for t in row))
        srow = ScheduleRow(y=row[0].cy)
        for t in row:
            col = assign(t)
            if col and col not in srow.cells:
                srow.cells[col] = t.text.strip()
                srow.evidence[col] = t.id
        if any(m in joined for m in TOTAL_MARKERS):
            sched.totals = srow
            break
        if srow.get("pos") and (srow.get("profile") or srow.get("length")):
            sched.rows.append(srow)

    return sched


def row_numbers(row: ScheduleRow) -> dict[str, float | None]:
    return {
        "qty": to_float(row.get("qty")),
        "length_mm": to_float(row.get("length")),
        "weight_kg": to_float(row.get("weight")),
    }
