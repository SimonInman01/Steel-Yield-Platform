# PyInstaller spec for the Windows build of Steel Yield (one folder, console window).
# Built by .github/workflows/windows-build.yml:  pyinstaller tools/windows/steel_yield.spec
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH).resolve().parents[1]

datas = [(str(ROOT / d), d) for d in ("rates", "rules", "catalogues")]
datas.append((str(ROOT / "quoting" / "static"), "quoting/static"))
datas.append((str(ROOT / "tools" / "windows" / "README-Windows.txt"), "."))
binaries = []
hidden = collect_submodules("src") + collect_submodules("quoting")
for pkg in ("ifcopenshell", "pymupdf", "fitz", "ezdxf", "shapely", "pydantic", "cryptography"):
    try:
        d, b, h = collect_all(pkg)
    except Exception:          # a package this build does not have
        continue
    datas += d
    binaries += b
    hidden += h

a = Analysis([str(ROOT / "tools" / "windows" / "steel_yield_app.py")], pathex=[str(ROOT)],
             binaries=binaries, datas=datas, hiddenimports=hidden,
             excludes=["tkinter", "pytest", "cv2", "matplotlib", "IPython"], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Steel Yield", console=True,
          upx=False, disable_windowed_traceback=False)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="Steel Yield")
