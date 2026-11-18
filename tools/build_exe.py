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

NAME = "FabricationReview"

#: Packages whose binaries and data PyInstaller cannot infer from imports.
COLLECT_ALL = ["ifcopenshell", "pymupdf", "shapely"]

#: Imported late, by name, or only inside a function - so nothing in a static
#: analysis points at them.
HIDDEN = [
    "ifcopenshell.geom", "ifcopenshell.api", "ifcopenshell.util",
    "ifcopenshell.util.element", "ifcopenshell.util.placement",
    "editor.brand", "editor.faces", "editor.model_load", "editor.viewer",
    "src.cli", "src.pipeline", "src.eltel_sheet", "src.ifc_fmv_writer",
    "src.dstv_nc1", "src.outline_trace", "src.weld_symbols", "src.weld_rules",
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
    proc = subprocess.Popen([str(exe)], cwd=exe.parent, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    time.sleep(10)
    if proc.poll() is not None:
        out, err = proc.communicate()
        print((out or b"").decode("utf-8", "replace")[-1500:])
        print((err or b"").decode("utf-8", "replace")[-1500:])
        raise SystemExit(f"it exited straight away (code {proc.returncode})")
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
    print("   it starts and stays up.")


def _remove(path: Path, tries: int = 5) -> None:
    """Delete a directory, allowing for a sync client still holding it."""
    for n in range(tries):
        shutil.rmtree(path, ignore_errors=(n < tries - 1))
        if not path.exists():
            return
        time.sleep(1.5)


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
