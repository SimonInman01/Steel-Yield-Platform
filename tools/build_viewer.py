"""Open a part model for review: IFC in, a page you can look at out."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from editor.model_load import load          # noqa: E402
from src.drawings import resolve            # noqa: E402
from editor.viewer import write             # noqa: E402


def main(ifc: str, out: str) -> None:
    sheet = load(ifc)
    found = resolve(sheet.source_path)
    pdf = str(found) if found else None
    if pdf is None:
        print("  the source drawing is not where the model says it is - "
              "the part views will build, the sheet crops will not")
    page = write(sheet, out, pdf)
    todo = [p for p in sheet.parts if p.open_questions]
    print(f"{len(sheet.parts)} parts, "
          f"{sum(len(p.holes) for p in sheet.parts)} holes")
    print(f"{len(todo)} parts with something to resolve:")
    for p in todo:
        for q in p.open_questions:
            print(f"   {p.part_mark:<16} {q[:88]}")
    print(f"\n{page}  ({page.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
