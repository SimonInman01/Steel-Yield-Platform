"""The issue register: what is open across every drawing, and what was decided.

    py tools/register.py sync <model.ifc>   record this sheet's open questions
    py tools/register.py list [sheet]       what is still open
    py tools/register.py csv  <out.csv>     the register as a spreadsheet
    py tools/register.py import <sheet>     bring an old YAML file in
    py tools/register.py similar <id>       issues that look like the same question
    py tools/register.py link <id> <id>...  say they are one question
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from editor.model_load import load                    # noqa: E402
from editor.resolve import questions_for              # noqa: E402
from src import issue_register as reg                 # noqa: E402


def main(argv) -> None:
    cmd = argv[1] if len(argv) > 1 else "list"
    con = reg.connect()

    if cmd == "sync":
        sheet = load(argv[2])
        seen = set()
        for p in sheet.parts:
            for q in questions_for(p, sheet.plate_details, sheet.parts):
                seen.add(reg.see(con, sheet.sheet_id, p, q))
        closed = reg.sweep(con, sheet.sheet_id, seen)
        print(f"{sheet.sheet_id}: {len(seen)} questions raised, "
              f"{closed} no longer raised")

    elif cmd == "import":
        name = argv[2]
        path = Path(__file__).resolve().parent.parent / "rules" / "decisions" / f"{name}.yaml"
        print(f"imported {reg.import_yaml(con, name, path)} answers from {path.name}")

    elif cmd == "similar":
        n = int(argv[2])
        rows = reg.similar(con, n)
        for r in rows:
            mark = "resolved" if r.resolved else "open"
            print(f"  [{r.id:>3}] {r.sheet}  {r.part:<8} {mark:<8} "
                  f"{r.heading or r.code}")
        if not rows:
            print("  nothing else looks like the same question")

    elif cmd == "link":
        ids = [int(a) for a in argv[2:]]
        cls = reg.link(con, ids)
        print(f"linked as {cls}:")
        for r in reg.members(con, cls):
            mark = f"resolved: {r.resolution}" if r.resolved else "open"
            print(f"  [{r.id:>3}] {r.sheet}  {r.part:<8} {mark}")

    elif cmd == "csv":
        print(reg.to_csv(con, argv[2]))

    else:
        want = argv[2] if len(argv) > 2 else None
        rows = reg.open_issues(con, want)
        for r in rows:
            print(f"  [{r.id:>3}] {r.sheet}  {r.part:<8} {r.heading or r.code}")
        if not rows:
            print("  nothing open")

    s = reg.summary(con)
    print(f"\n{s['issues']} issues across {s['sheets']} sheets: "
          f"{s['resolved']} resolved, {s['open']} open, "
          f"{s['rules_taught']} taught a rule")


if __name__ == "__main__":
    main(sys.argv)
