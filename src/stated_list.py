"""Read the cutting list the sheet prints about itself.

Most of this corpus is not a puzzle. Two hundred and forty of its two hundred
and ninety-six sheets carry a table in ordinary extractable text::

    M1052  UB178*102*19  S355-JR  1  5313.6  3.93  99.4
    Mark   Profile       Grade    QTY Length Area  Weight

- the mark, the section, the grade and the length, stated by the issuer, in
words, needing no measurement at all. Until this existed none of it was read:
the pipeline found nothing on those sheets, they fell through to the
single-part detail reader, and a 178 mm universal beam came back as a flat
plate five metres thick because that reader knows only flats and was handed a
beam.

**The sheet's own statement outweighs anything inferred from its geometry.**
That is already the rule for a stated flat size, and it is the rule here. A
measured dimension is evidence about the drawing; a printed one is the
issuer telling you the answer. Where the table states a value this reader is
believed over any reading taken off the views, and where it states nothing it
says nothing rather than filling the gap.

This reads the *drawing*. It is not the NC1 and not a model - those remain
checks and never sources, the standing rule of all of this work.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

#: The table's own headings, in the order they are printed. Found by name
#: rather than by position, because the table sits in a different corner of
#: every sheet format in the corpus.
HEADINGS = ("Mark", "Profile", "Grade", "QTY", "Length", "Area", "Weight")

#: Two spans belong to the same printed row if their tops agree this closely,
#: in points. The headings themselves straddle two y values - "Mark" sits a
#: point above "Profile" on every sheet here - so this cannot be exact.
ROW_PT = 4.0

#: How far above the heading row a data row may sit and still belong to the
#: table. The rows are printed upwards from the headings.
TABLE_PT = 160.0

#: "STEEL GRADE: S355-JR" in the general notes - the sheet's default grade,
#: which the table normally repeats.
#: One token, not a run of them. Spans are joined with spaces to search, so
#: a greedy class ran straight through the rest of the notes and returned
#: "S275 N.T.S. / ALL HOLES 22.0 PRIMER" as the grade.
NOTE_GRADE = re.compile(r"STEEL\s+GRADE\s*:\s*(S\d{3}[A-Z0-9+\-/]*)", re.I)

#: "ALL HOLES: 22.0 Dia. UNO" - every hole on the sheet unless noted
#: otherwise. Worth having: it is the stated diameter, against which a
#: measured circle is only a plotted approximation.
NOTE_HOLES = re.compile(r"ALL\s+HOLES\s*:\s*(\d+(?:\.\d+)?)\s*DIA", re.I)

NOTE_FINISH = re.compile(r"FINISH\s*:\s*([A-Z][A-Z0-9+\-]*)", re.I)

#: A grade as this issuer writes it: S355-JR, S275, S355J2+N.
GRADE = re.compile(r"^S\d{3}")

#: A section designation, as against whatever else is printed in the band
#: above the table. The revision block sits there on every sheet in this
#: corpus and its own headings - "Rev By Date Details" - read as a part
#: called Rev made of Date until a row had to look like a section.
SECTION = re.compile(r"^[A-Z]{1,4}[-\s]?\d", re.I)

#: The section family a designation belongs to, and the DSTV code a machine
#: reads it as. Taken off the front of the designation, which is how every
#: one of these is written: UB178*102*19, PFC-150*75*18, RSA200*100*10.
FAMILIES = {
    "UB": ("UB", "I"), "UC": ("UC", "I"), "UBP": ("UBP", "I"),
    "IPE": ("IPE", "I"), "HE": ("HE", "I"), "HEA": ("HEA", "I"),
    "HEB": ("HEB", "I"), "HEM": ("HEM", "I"),
    "PFC": ("PFC", "U"), "UPN": ("UPN", "U"), "PFD": ("PFD", "U"),
    "RSA": ("RSA", "L"), "L": ("L", "L"),
    "SHS": ("SHS", "M"), "RHS": ("RHS", "M"), "CHS": ("CHS", "RO"),
    "FLT": ("FLT", "B"), "PL": ("PL", "B"), "PLT": ("PL", "B"),
    "BL": ("PL", "B"), "ROD": ("ROD", "RU"),
}


#: "PLT12*151.8" - a plate written as its thickness by its width. Flats are
#: the one family where the printed designation is not the section name: a
#: flat is not a catalogued section at all but a catalogued thickness cut to
#: whatever width is wanted, so the thickness names it and the width is a
#: dimension of the part like its length.
PLATE_SIZE = re.compile(
    r"^((?:PLT|PL|FLT|BL)\s*(\d+(?:\.\d+)?))\s*[*xX\u00d7]\s*(\d+(?:\.\d+)?)$",
    re.I)


@dataclass
class Row:
    """One line of the printed cutting list."""

    mark: str | None = None
    designation: str | None = None
    grade: str | None = None
    quantity: int | None = None
    length_mm: float | None = None
    area_m2: float | None = None
    weight_kg: float | None = None
    #: What the sheet printed, before a plate's width was taken out of it.
    stated_designation: str | None = None
    #: A plate's width and thickness, where the designation carried them.
    #: Both, and that is the whole of a plate's section: a flat has one
    #: thickness through it. Web and flange thickness belong to I, U, RO and
    #: M sections, which are made of two different thicknesses, and mean
    #: nothing on a B profile.
    width_mm: float | None = None
    thickness_mm: float | None = None

    @property
    def family(self) -> str | None:
        return _family(self.designation)[0]

    @property
    def dstv_code(self) -> str | None:
        return _family(self.designation)[1]


@dataclass
class Stated:
    """Everything the sheet says about itself in words."""

    rows: list[Row] = field(default_factory=list)
    grade: str | None = None
    hole_diameter_mm: float | None = None
    finish: str | None = None

    def __bool__(self) -> bool:
        return bool(self.rows)


def _family(designation: str | None) -> tuple[str | None, str | None]:
    """The family and DSTV code a designation names, longest prefix first."""
    s = (designation or "").strip().upper()
    if not s:
        return None, None
    for pre in sorted(FAMILIES, key=len, reverse=True):
        if s.startswith(pre):
            return FAMILIES[pre]
    return None, None


def _spans(page) -> list[dict]:
    """Every piece of printed text on the sheet, with where it sits."""
    out = []
    for block in page.get_text("dict").get("blocks", []):
        for line in block.get("lines", []):
            for sp in line.get("spans", []):
                text = (sp.get("text") or "").strip()
                if not text:
                    continue
                x0, y0, x1, y1 = sp["bbox"]
                out.append({"text": text, "x0": x0, "y0": y0, "x1": x1,
                            "cx": (x0 + x1) / 2.0, "cy": (y0 + y1) / 2.0})
    return out


def _heading_row(spans) -> tuple[float, dict] | None:
    """The table's heading row: its y, and each heading's centre x.

    All seven are required. A sheet with a stray "Length" dimension label on
    it would otherwise be read as a table and a dimension taken for a part.
    """
    for sp in spans:
        if sp["text"] != "Mark":
            continue
        near = [o for o in spans if abs(o["y0"] - sp["y0"]) <= ROW_PT]
        found = {}
        for head in HEADINGS:
            hit = next((o for o in near
                        if o["text"].upper() == head.upper()), None)
            if hit is None:
                break
            found[head] = hit["cx"]
        if len(found) == len(HEADINGS):
            return sp["y0"], found
    return None


def _rows_above(spans, y_head: float, columns: dict) -> list[list[dict]]:
    """The printed rows of the table, grouped by the line they sit on."""
    left = min(columns.values()) - 40.0
    right = max(columns.values()) + 60.0
    body = [s for s in spans
            if y_head - TABLE_PT <= s["y0"] < y_head - 1.0
            and left <= s["cx"] <= right]
    rows: dict[float, list[dict]] = {}
    for s in sorted(body, key=lambda s: (s["y0"], s["x0"])):
        key = next((k for k in rows if abs(k - s["y0"]) <= ROW_PT), None)
        rows.setdefault(s["y0"] if key is None else key, []).append(s)
    return [v for _k, v in sorted(rows.items())]


def _to_row(cells: list[dict], columns: dict) -> Row | None:
    """One printed line, read into the columns it is printed under.

    By nearest column centre rather than left to right. Reading in order is
    right only while every column is filled; a blank one shifts every value
    after it along by a place, which turns a length into an area and puts a
    grade where a section should be.
    """
    picked: dict[str, str] = {}
    for cell in cells:
        head = min(columns, key=lambda h: abs(columns[h] - cell["cx"]))
        if abs(columns[head] - cell["cx"]) > 60.0 or head in picked:
            continue
        picked[head] = cell["text"]

    def num(head):
        try:
            return float(picked.get(head, "").replace(",", ""))
        except ValueError:
            return None

    mark = picked.get("Mark")
    designation = picked.get("Profile")
    grade = picked.get("Grade")
    if not mark or not designation:
        return None
    # The headings repeat on some sheets below the rows; and a row that
    # states no section states nothing worth having.
    if mark.upper() in {h.upper() for h in HEADINGS}:
        return None
    if grade and not GRADE.match(grade.upper()):
        grade = None
    if not SECTION.match(designation):
        return None
    qty = num("QTY")
    if num("Length") is None:
        return None

    # A plate's width comes out of its name and into its own field. The
    # sheet prints PLT12*151.8 and the section is PLT12: writing the width
    # into the designation states it twice, and a part whose name changes
    # with every width matches no catalogue and no machine file.
    stated = designation
    width = thickness = None
    plate = PLATE_SIZE.match(designation.replace(" ", ""))
    if plate:
        designation = plate.group(1).upper()
        thickness = float(plate.group(2))
        width = float(plate.group(3))

    return Row(stated_designation=stated, width_mm=width,
               thickness_mm=thickness,
               mark=mark, designation=designation, grade=grade,
               quantity=int(qty) if qty and qty == int(qty) else None,
               length_mm=num("Length"), area_m2=num("Area"),
               weight_kg=num("Weight"))


def read(page) -> Stated:
    """What the sheet states about its parts, or an empty answer."""
    spans = _spans(page)
    text = " ".join(s["text"] for s in spans)

    out = Stated()
    m = NOTE_GRADE.search(text)
    if m:
        out.grade = m.group(1).strip().rstrip(".").split("  ")[0].strip()
    m = NOTE_HOLES.search(text)
    if m:
        out.hole_diameter_mm = float(m.group(1))
    m = NOTE_FINISH.search(text)
    if m:
        out.finish = m.group(1).strip().rstrip(".").split("  ")[0].strip()

    head = _heading_row(spans)
    if head is None:
        return out
    y_head, columns = head
    for cells in _rows_above(spans, y_head, columns):
        row = _to_row(cells, columns)
        if row is not None:
            out.rows.append(row)
    return out
