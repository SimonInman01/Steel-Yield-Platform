"""Build the double-click application, then prove it runs without Python.

    py tools/build_exe.py                 build and verify
    py tools/build_exe.py --no-verify     build only

A reviewer should not need a terminal, a Python install or a pip command. This
produces a folder with an .exe in it that opens a window.

The verification is the point, and it is the same standard tools/package.py
holds: the build ends by running the executable with **Python removed from the
environment** - no PATH entry, no PYTHONHOME, no PYTHONPATH - and refuses to
leave the build behind if it does not start. A frozen application that only
works on the machine that froze it is the normal way this goes wrong, and it
goes wrong silently, because the developer's own Python is quietly supplying
whatever the bundle forgot.

ifcopenshell is the awkward dependency: it ships compiled extension modules
and data that PyInstaller's analysis does not find by following imports. They
are collected explicitly below rather than left to luck.
"""

from __future__ import annotations

import argparse
import os
import shutil
import tempfile
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

#: Taken from the brand file, so the executable is named the same
#: thing the window is. A deployment that renames the product and
#: ships PartCreator.exe is confusing in a way nobody reports.
def _product_name() -> str:
    import sys as _sys
    _sys.path.insert(0, str(ROOT))
    from editor.brand import load
    return "".join(c for c in load().product if c.isalnum()) or "PartCreator"

NAME = _product_name()

#: Packages whose binaries and data PyInstaller cannot infer from imports.
#: Collected whole - code and data files both. ``lark`` is here because
#: ifcopenshell's file module builds a parser at import time from a grammar
#: that says ``%import common.WS``, and ``common.lark`` is a data file. Left
#: to a static scan the module is collected and the grammar it reads is not,
#: so the bundle imports, builds a box, passes a selftest, and then dies on
#: the first drawing anybody converts.
COLLECT_ALL = ["ifcopenshell", "pymupdf", "shapely", "lark"]

#: Imported late, by name, or only inside a function - so nothing in a static
#: analysis points at them.
HIDDEN = [
    "ifcopenshell.geom", "ifcopenshell.api", "ifcopenshell.util",
    "ifcopenshell.util.element", "ifcopenshell.util.placement",
    "editor.brand", "editor.faces", "editor.model_load", "editor.viewer",
    "src.cli", "src.pipeline", "src.eltel_sheet", "src.ifc_fmv_writer",
    "src.dstv_nc1", "src.outline_trace", "src.weld_symbols", "src.weld_rules",
    # Imported inside functions, so a static scan can miss them - and the
    # application reaches for both on the first drawing anybody opens.
    "src.read_drawing", "src.materials", "src.feature_evidence",
    "src.review_answers", "src.drawings",
    # The two readers the dispatch reaches for by name inside its own
    # functions: the single-part detail reader, and the one that reads the
    # cutting list a sheet prints about itself - which is the only thing
    # that reads four sheets in five of the Tekla corpus.
    "src.part_detail", "src.stated_list",
    # What the member path reads off the views once the cutting list has
    # named the part: the end bevels, the holes, and the face model the
    # holes are hung on. All three are imported inside functions.
    "src.member_bevels", "src.member_holes", "src.member_outline",
    "src.dstv_faces",
]

#: Shipped beside the executable: the learned rules cannot be regenerated from
#: code, and without them the reader cannot read a glyph or an issuer's words.
DATA = [("rules", "rules"), ("catalogues", "catalogues")]


def build(dist: Path, work: Path) -> Path:
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
           # No console: a terminal flashing up on double-click is exactly
           # what this exists to avoid. The selftest reports to a file and an
           # exit code instead, which a windowed build still returns.
           "--windowed", "--name", NAME,
           "--distpath", str(dist), "--workpath", str(work),
           "--specpath", str(work)]
    for pkg in COLLECT_ALL:
        cmd += ["--collect-all", pkg]
    for mod in HIDDEN:
        cmd += ["--hidden-import", mod]
    for src, dest in DATA:
        if (ROOT / src).is_dir():
            cmd += ["--add-data", f"{ROOT / src}{os.pathsep}{dest}"]
    cmd.append(str(ROOT / "app.py"))

    print("building (this takes a few minutes) ...")
    r = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True)
    if r.returncode != 0:
        print(r.stdout[-3000:])
        print(r.stderr[-3000:])
        raise SystemExit("PyInstaller failed")
    exe = dist / NAME / f"{NAME}.exe"
    if not exe.is_file():
        raise SystemExit(f"no executable at {exe}")
    return exe


def verify(exe: Path) -> None:
    """Make it do the work, with Python taken out of the environment.

    Starting is not enough. A bundle can start and then fail on the first
    real page, because the geometry kernel's native libraries did not travel
    or the rules directory is not where the frozen code looks for it - and
    that failure reaches a reviewer rather than this script. So the bundle is
    asked to read a drawing and load the kernel, and the build is refused if
    it cannot.

    Python is stripped from the environment first. A frozen application that
    only runs on the machine that froze it is the normal way this goes wrong,
    and it goes wrong silently: the developer's own Python quietly supplies
    whatever the bundle forgot.
    """
    env = {k: v for k, v in os.environ.items()
           if k.upper() not in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP")}
    env["PATH"] = os.pathsep.join(
        p for p in env.get("PATH", "").split(os.pathsep)
        if p and "python" not in p.lower())

    print("verifying: no Python in the environment, and made to do the work ...")
    report = exe.parent / "selftest.txt"
    report.unlink(missing_ok=True)
    r = subprocess.run([str(exe), "--selftest"], cwd=exe.parent, env=env,
                       text=True, capture_output=True, timeout=300)
    said = report.read_text(encoding="utf-8") if report.is_file() else ""
    for line in said.splitlines():
        print("   " + line)
    if r.returncode != 0 or not said:
        print((r.stderr or "")[-1500:])
        raise SystemExit("the built application cannot do the work")
    report.unlink(missing_ok=True)

    print("   and the window opens ...")
    for attempt in (1, 2):
        code, said = _window_stays_up(exe, env)
        if code is None:
            if attempt == 2:
                print("   (it took a second attempt - worth watching)")
            print("   it starts and stays up.")
            return
        print(f"   attempt {attempt}: exited with code {code}")
        print(said or "   it wrote nothing at all on its way out")
    raise SystemExit("it exits as soon as it is started")


def _window_stays_up(exe: Path, env) -> tuple[int | None, str]:
    """Start it as a window and watch. Returns None if it is still up.

    Its output goes to files rather than pipes. Piped into a parent that
    never reads them, a windowed build can fill the buffer and stop, which
    looks exactly like the hang it is - and when it does exit early, the
    pipes come back empty and the build script prints nothing, which is how
    this failed twice while saying nothing about why.
    """
    with tempfile.TemporaryDirectory() as folder:
        out_path = Path(folder) / "out.txt"
        err_path = Path(folder) / "err.txt"
        with out_path.open("wb") as out_f, err_path.open("wb") as err_f:
            proc = subprocess.Popen([str(exe)], cwd=exe.parent, env=env,
                                    stdout=out_f, stderr=err_f)
            waited = 0.0
            while waited < 12.0:
                if proc.poll() is not None:
                    break
                time.sleep(0.5)
                waited += 0.5
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
            return None, ""
        said = "".join(
            "   " + line
            for path in (out_path, err_path)
            for line in path.read_text(encoding="utf-8",
                                       errors="replace").splitlines(True))
        return proc.returncode, said[-1500:]


def _remove(path: Path, tries: int = 5) -> bool:
    """Try to delete a directory. Never raises; says whether it worked.

    OneDrive holds handles open on files while it syncs them, so a delete
    here fails for reasons that have nothing to do with the build. Raising
    on the last attempt meant the caller's fallback - write alongside under
    another name - could never run, which is the whole point of having one.
    """
    for _ in range(tries):
        shutil.rmtree(path, ignore_errors=True)
        if not path.exists():
            return True
        time.sleep(1.5)
    return not path.exists()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-verify", action="store_true")
    ap.add_argument("--out", type=Path, default=ROOT.parent / "installer")
    args = ap.parse_args(argv)

    # Built *and verified* outside the project folder, then placed. This tree
    # lives in OneDrive, which holds handles open on files while it syncs
    # them: PyInstaller's --clean then fails to remove its own directories,
    # which is what a PermissionError on localpycs or on a bundled
    # catalogues/glyphs actually is. Nothing to do with the build, and it
    # only appears on the second run, once there is something to clean.
    tmp = Path(tempfile.gettempdir()) / "fabrication_review_build"
    work, staged = tmp / "work", tmp / "dist"
    _remove(tmp)

    exe = build(staged, work)
    size = sum(f.stat().st_size for f in exe.parent.rglob("*") if f.is_file())
    print(f"built {exe}")
    print(f"   {size / 1048576:.0f} MB, "
          f"{sum(1 for _ in exe.parent.rglob('*') if _.is_file())} files")

    if not args.no_verify:
        verify(exe)

    dist = args.out
    print(f"placing it in {dist} ...")
    _remove(dist)
    if dist.exists():
        # Still held by the sync client. Better a second folder the user can
        # see than a half-deleted one they cannot run.
        dist = dist.with_name(dist.name + time.strftime("_%H%M"))
        print(f"   the old one is locked - writing to {dist.name} instead")
    dist.mkdir(parents=True, exist_ok=True)
    shutil.copytree(exe.parent, dist / exe.parent.name, dirs_exist_ok=True)
    _remove(tmp)
    print(f"\n{dist / exe.parent.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
