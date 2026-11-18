"""Plan the trailer loads for one or more built models.

    py tools/trailer_load.py out/plan.html model.ifc [model.ifc ...]
    py tools/trailer_load.py out/plan.html --all

Options:
    --bed 13600x2480    bed length x width in mm
    --payload 24000     kg
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from editor.load_view import write                     # noqa: E402
from editor.model_load import load, load_sidecar       # noqa: E402
from src.drawings import built_models                  # noqa: E402
from src.trailer import plan                           # noqa: E402
from src.weights import of_parts                       # noqa: E402


def _opt(argv, flag, default):
    return argv[argv.index(flag) + 1] if flag in argv else default


def main(argv) -> None:
    out = argv[1]
    bed = _opt(argv, "--bed", "13600x2480")
    bed_l, bed_w = (float(v) for v in bed.lower().split("x"))
    payload = float(_opt(argv, "--payload", "24000"))

    parts, titles = [], []
    if "--all" in argv:
        for m in built_models():
            s = load_sidecar(m)
            parts += s.parts
            titles.append(s.sheet_id)
    else:
        for a in argv[2:]:
            if a.startswith("--") or not a.lower().endswith(".ifc"):
                continue
            s = load(a)
            parts += s.parts
            titles.append(s.sheet_id)
    if not parts:
        raise SystemExit("no models given - pass one or more .ifc, or --all")

    weighed = of_parts(parts)
    p = plan(parts, bed_l, bed_w, payload)
    title = " + ".join(sorted(set(titles)))

    print(f"{title}: {len(parts)} parts, {weighed['total_kg']:,.0f} kg")
    if weighed["unknown"]:
        print(f"  no mass for: {[x.identity for x in weighed['unknown']]}")
    if weighed["provisional"]:
        print(f"  provisional mass: "
              f"{sorted({x.identity for x in weighed['provisional']})}")
    for l in p.loads:
        wpc = l.kg / p.payload_kg * 100
        used = l.width_used_mm(p.bed_length_mm)
        dpc = used / p.bed_width_mm * 100
        print(f"  load {l.number}: {l.kg:>7,.0f} kg ({wpc:>3.0f}% payload), "
              f"{used:>5,.0f} mm across ({dpc:>3.0f}%), {l.pieces:>3} pieces, "
              f"longest {l.longest_mm:,.0f} mm  -> "
              f"{'width' if dpc >= wpc else 'weight'} binds")
    for b in p.over_length:
        print(f"  OVER LENGTH: {b.section} at {b.length_mm:,.0f} mm")
    print(f"\n{write(p, title, weighed, out)}")


if __name__ == "__main__":
    main(sys.argv)
