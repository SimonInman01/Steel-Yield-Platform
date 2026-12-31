"""Pack the US sheet converter into one .py file that runs anywhere Python does.

    py tools/make_single_file.py [dist/acy9_converter.py]

The file carries, compressed inside itself, every module the converter loads,
the AISC catalogue and the page with three.js. Nothing is unpacked to disk: the
modules are imported straight from memory. What it cannot carry is the compiled
libraries (PyMuPDF, ifcopenshell, pydantic, numpy); on start it checks for them
and offers to install them with pip.
"""
from __future__ import annotations

import base64
import json
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

MODULES = {
    # name: (path, is_package)
    "src": ("src/__init__.py", True),
    "src.authority_sources": ("src/authority_sources.py", False),
    "src.fabrication_schema": ("src/fabrication_schema.py", False),
    "src.feature_evidence": ("src/feature_evidence.py", False),
    "src.ifc_fmv_writer": ("src/ifc_fmv_writer.py", False),
    "src.imperial": ("src/imperial.py", False),
    "src.nc1_writer": ("src/nc1_writer.py", False),
    "src.nc_release": ("src/nc_release.py", False),
    "src.us_beam_sheet": ("src/us_beam_sheet.py", False),
    "src.au_beam_sheet": ("src/au_beam_sheet.py", False),
    "src.voortman_sheet": ("src/voortman_sheet.py", False),
    "src.voortman_plates": ("src/voortman_plates.py", False),
    "src.voortman_views": ("src/voortman_views.py", False),
    "src.voortman_frames": ("src/voortman_frames.py", False),
    "src.voortman_box": ("src/voortman_box.py", False),
    "src.us_column_sheet": ("src/us_column_sheet.py", False),
    "src.drawing_types": ("src/drawing_types.py", False),
    "src.us_welds": ("src/us_welds.py", False),
    "src.weld_geometry": ("src/weld_geometry.py", False),
    "src.weld_rules": ("src/weld_rules.py", False),
    "converter": ("converter/__init__.py", True),
    "converter.server": ("converter/server.py", False),
    "build_us_beams": ("tools/build_us_beams.py", False),
    "export_viewer": ("tools/export_viewer.py", False),
    "ifc_mesh": ("tools/ifc_mesh.py", False),
    "unified_json": ("tools/unified_json.py", False),
}
DATA = {
    "aisc_profiles.json": "catalogues/profiles/aisc_profiles.json",
    "au_beam_sections.json": "catalogues/au_beam_sections.json",
    "en_profiles.json": "catalogues/profiles/en_profiles.json",
    "index.html": "converter/static/index.html",
    "three.min.js": "converter/static/three.min.js",
    "OrbitControls.js": "converter/static/OrbitControls.js",
    "three.LICENSE": "converter/static/three.LICENSE",
}
# Every drawing-type profile, so the one file recognises the same sources.
DATA.update({f"drawing_types/{f.name}": f"rules/drawing_types/{f.name}"
             for f in sorted((ROOT / "rules" / "drawing_types").glob("*.yaml"))})

STUB = r'''#!/usr/bin/env python3
"""ACY9 sheet converter - one file.

Reads US Tekla shop drawings (KERR2 / ACY9 template: single beams and column
assemblies) and writes IFC and DSTV NC1, with a viewer in your browser.

  App (opens your browser):     py acy9_converter.py
  Command line, no browser:     py acy9_converter.py convert <folder of PDFs> --out <folder>
  Options for the app:          --workspace DIR   --port 8765   --no-browser

Runs on this machine only. Needs Python 3.11+ and four libraries (PyMuPDF,
ifcopenshell, pydantic, numpy); it offers to install any that are missing.

Built %(built)s from pdf_fabrication_interpreter. The code inside is the same
code the repository runs, packed here so a single file can be passed around.
"""
import base64, importlib.abc, importlib.util, json, subprocess, sys, zlib

_BLOB = (
%(blob)s
)
_PACK = json.loads(zlib.decompress(base64.b64decode("".join(_BLOB))))
_SRC, _DATA = _PACK["modules"], _PACK["data"]
REQUIRES = {"pymupdf": "pymupdf", "ifcopenshell": "ifcopenshell",
            "pydantic": "pydantic", "numpy": "numpy", "yaml": "pyyaml",
            "shapely": "shapely"}


def _missing():
    out = []
    for mod, pkg in REQUIRES.items():
        if importlib.util.find_spec(mod) is None:
            out.append(pkg)
    return out


def _ensure_libraries():
    miss = _missing()
    if not miss:
        return True
    cmd = [sys.executable, "-m", "pip", "install", *miss]
    print("This converter needs: " + ", ".join(miss))
    print("They can be installed with:\n  " + " ".join(cmd))
    try:
        ans = input("Install them now? [y/N] ").strip().lower()
    except EOFError:
        ans = ""
    if ans not in ("y", "yes"):
        return False
    if subprocess.call(cmd) != 0:
        print("pip did not finish; install them by hand with the command above.")
        return False
    importlib.invalidate_caches()
    return not _missing()


class _Packed(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Import the converter's own modules from inside this file."""

    def find_spec(self, name, path=None, target=None):
        if name not in _SRC:
            return None
        is_pkg = _SRC[name][0]
        spec = importlib.util.spec_from_loader(name, self, is_package=is_pkg)
        spec.origin = f"<acy9_converter>/{name}"
        return spec

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        is_pkg, code = _SRC[module.__name__]
        module.__file__ = f"<acy9_converter>/{module.__name__.replace('.', '/')}.py"
        if is_pkg:
            module.__path__ = []
        exec(compile(code, module.__file__, "exec"), module.__dict__)


def _install():
    sys.meta_path.insert(0, _Packed())
    import src.us_beam_sheet as beam
    beam.catalogue_text = lambda: _DATA["aisc_profiles.json"]
    import src.au_beam_sheet as au
    au.catalogue_text = lambda: _DATA["au_beam_sections.json"]
    import src.voortman_sheet as vt
    vt.en_catalogue_text = lambda: _DATA["en_profiles.json"]
    import src.drawing_types as dtypes
    dtypes.PACKED = {k.split("/", 1)[1]: v for k, v in _DATA.items() if k.startswith("drawing_types/")}
    import converter.server as server

    def static_bytes(name):
        v = _DATA.get(name)
        return None if v is None else v.encode("utf-8")
    server.static_bytes = static_bytes
    import hashlib
    server.BUILD = hashlib.sha256("".join(_BLOB).encode()).hexdigest()[:12]
    return server


def _hold(code):
    """Started by a double-click, a console closes the moment the program ends,
    taking any message with it. Keep it open until the message has been read."""
    if code and sys.stdin is not None and sys.stdin.isatty():
        try:
            input("\nPress Enter to close this window.")
        except (EOFError, KeyboardInterrupt):
            pass
    return code


def _run(argv):
    if sys.version_info < (3, 11):
        print("Python 3.11 or newer is needed; this is " + sys.version.split()[0])
        return 2
    if not _ensure_libraries():
        return 1
    server = _install()
    if argv[:1] == ["convert"]:
        import build_us_beams
        return build_us_beams.main(argv[1:])
    return server.main(argv)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        code = _run(argv)
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    except Exception:
        import traceback
        print("\nThe converter stopped with an error:\n")
        traceback.print_exc()
        code = 1
    return _hold(code)


if __name__ == "__main__":
    raise SystemExit(main())
'''


def build(target: Path) -> Path:
    from datetime import date
    pack = {"modules": {}, "data": {}}
    for name, (rel, is_pkg) in MODULES.items():
        pack["modules"][name] = [is_pkg, (ROOT / rel).read_text(encoding="utf-8")]
    for name, rel in DATA.items():
        pack["data"][name] = (ROOT / rel).read_text(encoding="utf-8")
    raw = json.dumps(pack, separators=(",", ":")).encode("utf-8")
    b64 = base64.b64encode(zlib.compress(raw, 9)).decode("ascii")
    lines = ",\n".join(f'    "{b64[i:i + 100]}"' for i in range(0, len(b64), 100))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(STUB % {"blob": lines, "built": date.today().isoformat()},
                      encoding="utf-8", newline="\n")
    return target


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist" / "acy9_converter.py"
    p = build(out)
    print(f"{p} ({p.stat().st_size // 1024} KB)")
