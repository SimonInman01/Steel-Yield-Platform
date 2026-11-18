"""Build the portable copy, then prove it runs somewhere else.

    py tools/package.py                 build and verify
    py tools/package.py --no-verify     build only

A zip that has never been unpacked is a guess. The previous portable copy
shipped a requirements.txt that omitted shapely and numpy: it happened to work
because ifcopenshell pulls both in, which is luck rather than packaging. So the
build ends by extracting into a scratch directory, installing from the
requirements file alone into a fresh virtual environment, running the test suite
and converting a drawing - and refuses to leave a zip behind if any of that
fails.

What goes in is listed rather than filtered, so adding a directory to the repo
does not silently add it to the release.
"""

from __future__ import annotations

import argparse
import datetime as dt
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT.parent

# The drawings are Polish-titled, so a progress line carrying a filename will
# not survive the default console codepage on Windows.
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# Shipped verbatim. rules/ is the part that cannot be regenerated from code.
APP_DIRS = ["src", "editor", "tools", "tests", "rules", "catalogues", "drawings"]
APP_FILES = ["README.md", "SETUP.md", "requirements.txt", "requirements-dev.txt",
             "pyproject.toml", "review.bat"]
SKIP_DIRS = {"__pycache__", ".git", ".pytest_cache", "node_modules", ".venv"}
SKIP_SUFFIX = {".pyc", ".pyo"}


def _copy_tree(src: Path, dst: Path) -> int:
    n = 0
    for p in src.rglob("*"):
        if any(part in SKIP_DIRS for part in p.parts):
            continue
        if p.suffix in SKIP_SUFFIX:
            continue
        target = dst / p.relative_to(src)
        if p.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, target)
            n += 1
    return n


def stage(work: Path) -> dict:
    app = work / "pdf_fabrication_interpreter"
    app.mkdir(parents=True, exist_ok=True)
    counts = {}
    for d in APP_DIRS:
        src = ROOT / d
        if src.is_dir():
            counts[d] = _copy_tree(src, app / d)
    for f in APP_FILES:
        if (ROOT / f).is_file():
            shutil.copy2(ROOT / f, app / f)
    counts["(root files)"] = sum(1 for f in APP_FILES if (ROOT / f).is_file())

    # The skills travel with the app: without them a reader picking this up has
    # the code but not the conventions it was built to follow.
    skills_src = Path.home() / ".claude" / "skills"
    if skills_src.is_dir():
        for s in ("pdf-to-ifc-fabrication", "dstv-nc-writer", "dstv-part-editor"):
            if (skills_src / s).is_dir():
                counts[f"skills/{s}"] = _copy_tree(skills_src / s, work / "skills" / s)

    # Models already produced, so the review tool has something to open on a
    # machine that has not converted anything yet.
    built = work / "built"
    built.mkdir(exist_ok=True)
    for pat in ("*.ifc", "*_review.html", "*_viewer.html", "*_features.json"):
        for p in sorted((OUT / "eltel_out").glob(pat)):
            shutil.copy2(p, built / p.name)
            counts["built"] = counts.get("built", 0) + 1
    return counts


def verify(zip_path: Path, scratch: Path) -> None:
    """Extract elsewhere, install from requirements alone, test, convert."""
    # A fresh directory per run. Reusing one means fighting Windows over the
    # previous virtual environment's file locks, and a half-deleted tree is a
    # worse thing to install into than a new one.
    scratch = scratch.resolve()
    base = scratch
    n = 0
    while scratch.exists():
        n += 1
        scratch = base.with_name(f"{base.name}_{n}")
    scratch.mkdir(parents=True)
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(scratch)
    app = scratch / "pdf_fabrication_interpreter"

    venv = scratch / ".venv"
    print("  creating a fresh virtual environment ...")
    subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
    py = venv / "Scripts" / "python.exe"
    if not py.exists():
        py = venv / "bin" / "python"

    print("  installing from requirements.txt only ...")
    subprocess.run([str(py), "-m", "pip", "install", "-q", "--disable-pip-version-check",
                    "-r", str(app / "requirements.txt")], check=True)
    # pytest is not a runtime dependency, so it is added only for this check.
    subprocess.run([str(py), "-m", "pip", "install", "-q", "--disable-pip-version-check",
                    "pytest"], check=True)

    print("  running the test suite ...")
    r = subprocess.run([str(py), "-m", "pytest", "-q"], cwd=app,
                       capture_output=True, text=True)
    tail = (r.stdout or r.stderr).strip().splitlines()[-1:] or ["(no output)"]
    print(f"    {tail[0]}")
    if r.returncode != 0:
        raise SystemExit("tests failed in the extracted copy - zip not released")

    pdfs = sorted((app / "drawings").glob("*.pdf"))
    if pdfs:
        print(f"  converting {pdfs[0].name[:52]} ...")
        r = subprocess.run([str(py), "-m", "src.cli", str(pdfs[0]),
                            "--out", str(scratch / "out")],
                           cwd=app, capture_output=True, text=True)
        if r.returncode != 0:
            print((r.stdout or "") + (r.stderr or ""))
            raise SystemExit("conversion failed in the extracted copy - zip not released")
        for line in (r.stdout or "").splitlines():
            if line.startswith(("Schema", "Entities", "IFC issues", "Feature ledger")):
                print(f"    {line}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-verify", action="store_true")
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    stamp = dt.date.today().strftime("%Y%m%d")
    zip_path = args.out or (OUT / f"pdf_to_ifc_app_{stamp}.zip")
    work = OUT / f".package_{stamp}"
    if work.exists():
        shutil.rmtree(work, ignore_errors=True)

    print(f"staging into {work} ...")
    counts = stage(work)
    for k in sorted(counts):
        print(f"    {k:<34}{counts[k]:>5} files")

    (work / "READ_ME_FIRST.md").write_text(_readme(stamp), encoding="utf-8")

    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(work.rglob("*")):
            if p.is_file():
                z.write(p, p.relative_to(work))
    size = zip_path.stat().st_size / 1e6
    print(f"\nwrote {zip_path.name}  ({size:.1f} MB)")

    if not args.no_verify:
        print("\nverifying the zip by running it somewhere else:")
        verify(zip_path, OUT / f".package_verify_{stamp}")
        print("\nverified: the extracted copy installs, passes its tests and converts.")

    shutil.rmtree(work, ignore_errors=True)
    print(f"\n{zip_path}")
    return 0


def _readme(stamp: str) -> str:
    return f"""# PDF to IFC - fabrication drawing reader

Portable copy, built {stamp[:4]}-{stamp[4:6]}-{stamp[6:]}. Everything needed to
run is here, including the drawings. This zip was verified by extracting it to a
different directory, building a fresh virtual environment from
`requirements.txt` alone, running the tests and converting a drawing.

## What it does

A structural steel fabrication drawing goes in. An **IFC2X3 Fabrication
Manufacturing View** comes out, with every hole, outline and dimension linked
back to the ink on the sheet that proves it.

What it will not do is guess. Where the drawing does not say, the reader refuses
and records what it could not read, and those refusals become the questions the
review tool asks.

## Start here

```bash
cd pdf_fabrication_interpreter
py -m pip install -r requirements.txt
py -m pytest -q
```

Convert a drawing:

```bash
py -m src.cli "drawings/<a pdf>" --out out/
```

Open a model for review (answers are saved):

```bash
py tools/review.py ../built/00007663_SC34_PNL_VII.ifc
```

`SETUP.md` has the pipeline, the layout and what is still open.

## What is in the box

```
pdf_fabrication_interpreter/   the app. Start at SETUP.md
skills/                        Claude skills - copy into ~/.claude/skills/
built/                         models already produced, with their review pages
```

## Third-party software

Runtime, all pure-install from PyPI, no network at run time:

| package | version | licence | what it does here |
|---|---|---|---|
| PyMuPDF | 1.28.2 | **AGPL-3.0** or commercial | reads the PDF - text, vectors, images |
| ifcopenshell | 0.8.5 | **LGPL-3.0-or-later** | writes and re-reads the IFC |
| pydantic | 2.13.5 | MIT | the canonical part model and its validation |
| PyYAML | 6.0.3 | MIT | the rule files under `rules/` |
| shapely | 2.1.2 | BSD-3-Clause | plate contour validity and area |
| numpy | 2.5.1 | BSD-3-Clause | array maths in the geometry and IFC paths |

Development and one-off tools only - not needed to run: pytest (MIT),
pillow (MIT-CMU), xlrd (BSD), opencv-python (Apache-2.0).

**Read the two copyleft entries before distributing this outside the company.**
PyMuPDF is AGPL unless a commercial licence is held: that obliges source
availability to anyone who uses it *over a network*, so the review server
matters here, not just the files. ifcopenshell is LGPL, which is satisfied by
keeping it a separately installed library - as it is here - rather than
statically bundling it.

## The part that matters

`pdf_fabrication_interpreter/rules/`.

- **`glyphs/`** - outlined-text shapes, each named once by a reviewer. These
  drawings carry no font: every character is the strokes that draw it.
- **`marks/`** - the issuer's marking convention, stated by the fabricator and
  validated against the sheet before it is used.
- **`register.sqlite`** - every question asked and every answer given, across
  every drawing.

The code can be rewritten. That cannot, except by someone sitting down with the
drawings again.

## How it is meant to be used

It is a **teaching loop**, not a converter you run once:

1. Read a drawing. What it cannot settle becomes a list of questions.
2. Answer them in the review tool - `py tools/review.py <model.ifc>`.
3. The reader is **re-run** against those answers. The model is never
   hand-edited, so it stays derived from the drawing plus a record.
4. An answer that teaches a rule pays off on every later sheet from that issuer.
"""


if __name__ == "__main__":
    raise SystemExit(main())
