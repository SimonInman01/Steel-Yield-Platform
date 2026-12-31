"""Measure the reader against the NC1 the fabricator already has.

    py tools/regress.py                 score the corpus, print the scoreboard
    py tools/regress.py --update        record this score as the baseline
    py tools/regress.py --detail M1063  why one part scores what it does

Every other test in this project checks that the reader still does what it did.
This one asks a harder question: how much of the part is it actually getting?
The answer is a number, and the number is allowed to be bad.

**The NC1 is the check and never the source.** Nothing read from it is fed back
into the model - not a length, not a hole, not a grade. The reader reads the
drawing, the NC1 says what the part really is, and this reports the gap. That
is the whole standing rule of this work and it is what makes the measurement
mean anything: a harness that let the answer leak into the reading would score
100% and tell you nothing.

Two numbers per feature, because one hides the failure that matters:

  **recall**     how much of what the NC1 states did the reader find
  **precision**  how much of what the reader claims is actually there

A reader that finds nothing scores zero recall and perfect precision. A reader
that invents holes scores well on recall and badly on precision. Reporting one
without the other is how a reading that is confidently wrong looks finished.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASELINE = ROOT / "tests" / "expectations" / "corpus_baseline.json"

#: How close a position has to be to count as the same feature.
TOL_MM = 2.0

NUM = re.compile(r"-?\d+\.\d+")

#: The marker that makes a BO line a slot rather than a round hole: the
#: letter l straight after a number, as in "0.00l     30.00".
SLOTTED = re.compile(r"\d\.\d+\s*l(?![A-Za-z])")
BLOCKS = ("ST", "BO", "AK", "IK", "SC", "SI", "EN")


def corpus() -> tuple[Path, Path] | None:
    """(drawings, nc1) if this machine has the test corpus."""
    env = os.environ.get("NC_TEST_FILES") or None
    roots = [Path(env)] if env else []
    roots.append(Path(r"C:\Users\s.inman\PDF to IFC\Test Files"))
    for root in roots:
        pdfs, nc = root / "PlotFiles", root / "NC - Copy"
        if pdfs.is_dir() and nc.is_dir():
            return pdfs, nc
    return None


def read_nc1(path: Path) -> dict:
    """What the NC1 says the part is. Read for comparison only."""
    lines = path.read_text(encoding="latin-1").splitlines()
    head, cur, holes, contours = [], None, [], []
    for ln in lines:
        s = ln.strip()
        if s in BLOCKS:
            cur = s
            if s == "AK":
                contours.append({"face": None, "pts": []})
            continue
        if cur == "ST":
            head.append(s)
        elif cur == "BO" and s:
            face = ln[2:3].strip()
            v = NUM.findall(ln)
            if len(v) >= 3:
                # Parenthesised deliberately. Without them Python reads this
                # as "(face or previous) if holes else v", so the first hole
                # of every block was forced onto the web whatever its block
                # said - and a flange hole scored against a web hole is a
                # hole drilled through the wrong side of the member.
                carried = holes[-1]["face"] if holes else "v"
                # A slotted hole carries two more fields - "0.00l  30.00" -
                # and its x is the centre of the hole the slot *starts*
                # from, not the slot's middle. The model stores the middle,
                # which is where the drawing dimensions it, so the check is
                # brought to the same convention here rather than the model
                # being bent to DSTV's.
                travel = 0.0
                if SLOTTED.search(ln) and len(v) >= 5:
                    travel = float(v[4])
                holes.append({"face": face or carried,
                              "x": float(v[0]) + travel / 2.0,
                              "y": float(v[1]),
                              "d": float(v[2]), "travel": travel})
        elif cur == "AK" and s:
            if contours[-1]["face"] is None:
                contours[-1]["face"] = ln[2:3].strip() or "?"
            v = NUM.findall(ln)
            if len(v) >= 3:
                contours[-1]["pts"].append((float(v[0]), float(v[1])))
    # The header's field count is not fixed. Some files open with a "** name"
    # comment line and some do not, so counting from the top is off by one on
    # half the corpus - it read M1063's phase number as its piece mark.
    #
    # The profile code is always the last text field and always immediately
    # before the length, so everything is located from it instead. That holds
    # across all three dialects seen here.
    codes = {"I", "U", "L", "B", "M", "RO", "RU", "C", "SO", "T"}
    at = next((i for i, v in enumerate(head) if v.strip() in codes), None)

    def field(offset):
        i = (at or 0) + offset
        return head[i].strip() if 0 <= i < len(head) else None

    def num(offset):
        try:
            return float((field(offset) or "").split(",")[0])
        except (TypeError, ValueError):
            return None
    # The ST header's last four numbers are the bevels: the start and finish
    # angles on the web, then the same on the flange. Checked rather than
    # assumed - F4101's drawing prints 1 degree and its header reads 0.98,
    # and 128 files in this corpus carry a non-zero one.
    def angle(offset):
        value = num(offset)
        return abs(value) if value else 0.0

    ends = {"START": max(angle(9), angle(11)),
            "FINISH": max(angle(10), angle(12))}
    return {
        "ends": ends,
        "mark": field(-4),
        "grade": field(-3),
        "quantity": field(-2),
        "designation": field(-1),
        "code": field(0),
        "length_mm": num(1),
        "depth_mm": num(2),
        "holes": holes,
        "contours": [c for c in contours if len(c["pts"]) >= 4],
    }


def read_model(pdf: Path) -> dict:
    """What the reader makes of the drawing, on its own.

    Through the same dispatch the application uses, not one reader of the
    three. Calling the pipeline directly measured a path the product does
    not take, and reported nothing read on sheets the product reads fine.
    """
    from src.read_drawing import read as read_any

    reading = read_any(pdf)
    project, diag = reading.project, dict(reading.diag)
    diag["reader"] = reading.reader
    if project is None:
        return {"parts": [], "scale_resolved": False, "reader": "none"}
    parts = [p for s in project.sheets for a in s.assemblies for p in a.parts]
    out = []
    for p in parts:
        out.append({
            "mark": p.part_mark,
            "designation": p.profile.designation if p.profile else None,
            "grade": p.material.grade if p.material else None,
            "length_mm": p.manufacturing_length_mm,
            "holes": [{"face": h.face or "v", "x": h.x_mm, "y": h.y_mm,
                       "d": h.diameter_mm}
                      for h in p.features.holes
                      if h.x_mm is not None and h.y_mm is not None],
            "notches": len(p.features.notch_features or []),
            "corner_cuts": len(p.features.corner_cuts or []),
            "ends": {c.end: c.angle_deg for c in (p.features.end_cuts or [])},
        })
    return {"parts": out, "reader": reading.reader,
            "scale_resolved": bool((diag.get("scale") or {}).get("resolved"))}


def _match(model_holes, nc_holes, tol=TOL_MM):
    """Holes that agree on face, position and diameter. Greedy, nearest first."""
    left = list(nc_holes)
    hit = 0
    for m in model_holes:
        best, at = None, None
        for i, n in enumerate(left):
            if n["face"] != (m["face"] or "v"):
                continue
            if m["d"] and abs(n["d"] - m["d"]) > 0.6:
                continue
            d = abs(n["x"] - m["x"]) + abs(n["y"] - m["y"])
            if d <= tol * 2 and (best is None or d < best):
                best, at = d, i
        if at is not None:
            left.pop(at)
            hit += 1
    return hit


def score_one(pdf: Path, nc: Path) -> dict:
    """One part: what the drawing gave, against what the NC1 says."""
    want = read_nc1(nc)
    try:
        got = read_model(pdf)
    except Exception as exc:
        return {"mark": nc.stem, "error": f"{type(exc).__name__}: {exc}",
                "nc_holes": len(want["holes"])}

    mark = (want["mark"] or nc.stem).strip()
    part = next((p for p in got["parts"]
                 if (p["mark"] or "").strip().upper() == mark.upper()), None)
    if part is None:
        part = got["parts"][0] if len(got["parts"]) == 1 else None

    row = {"mark": nc.stem,
           "reader": got.get("reader", "none"),
           "parts_read": len(got["parts"]),
           "found_the_part": part is not None,
           "nc_holes": len(want["holes"]),
           "model_holes": 0, "holes_matched": 0,
           "designation_ok": False, "length_ok": False, "grade_ok": False,
           "nc_bevels": sum(1 for v in want["ends"].values() if v),
           "model_bevels": 0, "bevels_matched": 0, "ends_square_agreed": 0,
           "nc_contour_vertices": max((len(c["pts"]) for c in want["contours"]),
                                      default=0)}
    if part is None:
        return row
    for end in ("START", "FINISH"):
        stated = want["ends"].get(end, 0.0)
        read_as = part["ends"].get(end, 0.0)
        if read_as:
            row["model_bevels"] += 1
        if stated and read_as and abs(stated - read_as) <= 0.3:
            row["bevels_matched"] += 1
        elif not stated and not read_as:
            row["ends_square_agreed"] += 1
    row["model_holes"] = len(part["holes"])
    row["holes_matched"] = _match(part["holes"], want["holes"])
    row["designation_ok"] = _same_designation(part["designation"],
                                              want["designation"])
    row["grade_ok"] = (part["grade"] or "").replace("-", "").upper() == \
        (want["grade"] or "").replace("-", "").upper()
    if part["length_mm"] and want["length_mm"]:
        row["length_ok"] = abs(part["length_mm"] - want["length_mm"]) <= 1.0
    return row


def _same_designation(a: str | None, b: str | None) -> bool:
    """Profiles written the same way by two systems that do not agree on how."""
    def norm(s):
        s = (s or "").upper().replace(" ", "").replace("X", "*")
        s = re.sub(r"^(PLT|PL|FLT|BL)", "PL", s)
        return s
    return bool(a) and norm(a) == norm(b)


def score(limit: int | None = None, only: str | None = None) -> dict:
    found = corpus()
    if found is None:
        return {"error": "the test corpus is not on this machine"}
    pdfs, ncs = found
    rows = []
    for pdf in sorted(pdfs.glob("*.pdf")):
        mark = pdf.name.split(" -")[0].strip()
        if only and mark != only:
            continue
        nc = ncs / f"{mark}.nc1"
        if not nc.is_file():
            continue
        rows.append(score_one(pdf, nc))
        if limit and len(rows) >= limit:
            break

    tot = Counter()
    for r in rows:
        tot["parts"] += 1
        tot["read"] += 1 if r.get("found_the_part") else 0
        tot["errors"] += 1 if r.get("error") else 0
        tot["nc_holes"] += r.get("nc_holes", 0)
        tot["model_holes"] += r.get("model_holes", 0)
        tot["holes_matched"] += r.get("holes_matched", 0)
        for k in ("designation_ok", "length_ok", "grade_ok"):
            tot[k] += 1 if r.get(k) else 0
        for k in ("nc_bevels", "model_bevels", "bevels_matched",
                  "ends_square_agreed"):
            tot[k] += r.get(k, 0)
    return {"totals": dict(tot), "rows": rows}


def _pct(a, b):
    return 0.0 if not b else round(100.0 * a / b, 1)


def summary(result: dict) -> list[str]:
    # Missing counters read as zero. A scoreboard that raises KeyError
    # because a new measure was added is a scoreboard nobody can print.
    t = Counter(result["totals"])
    hole_recall = _pct(t["holes_matched"], t["nc_holes"])
    hole_prec = _pct(t["holes_matched"], t["model_holes"])
    return [
        f"parts in the corpus      {t['parts']}",
        f"  the reader found       {t['read']}  ({_pct(t['read'], t['parts'])}%)"
        + (f"   errors {t['errors']}" if t["errors"] else ""),
        f"  profile agrees         {t['designation_ok']}",
        f"  length agrees (1 mm)   {t['length_ok']}",
        f"  grade agrees           {t['grade_ok']}",
        f"holes stated by the NC1  {t['nc_holes']}",
        f"  the reader claims      {t['model_holes']}",
        f"  agreeing on face, position and size  {t['holes_matched']}",
        f"  recall {hole_recall}%   precision {hole_prec}%",
        f"end bevels stated by NC1 {t['nc_bevels']}",
        f"  the reader claims      {t['model_bevels']}",
        f"  agreeing on end and angle            {t['bevels_matched']}",
        f"  recall {_pct(t['bevels_matched'], t['nc_bevels'])}%   "
        f"precision {_pct(t['bevels_matched'], t['model_bevels'])}%",
        f"  ends both call square  {t['ends_square_agreed']}",
    ]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--update", action="store_true",
                    help="record this score as the baseline to measure against")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--detail", metavar="MARK", default=None)
    args = ap.parse_args(argv)

    if args.detail:
        result = score(only=args.detail)
        if "error" in result:
            print(result["error"]); return 2
        print(json.dumps(result["rows"], indent=2))
        return 0

    result = score(limit=args.limit)
    if "error" in result:
        print(result["error"])
        return 2
    for line in summary(result):
        print(line)

    if args.update:
        BASELINE.parent.mkdir(parents=True, exist_ok=True)
        BASELINE.write_text(json.dumps(result["totals"], indent=2) + "\n",
                            encoding="utf-8")
        print(f"\nbaseline written to {BASELINE.name}")
        return 0
    if BASELINE.is_file():
        was = json.loads(BASELINE.read_text(encoding="utf-8"))
        moved = {k: (was.get(k), v) for k, v in result["totals"].items()
                 if was.get(k) != v}
        print("\nagainst the baseline: "
              + ("unchanged" if not moved else ", ".join(
                  f"{k} {a} -> {b}" for k, (a, b) in sorted(moved.items()))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
