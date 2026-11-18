"""Write DSTV NC1 for the parts on a drawing that are fit to cut.

    py tools/nc1.py <drawing.pdf> --out nc1/              what would be cut
    py tools/nc1.py <drawing.pdf> --out nc1/ --approve "A Name"

This is a command, not a stage. Reading a drawing and writing IFC never emit
NC as a side effect: a file that drives a machine is made when somebody asks
for one, by name, and not before.

Nothing is written without ``--approve``. Approval is a person's name and it
is recorded on the part, because somebody has to own the decision to cut. Even
then approval only applies to parts that have no blockers of their own - it
cannot override the gate, only satisfy the one condition the gate leaves to a
human.

Run without ``--approve`` to see the gate's verdict on every part and change
nothing, which is the normal way to use this.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from src import dstv_nc1                                   # noqa: E402
from src.nc_release import approve_for_nc, grade_project    # noqa: E402
from src.pipeline import run                                # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("drawing", type=Path)
    ap.add_argument("--out", type=Path, default=ROOT / "nc1")
    ap.add_argument("--approve", metavar="NAME", default=None,
                    help="the reviewer taking responsibility for cutting these "
                         "parts; without it nothing is written")
    args = ap.parse_args(argv)

    if not args.drawing.is_file():
        print(f"no such drawing: {args.drawing}")
        return 2

    project, _diag = run(args.drawing, schema="IFC2X3")
    grade_project(project)

    parts = [(a, p) for s in project.sheets for a in s.assemblies for p in a.parts]
    if args.approve:
        for _a, part in parts:
            approve_for_nc(part, args.approve)

    print(f"{args.drawing.name}\n")
    ready, held = [], []
    for assembly, part in parts:
        why = dstv_nc1.refusals(part, assembly, project)
        (held if why else ready).append((part, why))

    for part, _ in ready:
        print(f"  WOULD CUT  {part.part_mark:12} "
              f"{(part.profile.designation if part.profile else '?'):14} "
              f"{len(part.features.holes or []):3} holes")
    for part, why in held:
        print(f"  HELD       {part.part_mark:12} {why[0]}")
        for extra in why[1:]:
            print(f"                          {extra}")

    if not args.approve:
        print(f"\n{len(ready)} part(s) would be written, {len(held)} held.")
        print("Nothing written: re-run with --approve \"Your Name\" to write them.")
        return 0

    report = dstv_nc1.write(project, args.out, source_file=args.drawing.name)
    print(f"\nwrote {len(report['written'])} file(s) to {args.out}")
    for w in report["written"]:
        print(f"   {w['file']:28} {w['holes_in_file']:3} holes, "
              f"{w['contour_vertices']:3} contour vertices")
    led = report["ledger"]
    mark = "reconciled" if led["reconciled"] else "MISMATCH"
    print(f"\nledger: {led['holes_in_model']} holes in the model, "
          f"{led['holes_in_files']} in the files - {mark}")
    print(f"\nstatus: {report['status']}")
    for u in report["unverified"]:
        print(f"   unverified: {u}")
    return 0 if report["ledger"]["reconciled"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
