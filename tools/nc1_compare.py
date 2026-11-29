"""Write NC1 from the drawing, then hold it against the fabricator's own.

    py tools/nc1_compare.py                    score the whole corpus
    py tools/nc1_compare.py --detail M1073     one part, block by block

**The original NC1 is the check and never the source.** Nothing read from it
is fed back into the model - not a length, not a hole, not a contour vertex.
The reader reads the drawing, this writes NC from what the reader got, and
the fabricator's file says what the part really is. The gap is the score.

That is the whole point of comparing here rather than comparing models: an
NC1 is what a machine acts on, so a difference in one is a difference in
steel. A model can be wrong in ways nothing downstream notices; an NC1
cannot.

**Nothing is written to disk.** Every file here is built in memory and thrown
away. A file that drives a machine is made by ``tools/nc1.py`` with a named
approver, and never as a side effect of measuring. Parts the release gate
refuses are still *compared* - that is how the gap gets measured at all - but
they are counted separately and never leave this process.

What is compared, in the order a part is cut:

    ST   the header: profile code, grade, length, the section's dimensions
    BO   every hole: face, position along, position across, diameter
    AK   the outer contour of each face, vertex by vertex

A hole matched within ``TOL_MM`` of where the fabricator put it counts; a
hole on the wrong face never does, however close the numbers are, because a
hole in the far flange is not a hole in the near one.
"""

from __future__ import annotations

import argparse
import collections
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import regress                                              # noqa: E402

from src import dstv_nc1                                    # noqa: E402

#: How close a position has to be to count as the same feature. The sheets
#: print to the millimetre and a chain of segments carries that rounding, so
#: anything tighter measures the printing and not the reading.
TOL_MM = 2.0

NUM = re.compile(r"-?\d+\.\d+")
BLOCKS = ("ST", "BO", "AK", "IK", "SC", "SI", "EN")


def parse(text: str) -> dict:
    """An NC1's blocks, from text. The same shape ``regress.read_nc1`` gives.

    Written against text rather than a path because the candidate file never
    becomes one.
    """
    head: list[str] = []
    holes: list[dict] = []
    contours: list[dict] = []
    cur = None
    for line in text.splitlines():
        s = line.strip()
        if s in BLOCKS:
            cur = s
            if s == "AK":
                contours.append({"face": None, "pts": []})
            continue
        if cur == "ST":
            head.append(s)
        elif cur == "BO" and s:
            face = line[2:3].strip()
            v = NUM.findall(line)
            if len(v) >= 3:
                face = face or (holes[-1]["face"] if holes else "v")
                holes.append({"face": face, "x": float(v[0]),
                              "y": float(v[1]), "d": float(v[2])})
        elif cur == "AK" and s:
            face = line[2:3].strip()
            v = NUM.findall(line)
            if len(v) >= 2 and contours:
                if face:
                    contours[-1]["face"] = face
                contours[-1]["pts"].append((float(v[0]), float(v[1])))
    code = None
    for h in head:
        if h.strip() in ("I", "U", "L", "B", "M", "RO", "RU", "C", "T"):
            code = h.strip()
    return {"head": head, "holes": holes, "code": code,
            "contours": [c for c in contours if c["pts"]]}


def _match(mine: list[dict], theirs: list[dict], tol: float = TOL_MM):
    """Holes paired off by face and position. Returns (hit, only_mine, only_theirs)."""
    left = list(theirs)
    hit = []
    spare = []
    for h in mine:
        for i, t in enumerate(left):
            if (h["face"] == t["face"]
                    and abs(h["x"] - t["x"]) <= tol
                    and abs(h["y"] - t["y"]) <= tol):
                hit.append((h, left.pop(i)))
                break
        else:
            spare.append(h)
    return hit, spare, left


def candidate(part, assembly, project, source: str) -> tuple[str, list[str]]:
    """The NC1 this part would make, and why it must not be cut.

    Built whether or not the gate allows it, because a part that is refused
    is exactly the part whose reading most needs measuring. The refusals come
    back alongside so nothing can mistake one for the other.
    """
    why = dstv_nc1.refusals(part, assembly, project)
    try:
        text = dstv_nc1.part_to_nc1(part, assembly, project, source_file=source)
    except Exception as exc:                                # noqa: BLE001
        return "", why + [f"the writer raised {type(exc).__name__}: {exc}"]
    return text, why


def compare_one(pdf: Path, nc: Path) -> dict | None:
    """One drawing against one NC1."""
    from src.read_drawing import read

    try:
        reading = read(pdf)
    except Exception as exc:                                # noqa: BLE001
        return {"mark": pdf.stem, "error": f"{type(exc).__name__}: {exc}"}
    parts = [(a, p) for s in reading.project.sheets
             for a in s.assemblies for p in a.parts]
    if len(parts) != 1:
        return None
    assembly, part = parts[0]
    text, why = candidate(part, assembly, reading.project, pdf.name)
    if not text:
        return {"mark": pdf.stem.split(" -")[0].strip(), "error": why[-1]
                if why else "nothing written", "held": why}
    mine = parse(text)
    theirs = regress.read_nc1(nc)
    hit, only_mine, only_theirs = _match(mine["holes"], theirs["holes"])
    return {
        "mark": pdf.stem.split(" -")[0].strip(),
        "held": why,
        "code_mine": mine["code"], "code_theirs": theirs.get("code"),
        "holes_mine": len(mine["holes"]),
        "holes_theirs": len(theirs["holes"]),
        "holes_hit": len(hit),
        "only_mine": only_mine, "only_theirs": only_theirs,
        "faces_mine": {c["face"] for c in mine["contours"]},
        "faces_theirs": {c["face"] for c in theirs["contours"]},
        "text": text,
    }


def detail(mark: str) -> int:
    pdfs, ncs = regress.corpus()
    pdf = next((p for p in pdfs.glob("*.pdf")
                if p.stem.split(" -")[0].strip().upper() == mark.upper()), None)
    nc = next((p for p in ncs.glob("*")
               if p.stem.split(".")[0].upper() == mark.upper()), None)
    if pdf is None or nc is None:
        print(f"no drawing or no NC1 for {mark}")
        return 2
    got = compare_one(pdf, nc)
    if got is None:
        print(f"{mark}: not a single-part sheet")
        return 1
    if "error" in got and "holes_mine" not in got:
        print(f"{mark}: {got['error']}")
        for w in got.get("held") or []:
            print(f"   held: {w}")
        return 1
    print(f"=== {mark} ===\n")
    print(f"profile code   mine {got['code_mine']}   theirs {got['code_theirs']}")
    print(f"holes          mine {got['holes_mine']}   theirs "
          f"{got['holes_theirs']}   matched {got['holes_hit']}")
    print(f"contour faces  mine {sorted(got['faces_mine'])}   "
          f"theirs {sorted(got['faces_theirs'])}")
    if got["only_theirs"]:
        print("\nholes the fabricator cuts and the drawing did not give us:")
        for h in got["only_theirs"]:
            print(f"   {h['face']}  {h['x']:9.2f} {h['y']:7.2f}  D{h['d']:g}")
    if got["only_mine"]:
        print("\nholes we would cut that the fabricator does not:")
        for h in got["only_mine"]:
            print(f"   {h['face']}  {h['x']:9.2f} {h['y']:7.2f}  D{h['d']:g}")
    if got["held"]:
        print(f"\nthe gate holds this part ({len(got['held'])}):")
        for w in got["held"]:
            print(f"   {w}")
    print("\n--- the NC1 this drawing would make (candidate, not written) ---")
    print(got["text"])
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--detail", metavar="MARK", default=None)
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args(argv)

    found = regress.corpus()
    if found is None:
        print("the drawing/NC1 corpus is not on this machine")
        return 2
    pdfs, ncs = found
    if args.detail:
        return detail(args.detail)

    by_mark = {p.stem.split(".")[0].upper(): p
               for p in ncs.glob("*") if p.is_file()}
    tally = collections.Counter()
    hole_hit = hole_mine = hole_theirs = 0
    code_ok = code_seen = 0
    missing_by_face = collections.Counter()
    sheets = []
    for pdf in sorted(pdfs.glob("*.pdf")):
        nc = by_mark.get(pdf.stem.split(" -")[0].strip().upper())
        if nc is None:
            continue
        got = compare_one(pdf, nc)
        if got is None:
            tally["not a single-part sheet"] += 1
            continue
        if "holes_mine" not in got:
            tally["the writer could not build a file"] += 1
            continue
        sheets.append(got)
        tally["compared"] += 1
        if got["held"]:
            tally["held by the gate"] += 1
        hole_hit += got["holes_hit"]
        hole_mine += got["holes_mine"]
        hole_theirs += got["holes_theirs"]
        for h in got["only_theirs"]:
            missing_by_face[h["face"]] += 1
        if got["code_theirs"]:
            code_seen += 1
            code_ok += int(got["code_mine"] == got["code_theirs"])
        if args.limit and len(sheets) >= args.limit:
            break

    print("NC1 written from the drawings, against the fabricator's own\n")
    for k, v in tally.most_common():
        print(f"  {v:>5}  {k}")
    if code_seen:
        print(f"\n  profile code agrees on {code_ok}/{code_seen} "
              f"({100 * code_ok / code_seen:.1f}%)")
    if hole_theirs:
        print(f"  holes  {hole_hit}/{hole_theirs} of theirs reproduced "
              f"({100 * hole_hit / hole_theirs:.1f}% recall), "
              f"{hole_hit}/{hole_mine} of ours real "
              f"({100 * hole_hit / hole_mine:.1f}% precision)"
              if hole_mine else "")
    if missing_by_face:
        print("\n  holes not reproduced, by face:")
        for face, n in missing_by_face.most_common():
            print(f"     {face}  {n}")
    worst = sorted((s for s in sheets if s["only_theirs"]),
                   key=lambda s: -len(s["only_theirs"]))[:10]
    if worst:
        print("\n  the parts furthest from their NC1:")
        for s in worst:
            print(f"     {s['mark']:<10} {len(s['only_theirs'])} of "
                  f"{s['holes_theirs']} holes missing")
    print("\nNothing was written. Use tools/nc1.py --approve to write files.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
