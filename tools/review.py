"""Open a part model for review, and record what the reviewer decides.

    py tools/review.py <model.ifc>                   serve it, answers saved
    py tools/review.py <model.ifc> --page out.html   a file, answers NOT saved
    py tools/review.py <model.ifc> --import a.json   take in answers made in
                                                     a read-only copy

On Windows, review.bat does the first of these without a terminal.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from editor.model_load import load        # noqa: E402
from src.drawings import resolve          # noqa: E402
from editor.resolve import questions_for  # noqa: E402
from editor.server import serve           # noqa: E402
from editor.viewer import build, write    # noqa: E402


def main(argv) -> None:
    ifc = argv[1]
    sheet = load(ifc)
    # The model records where the drawing was when it was read. On another
    # machine that path is meaningless, so the sheet is looked for by name
    # rather than the crops silently disappearing.
    found = resolve(sheet.source_path)
    pdf = str(found) if found else None
    if pdf is None:
        print("the source drawing was not found - the part views will build, "
              "the sheet crops will not. Set FAB_DRAWINGS to the folder "
              "holding the PDFs, or put them in drawings/")
    elif str(found) != sheet.source_path:
        print(f"drawing found at {found}")

    asked = [(p, q) for p in sheet.parts
             for q in questions_for(p, sheet.plate_details, sheet.parts)]
    print(f"{len(sheet.parts)} parts, {sum(len(p.holes) for p in sheet.parts)} "
          f"holes, {len(asked)} questions")
    for p, q in asked:
        print(f"   {p.part_mark:<8} {q.heading}")
        for o in q.options:
            print(f"        - {o.label}" + ("   [teaches a rule]" if o.teaches else ""))

    if "--import" in argv:
        import json
        from src import issue_register as reg
        con = reg.connect()
        rows = json.loads(Path(argv[argv.index("--import") + 1]).read_text(
            encoding="utf-8"))
        for r in rows:
            reg.answer(con, sheet.sheet_id, str(r["part"]), r["question"],
                       r["answered"], r.get("value"), bool(r.get("teaches")),
                       r.get("author") or "reviewer")
        print(f"took in {len(rows)} answers")
        con.close()
        return

    if "--page" in argv:
        out = argv[argv.index("--page") + 1]
        print(f"\n{write(sheet, out, pdf, live=False)}")
        return
    print()
    serve(build(sheet, pdf, live=True), sheet.sheet_id,
          port=int(argv[argv.index("--port") + 1]) if "--port" in argv else 8732,
          open_browser="--no-open" not in argv)


if __name__ == "__main__":
    main(sys.argv)
