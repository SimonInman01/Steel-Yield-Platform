"""The section, read off the views instead of taken from the cutting list.

Everywhere else in this reader the profile is a *word*: the cutting list says
``UB203*133*25`` and the catalogue turns that into dimensions. That word is
then used to find the scale, which is used to read every hole and every cut.
So a misread designation is not a wrong label on a right part - it silently
rescales the whole sheet, and nothing downstream can tell.

The views already hold the answer independently. A member is drawn from two
sides, and between them they show four dimensions:

    the elevation   the depth, and the flange thickness inset from each edge
    the plan        the flange width, and the web thickness down its middle

**The ratios between those four identify the section without knowing the
scale.** That matters because the scale is exactly what is in doubt: deriving
it from the stated profile and then using it to check the stated profile
proves nothing. ``b/h``, ``tw/h`` and ``tf/h`` are pure numbers read straight
off the ink, and the catalogue is searched on those.

The scale then falls out of the match rather than being assumed, and the
printed stations are free to disagree with it - which is the check that was
not available before.

**What the views say about the shape**, before any arithmetic:

    a pair of lines down the middle of the plan     a web seen through a
                                                    flange: I section
    one line along an edge of the plan              the web is at one side:
                                                    a channel
    lines inset from both edges of a single band    a hollow section
    no inner line at all                            a flat

This is read-only: it reports what the views say and never edits the model.
Where it disagrees with the cutting list, that disagreement is the finding.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

#: Rows closer than this are the two sides of one drawn line, not two lines.
PAIR_PT = 0.35

#: A gap bigger than this between rows starts a new view - but only as a
#: floor. A fixed threshold cannot work: M1073's flange lines sit 18 pt
#: inside their own band while its two views stand 187 pt apart, so any
#: constant small enough to keep the views apart also cuts the bands up.
#: The sheet is asked instead, and the views are the widest white space on
#: it.
VIEW_GAP_PT = 6.0
VIEW_GAP_SHARE = 0.55

#: A band has to be this tall to be a view of the member rather than a note.
MIN_BAND_PT = 8.0

#: How near the middle of a band a web line has to sit to be called central.
#: An I section's web is on the centre line; a channel's is at the edge.
CENTRED = 0.18

#: Ratios are read off ink a fraction of a millimetre wide, so they are not
#: precise. This is the weight each one carries, worst first: the overall
#: proportion of the section is measured across tens of points and is sound,
#: the web thickness across one or two and is not.
WEIGHTS = {"b_h": 3.0, "tf_h": 1.5, "tw_h": 1.0}

_CAT = Path(__file__).resolve().parent.parent / "catalogues" / "profiles"


def bands_from_rows(rows) -> list[dict]:
    """The member's views, as groups of rows separated by white space.

    Takes the rows as drawn and asks nothing about the section, because the
    section is the question. Each band comes back with its outer edges and
    whatever lines run inside it.
    """
    if not rows:
        return []
    ys: list[float] = []
    for row in sorted(rows):
        y = row[0] if isinstance(row, (tuple, list)) else float(row)
        if not ys or y - ys[-1] > PAIR_PT:
            ys.append(y)
    gaps = [b - a for a, b in zip(ys, ys[1:])]
    split = max(VIEW_GAP_PT, VIEW_GAP_SHARE * max(gaps)) if gaps else VIEW_GAP_PT
    groups: list[list[float]] = [[ys[0]]]
    for y in ys[1:]:
        if y - groups[-1][-1] > split:
            groups.append([y])
        else:
            groups[-1].append(y)
    out = []
    for g in groups:
        if len(g) < 2 or g[-1] - g[0] < MIN_BAND_PT:
            continue
        out.append({"top": g[0], "bottom": g[-1], "height": g[-1] - g[0],
                    "inner": g[1:-1]})
    return out


def _describe(band: dict) -> dict:
    """What one band shows: where its inner lines sit, as fractions."""
    h = band["height"]
    inner = band["inner"]
    at = [(y - band["top"]) / h for y in inner]
    mid = [f for f in at if abs(f - 0.5) <= CENTRED]
    edge = [f for f in at if min(f, 1.0 - f) < CENTRED]
    return {"height": h, "inner": inner, "at": at,
            "central": mid, "near_edge": edge}


def fingerprint(rows) -> dict | None:
    """The four dimensions the two views state, in points.

    Returns ``None`` where the views do not show enough to identify anything,
    which is a better answer than a guess built on one band.
    """
    bands = [dict(b, **_describe(b)) for b in bands_from_rows(rows)]
    if len(bands) < 2:
        return None

    # The plan is the band with a line down its middle - the web, seen
    # through the flange. The elevation is the deeper band whose inner lines
    # hug its two edges, which are the flanges seen on edge.
    plans = [b for b in bands if b["central"]]
    elevs = [b for b in bands if len(b["near_edge"]) >= 2 and not b["central"]]
    if not plans or not elevs:
        return None
    plan = max(plans, key=lambda b: len(b["central"]))
    elev = max(elevs, key=lambda b: b["height"])

    tw = 0.0
    if len(plan["central"]) >= 2:
        tw = (max(plan["central"]) - min(plan["central"])) * plan["height"]
    tf = min(min(f, 1.0 - f) for f in elev["near_edge"]) * elev["height"]
    return {"h_pt": elev["height"], "b_pt": plan["height"],
            "tw_pt": tw, "tf_pt": tf,
            "shape": "I" if len(plan["central"]) >= 2 else "I_SINGLE_WEB_LINE",
            "plan": plan, "elevation": elev}


def _catalogue() -> list[dict]:
    """Every catalogued section, flattened, with its family and class."""
    out = []
    for path in sorted(_CAT.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:                                   # noqa: BLE001
            continue
        for family, block in data.items():
            if family.startswith("_") or not isinstance(block, dict):
                continue
            for name, s in (block.get("sections") or {}).items():
                if not all(s.get(k) for k in ("h", "b", "tw", "tf")):
                    continue
                out.append({
                    "designation": name, "family": family,
                    "catalogue": path.stem,
                    "ifc_profile_class": block.get("ifc_profile_class"),
                    "dstv_code": block.get("dstv_code"),
                    "h": float(s["h"]), "b": float(s["b"]),
                    "tw": float(s["tw"]), "tf": float(s["tf"]),
                    "mass_per_m": s.get("mass_per_m")})
    return out


_SECTIONS: list[dict] | None = None


def sections() -> list[dict]:
    global _SECTIONS
    if _SECTIONS is None:
        _SECTIONS = _catalogue()
    return _SECTIONS


def identify(fp: dict, limit: int = 5) -> list[dict]:
    """Catalogue sections ranked by how well their proportions fit the views.

    Scored on ratios alone, so nothing here depends on the scale. The scale
    is reported per candidate instead, as what it would have to be for that
    section to be the one drawn - which the printed stations can then
    contradict.
    """
    if not fp or not fp.get("h_pt"):
        return []
    want = {"b_h": fp["b_pt"] / fp["h_pt"],
            "tf_h": fp["tf_pt"] / fp["h_pt"],
            "tw_h": (fp["tw_pt"] / fp["h_pt"]) if fp["tw_pt"] else None}
    out = []
    for s in sections():
        have = {"b_h": s["b"] / s["h"], "tf_h": s["tf"] / s["h"],
                "tw_h": s["tw"] / s["h"]}
        err = w = 0.0
        for key, weight in WEIGHTS.items():
            if want[key] is None:
                continue
            err += weight * ((want[key] - have[key]) / have[key]) ** 2
            w += weight
        if not w:
            continue
        out.append(dict(s, error=math.sqrt(err / w),
                        scale_pt_per_mm=fp["h_pt"] / s["h"]))
    out.sort(key=lambda r: r["error"])
    return out[:limit]


def read(rows, stated: str | None = None, stations=()) -> dict:
    """What the views say the section is, and whether the sheet agrees.

    ``stated`` is the cutting list's own word, carried only so the result can
    say whether the two agree. It is never used to find the answer.
    """
    fp = fingerprint(rows)
    if fp is None:
        return {"fingerprint": None, "candidates": [], "agrees": None,
                "why": "NO_SECTION_IN_THE_VIEWS: the views do not show a "
                       "plan and an elevation of the same member"}
    ranked = identify(fp)
    best = ranked[0] if ranked else None
    agrees = None
    if best and stated:
        bare = "".join(c for c in stated.upper() if c.isalnum())
        agrees = bare == "".join(c for c in best["designation"].upper()
                                 if c.isalnum())
    note = ""
    if best and stations:
        xs = [x for x, _v in stations]
        vs = [v for _x, v in stations]
        if len(xs) >= 2 and max(vs) > min(vs):
            along = (max(xs) - min(xs)) / (max(vs) - min(vs))
            note = (f"; along the length the printed ordinates run at "
                    f"{along:.5f} pt/mm against {best['scale_pt_per_mm']:.5f} "
                    f"across the section"
                    + (" - the view is shortened"
                       if along < best["scale_pt_per_mm"] * 0.97 else ""))
    return {
        "fingerprint": fp, "candidates": ranked, "best": best,
        "agrees": agrees,
        "why": (f"SECTION_FROM_THE_VIEWS: depth {fp['h_pt']:.2f} pt, flange "
                f"{fp['b_pt']:.2f} pt, web {fp['tw_pt']:.2f} pt, flange "
                f"thickness {fp['tf_pt']:.2f} pt"
                + (f" -> {best['designation']} at "
                   f"{best['scale_pt_per_mm']:.5f} pt/mm, "
                   f"{100 * best['error']:.1f}% off its proportions"
                   if best else " -> nothing in the catalogue fits")
                + note),
    }
