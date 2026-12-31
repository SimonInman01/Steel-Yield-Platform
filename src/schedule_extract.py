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

#: Headings of columns that are not read but must keep their place. The DRIOUN
#: workshop lists carry "AREA M2" between length and weight; unknown, it was no
#: wall, the weight column reached back over it, and every member was weighed
#: at its paint area - a 305 kg beam came out at 9.37 kg.
OTHER_HEADINGS = ("area", "surface", "oppervlak", "opp.", "paint", "verf")


def _other_heading(text: str) -> bool:
    n = _norm(text)
    return any(n.startswith(h) and len(n) - len(h) <= 8 for h in OTHER_HEADINGS)

#: How many consecutive text lines a table heading may be stacked over, and how
#: far apart they may sit. A heading split over three lines is ordinary in a US
#: bill of material and unknown on the Dutch sheets; reading at most three, and
#: only where they are close together, takes in the one without letting a
#: heading swallow the first row of data on the other.
HEADER_BAND_LINES = 3
HEADER_BAND_PT = 9.0

#: How far the first and last columns may reach beyond their own heading.
OUTER_MARGIN_PT = 26.0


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


def _rotate_texts_90(texts: list[TextObj]) -> list[TextObj]:
    out: list[TextObj] = []
    for t in texts:
        out.append(TextObj(
            id=t.id, text=t.text,
            x0=t.y0, y0=-t.x1, x1=t.y1, y1=-t.x0,
            size=t.size, font=t.font, dir=(1.0, 0.0),
        ))
    return out


def _rotate_texts_90(texts: list[TextObj]) -> list[TextObj]:
    out: list[TextObj] = []
    for t in texts:
        out.append(TextObj(
            id=t.id, text=t.text,
            x0=t.y0, y0=-t.x1, x1=t.y1, y1=-t.x0,
            size=t.size, font=t.font, dir=(1.0, 0.0),
        ))
    return out


def extract_schedule(idx: SourceIndex, region: tuple[float, float, float, float] | None = None) -> Schedule:
    all_texts = idx.texts if region is None else idx.texts_in(*region)
    sched = _extract_schedule_from_texts([t for t in all_texts if not t.vertical])
    if not sched.found:
        v_texts = [t for t in all_texts if t.vertical]
        if len(v_texts) >= 6:
            v_sched = _extract_schedule_from_texts(_rotate_texts_90(v_texts))
            if v_sched.found:
                return v_sched
    return sched


def _extract_schedule_from_texts(texts: list[TextObj]) -> Schedule:
    all_texts = idx.texts if region is None else idx.texts_in(*region)
    sched = _extract_schedule_from_texts([t for t in all_texts if not t.vertical])
    if not sched.found:
        v_texts = [t for t in all_texts if t.vertical]
        if len(v_texts) >= 6:
            v_sched = _extract_schedule_from_texts(_rotate_texts_90(v_texts))
            if v_sched.found:
                return v_sched
    return sched


def _extract_schedule_from_texts(texts: list[TextObj]) -> Schedule:
    """Locate the cutting list by its header signature.

    Searched over the whole sheet by default: a header row carrying three or more
    known column names is a strong, self-validating signature, and unlike a
    geometric band it still works when a section view overlaps the title block.
    """
    rows = _rows_by_y(texts)

    # A heading does not have to sit on one line. The ACY9 bill of material
    # stacks its headings three deep - "Qty" over "Ea.", "Piece" over "Mark",
    # "Steel" over "Grade" - with "Description" and "Length" on a line of their
    # own between them. Read a line at a time that table yields three columns
    # out of nine and no rows at all, and a sheet whose cutting list is sitting
    # right there produces no parts. So a header is a band of up to
    # HEADER_BAND_LINES consecutive lines, and the band that names the most
    # columns wins.
    header_row = None
    header_map: dict[str, TextObj] = {}
    header_repeats: list[TextObj] = []
    for i in range(len(rows)):
        band: list[TextObj] = []
        for j in range(i, min(i + HEADER_BAND_LINES, len(rows))):
            if band and rows[j][0].cy - band[-1].cy > HEADER_BAND_PT:
                break
            # Reading order, so that where two headings name the same column
            # the left one is taken. On four of the ACY9 sheets the title
            # block's own "DESCRIPTION" shares a line with the bill of
            # material's, and taken instead of it the profile column bound
            # eighty points away over the title block.
            band = sorted(band + list(rows[j]), key=lambda t: (t.cy, t.x0))
            hits: dict[str, TextObj] = {}
            repeats: list[TextObj] = []
            for t in band:
                col = _match_column(t.text)
                if not col:
                    if _other_heading(t.text):
                        repeats.append(t)
                    continue
                if col not in hits:
                    hits[col] = t
                elif hits[col].text.rstrip().endswith(":") and not t.text.rstrip().endswith(":"):
                    # "Aantal: 2" over a MERKENPOSLIJST is a label with its value; the
                    # table's own "Aantal" below it is the column.
                    repeats.append(hits[col])
                    hits[col] = t
                else:
                    repeats.append(t)
            if len(hits) > len(header_map):
                header_row, header_map, header_repeats = band, hits, repeats
        if len(header_map) >= 3 and header_row and header_row[0] in rows[i]:
            break
    if len(header_map) < 3:
        header_row, header_map = None, {}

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

    # The bottom of the band, not the top of it. Taking the first line left the
    # rest of the heading to be read as data, and "Weight / Total" then tripped
    # the totals test on the very next line and ended the scan before a single
    # row had been looked at.
    sched.header_y = max(t.cy for t in header_row)
    sched.columns = {c: (t.x0, t.x1) for c, t in header_map.items()}
    sched.column_evidence = {c: t.id for c, t in header_map.items()}

    # Widen each column to the midpoint between neighbouring headers so that
    # right-aligned numbers still fall inside their own column.
    # A heading that names a column already taken still occupies the page. The
    # ACY9 bill of material heads two columns "Qty" - each and total - and only
    # the first is bound; left out of this reckoning, the piece mark column
    # stretches back over the second one and every plate came back marked 2, 4
    # and 6, which are its quantities. A repeated heading cannot be read, but it
    # can hold its ground.
    taken = sorted(list(sched.columns.values())
                   + [(t.x0, t.x1) for t in header_repeats])
    ordered = sorted(sched.columns.items(), key=lambda kv: kv[1][0])

    def _wall(x: float, going_left: bool):
        edges = ([b for _a, b in taken if b <= x + 0.1] if going_left
                 else [a for a, _b in taken if a >= x - 0.1])
        if not edges:
            return None
        return max(edges) if going_left else min(edges)

    bounds: dict[str, tuple[float, float]] = {}
    for col, (x0, x1) in ordered:
        lw, rw = _wall(x0, True), _wall(x1, False)
        # The outermost columns have nothing to stop them, so they are given a
        # margin rather than the run of the page. Unbounded, the last column
        # reached eighty points past its own heading and read the title block:
        # four of the ACY9 sheets came back with members profiled "DRAWN BY".
        edge = min(3.0 * (x1 - x0) + 20.0, OUTER_MARGIN_PT)
        left = (lw + x0) / 2.0 if lw is not None else x0 - edge
        right = (x1 + rw) / 2.0 if rw is not None else x1 + edge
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
        # Only what stands in the table's columns can make a totals line. The VSC
        # sheets print a "Totaaltijd:" sign-off stamp far to the left on the same
        # line as the MERKENPOSLIJST's only row; read as the totals, it ended the
        # table before its one part was taken.
        joined = _norm(" ".join(t.text for t in row if assign(t)))
        srow = ScheduleRow(y=row[0].cy)
        for t in row:
            col = assign(t)
            if col and col not in srow.cells:
                srow.cells[col] = t.text.strip()
                srow.evidence[col] = t.id
        if any(m in joined for m in TOTAL_MARKERS):
            sched.totals = srow
            break
        # A main member is often listed with no piece mark of its own: the line
        # above carries the assembly's mark and this one is what the assembly
        # is made from. Dropping it for having no mark loses the member and
        # leaves a drawing of nothing but its fittings.
        if not srow.get("pos") and srow.get("profile") and srow.get("length"):
            if sched.rows and sched.rows[-1].get("pos") and not sched.rows[-1].get("length"):
                carried = sched.rows.pop()
                srow.cells["pos"] = carried.cells["pos"]
                srow.evidence["pos"] = carried.evidence.get("pos", "")
        if srow.get("pos") and (srow.get("profile") or srow.get("length")):
            sched.rows.append(srow)

    return sched


def row_numbers(row: ScheduleRow) -> dict[str, float | None]:
    return {
        "qty": to_float(row.get("qty")),
        "length_mm": to_float(row.get("length")),
        "weight_kg": to_float(row.get("weight")),
    }
