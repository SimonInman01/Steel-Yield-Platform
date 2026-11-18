"""Features built from what the sheet prints, with nothing measured.

A scale exists only so that something can be measured, and measuring is what a
fabrication drawing is written to make unnecessary. AN1 prints its four hole
stations as running ordinates, its diameter as a callout and its edge distance
as a number; none of that needs a scale, and none of it needs the elevation to
be drawn to length. The band search - which does need both - refuses the sheet
because the view is shortened, and four fully dimensioned holes were lost.

So this route reads the printed numbers and uses the drawing's geometry only to
*corroborate* them:

- the chain gives the stations, and is trusted only where a run of it closes on
  the member's own length
- the circles give the count, which must agree with the chain
- the callout gives the diameter
- the printed edge distance gives the position across the face, read against the
  span the profile code says that face has

Where the drawing does not say, this says nothing. It never measures a position
it could not read, because a hole in the wrong place is worse than a hole nobody
has placed - the missing one is visible.
"""

from __future__ import annotations

import collections
import re

from .dstv_faces import across_span_mm, face_for_view, faces_of
from .fabrication_schema import Hole, ReleaseState, SourceEvidence
from .geometry_reconstruct import stations_from_chain

#: Circles this far apart in y are the same row of holes.
ROW_TOL_PT = 3.0
#: Two circles at the same centre and radius are one hole drawn twice.
SAME_HOLE_PT = 0.5
#: A view sits above its own label, so this much slack puts a row inside it.
LABEL_SLACK_PT = 20.0

_DIA_RE = re.compile(r"[Ø⌀]\s*(\d+(?:[.,]\d+)?)")


def hole_rows(idx, exclude: tuple[float, float, float, float] | None = None) -> list[list]:
    """Rows of drilled holes, as the sheet draws them.

    Circles are de-duplicated first: a sheet commonly strokes each hole twice,
    and the projection symbol in the title block is a circle too. What is left
    of the dominant radius is the hole pattern - dominant rather than measured,
    so no scale is needed to tell a hole from a symbol.

    The radius test alone is not enough, because the symbol's outer circle is
    sometimes drawn at exactly the sheet's hole radius: on B16 it survived as a
    row of one, and on five sheets with no holes at all it *was* the dominant
    radius, so the symbol became the hole pattern. ``exclude`` is the title block,
    where no part is drawn - a structural fact about the sheet rather than a
    measurement, and one that cannot cost a real hole.
    """
    unique = {(round(c.cx, 1), round(c.cy, 1), round(c.r, 2)): c for c in idx.circles}
    if exclude:
        x0, y0, x1, y1 = exclude
        unique = {k: c for k, c in unique.items()
                  if not (x0 <= c.cx <= x1 and y0 <= c.cy <= y1)}
    if not unique:
        return []
    counts = collections.Counter(round(c.r, 2) for c in unique.values())
    dominant = counts.most_common(1)[0][0]
    holes = [c for c in unique.values() if abs(c.r - dominant) <= SAME_HOLE_PT]
    rows: dict[float, list] = {}
    for c in holes:
        key = next((k for k in rows if abs(k - c.cy) <= ROW_TOL_PT), round(c.cy, 1))
        rows.setdefault(key, []).append(c)
    return [sorted(v, key=lambda c: c.cx) for _k, v in sorted(rows.items())]


def view_labels(idx) -> list[tuple[float, str]]:
    """Every view label on the sheet, as (y, kind), read straight from the text.

    Taken from the text index rather than from the built views on purpose. A view
    is only built where the geometry search succeeded, and on exactly these
    sheets it did not - AN1's elevation is broken, so its label sits outside the
    frame the search settled on and the view carrying all four holes never
    existed. The label is on the sheet either way.
    """
    from .pdf_layout import _is_view_label

    out = []
    for t in idx.texts:
        hit = _is_view_label(t)
        if hit and hit[0] != "SECTION":
            out.append((t.cy, hit[0]))
    return sorted(out)


def view_of_row(row, idx) -> str | None:
    """The kind of view a row of holes is drawn in.

    A view sits above its own label, so a row belongs to the first label below
    it. That is the sheet's own layout convention, and reading it costs no
    measurement - which is the point, because these are the sheets nothing may
    be measured on.
    """
    labels = view_labels(idx)
    if not labels:
        return None
    cy = sum(c.cy for c in row) / len(row)
    below = [(y, k) for y, k in labels if y >= cy - LABEL_SLACK_PT]
    return below[0][1] if below else None


def printed_chains(texts, length_mm: float) -> list[list[float]]:
    """Every row of numerals on the sheet that closes on the member's length.

    Closing is what separates a layout chain from the numbers around it. A row
    that merely contains figures says nothing; a row whose run sums to the part's
    own length is the sheet stating where things are along it.
    """
    rows: dict[tuple, list[tuple[float, float]]] = {}
    for t in texts:
        s = t.text.strip().replace(",", ".")
        if not re.fullmatch(r"\d+(\.\d+)?", s):
            continue
        rows.setdefault((t.vertical, round(t.cy / 14.0)), []).append((t.cx, float(s)))
    out = []
    for r in rows.values():
        if len(r) < 3:
            continue
        stations = stations_from_chain([v for _x, v in sorted(r)], length_mm)
        if stations:
            out.append(stations)
    return out


def printed_diameter(texts, default: float | None = None) -> float | None:
    """The diameter callout, e.g. 'Ø18'."""
    seen = []
    for t in texts:
        for m in _DIA_RE.finditer(t.text):
            seen.append(float(m.group(1).replace(",", ".")))
    if not seen:
        return default
    return collections.Counter(seen).most_common(1)[0][0]


def across_from_printed(values: list[float], span_mm: float | None,
                        tol: float = 0.6) -> tuple[float | None, str]:
    """Where across the face the holes sit, from a printed dimension.

    A printed distance that is exactly half the face's span is the centreline,
    which is how a single line of holes down a leg or a web is dimensioned - and
    AN1's 35 is meaningless until it is known to be half of a 70 mm leg. Anything
    else has to be a distance from one edge, and only an unambiguous one is used.
    """
    if not span_mm:
        return None, "FACE_SPAN_UNKNOWN"
    half = span_mm / 2.0
    if any(abs(v - half) <= tol for v in values):
        return half, "CENTRELINE_OF_THE_FACE"
    inside = sorted({v for v in values if 0 < v < span_mm})
    if len(inside) == 1:
        return inside[0], "PRINTED_EDGE_DISTANCE"
    return None, "NO_UNAMBIGUOUS_PRINTED_EDGE_DISTANCE"


def across_chains(texts, span_mm: float | None) -> list[list[float]]:
    """Every column of numerals that closes on the span across the face.

    The mirror of :func:`printed_chains`, read down the view instead of along it.
    A single row of holes is dimensioned to the centreline and needs none of
    this. Two or more rows have a gauge chain, and that is where the centreline
    answer is not merely imprecise but wrong: B46 has two rows of ten on a 300 mm
    web, and both were placed on the centreline - twenty holes drawn as ten,
    stacked in pairs.

    The sheet prints ``150 | 80 | 70`` down that web, once per broken segment,
    which is why the column is grouped by x rather than assumed unique. The
    stations come back as distances from the *bottom* of the face, the datum the
    measured route already uses, ordered to match the rows top-down.
    """
    if not span_mm:
        return []
    cols: dict[float, list[tuple[float, float]]] = {}
    for t in texts:
        if not getattr(t, "vertical", False):
            continue
        raw = (t.text or "").strip().replace(",", ".")
        if not re.fullmatch(r"\d+(\.\d+)?", raw):
            continue
        cols.setdefault(round(t.cx / 14.0), []).append((t.cy, float(raw)))
    out = []
    for col in cols.values():
        if len(col) < 3:
            continue
        stations = stations_from_chain([v for _y, v in sorted(col)], span_mm)
        if stations:
            out.append([round(span_mm - st, 3) for st in stations])
    return out


def holes_from_printed(main, idx, layout, explicit_mm: list[float],
                       uno_diameter: float | None = None) -> tuple[list[Hole], dict]:
    """Every hole the sheet states outright, with nothing measured."""
    profile = main.profile
    length = main.manufacturing_length_mm
    code = getattr(profile, "dstv_code", None) if profile else None
    report: dict = {"route": "PRINTED_DIMENSIONS", "code": code,
                    "rows": 0, "chains": 0, "holes": 0, "why": None}
    if not (profile and profile.resolved and length and faces_of(code)):
        report["why"] = "NO_FACE_MODEL_FOR_THIS_PROFILE"
        return [], report

    rows = hole_rows(idx, getattr(layout, "title_block", None))
    chains = printed_chains(idx.texts, length)
    report["rows"], report["chains"] = len(rows), len(chains)
    if not rows:
        report["why"] = "NO_HOLES_DRAWN"
        return [], report
    if not chains:
        report["why"] = "NO_PRINTED_CHAIN_CLOSES_ON_THE_MEMBER_LENGTH"
        return [], report

    diameter = printed_diameter(idx.texts, uno_diameter)
    if not diameter:
        report["why"] = "NO_DIAMETER_PRINTED"
        return [], report

    # Which rows the sheet actually lays out along the member. The rest belong to
    # a plate section and are that plate's business, not the member's.
    laid_out = [(row, next((c for c in chains if len(c) == len(row)), None))
                for row in rows]
    laid_out = [(row, st) for row, st in laid_out if st is not None]

    # Where each of them sits across the face. One row is dimensioned to the
    # centreline; two or more have a gauge chain, and only the chain can tell
    # them apart - the centreline answer would stack them on top of each other.
    gauge: dict[int, float] = {}
    gauge_basis = ""
    if len(laid_out) > 1:
        _row0, _ = laid_out[0]
        _face0 = face_for_view(code, view_of_row(_row0, idx))
        _span0 = across_span_mm(code, _face0, profile) if _face0 else None
        for chain in across_chains(idx.texts, _span0):
            if len(chain) == len(laid_out):
                gauge = dict(enumerate(chain))
                gauge_basis = "PRINTED_GAUGE_CHAIN"
                break

    out: list[Hole] = []
    placed_rows = 0
    for n, (row, stations) in enumerate(laid_out):
        kind = view_of_row(row, idx)
        face = face_for_view(code, kind)
        if not face:
            continue
        span = across_span_mm(code, face, profile)
        if n in gauge:
            across, basis = gauge[n], gauge_basis
        else:
            across, basis = across_from_printed(explicit_mm, span)
        if across is None:
            continue
        for station in stations:
            out.append(Hole(
                feature_id=f"H{len(out) + 1:03d}",
                diameter_mm=float(diameter),
                x_mm=float(station),
                y_mm=float(across),
                face=face,
                coordinate_status="PRINTED_DIMENSIONS",
                validation_status=ReleaseState.VALIDATED,
                evidence=SourceEvidence(
                    page=1, extraction_method="NATIVE_TEXT", confidence=1.0,
                    raw_value=(f"station {station:g} from the printed chain, "
                               f"{across:g} across face {face} ({basis}), "
                               f"D{diameter:g} printed"),
                ),
            ))
        placed_rows += 1

    report["holes"] = len(out)
    report["gauge"] = gauge_basis or "PER_ROW_ACROSS_THE_FACE"
    if not out:
        report["why"] = "NO_ROW_AGREED_WITH_A_PRINTED_CHAIN"
    else:
        report["rows_placed"] = placed_rows
    return out, report


def adopt_printed_stations(holes, chains: list[list[float]],
                           tol_mm: float = 1.5) -> dict:
    """Correct a measured station to the printed one it agrees with.

    A measured 79.998 and a printed 80 are the same hole, but they are not the
    same evidence: only one of them can drift, and only one of them is what the
    detailer wrote. So the printed value wins wherever the two agree.

    What it may not do is change *which* holes there are. Preferring the printed
    reading outright was tried and cost sixty-two holes across the set, because
    on a sheet with two bolt groups the chain answers for one of them and the
    measuring route had found both. The measured set therefore stands, and each
    of its stations is corrected in place - nothing added, nothing dropped.
    """
    stations = sorted({s for chain in chains for s in chain})
    # Every hole leaves in one of these four, so the counts reconcile against
    # len(holes) and a hole cannot go quietly missing between them.
    report = {"printed_stations": len(stations), "corrected": 0,
              "agreed": 0, "left": 0, "unplaced": 0}
    for h in holes:
        if h.x_mm is None:
            report["unplaced"] += 1
            continue
        near = min(stations, key=lambda s: abs(s - h.x_mm)) if stations else None
        if near is None or abs(near - h.x_mm) > tol_mm:
            report["left"] += 1                 # measured, and the sheet is silent
            continue
        if near != h.x_mm:
            h.x_mm = float(near)
            report["corrected"] += 1
        else:
            report["agreed"] += 1
        h.coordinate_status = "PRINTED_STATION_CORROBORATED"
    return report
