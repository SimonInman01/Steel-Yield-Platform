"""ACY9 sheet converter: a local app. Drop shop drawings in, get IFC, NC and a viewer.

    py -m converter.server [--workspace DIR] [--port 8765] [--no-browser]

Runs on this machine only: bound to 127.0.0.1, so the drawings never leave it.
Everything it writes goes under one workspace folder:

    <workspace>/in/     the PDFs you have added
    <workspace>/out/    the conversion: per sheet IFC, evidence, register; nc1/
    <workspace>/view/   the data the page shows

Every PDF in the workspace is converted together on each run, because revisions
and part marks are only checked across the whole set - a revision is only
"superseded" next to the sheet that supersedes it. That takes a few seconds for
a dozen sheets.

It will not write outside the workspace, accepts only PDFs (checked by their
first bytes, not just the name), and runs nothing the page asks it to run
beyond the converter itself.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import shutil
import sys
import threading
import time
import urllib.parse
import webbrowser
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

STATIC = Path(__file__).resolve().parent / "static"
MAX_UPLOAD = 100 * 1024 * 1024
SAFE_NAME = re.compile(r"[^A-Za-z0-9 ._()\-]+")
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".json": "application/json", ".ifc": "application/x-step", ".zip": "application/zip",
         ".csv": "text/csv; charset=utf-8", ".nc1": "text/plain; charset=utf-8",
         ".txt": "text/plain; charset=utf-8", ".LICENSE": "text/plain; charset=utf-8"}


def static_bytes(name: str) -> bytes | None:
    """A file the page needs: the page itself, three.js. One function, so a
    packaged build can serve its embedded copies instead of files."""
    f = STATIC / Path(name).name
    return f.read_bytes() if f.is_file() else None


class Workspace:
    def __init__(self, root: Path, schema: str = "IFC2X3"):
        self.schema = schema
        self.root = root.expanduser().resolve()
        self.inbox = self.root / "in"
        self.out = self.root / "out"
        self.view = self.root / "view"
        for d in (self.inbox, self.out, self.view):
            d.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()

    def inside(self, p: Path) -> bool:
        try:
            p.resolve().relative_to(self.root)
            return True
        except ValueError:
            return False

    def add(self, name: str, data: bytes) -> str:
        name = SAFE_NAME.sub("_", Path(name).name).strip() or "drawing.pdf"
        if not name.lower().endswith(".pdf"):
            raise ValueError("only PDF drawings can be added")
        if not data.startswith(b"%PDF"):
            raise ValueError(f"{name} is not a PDF")
        target = self.inbox / name
        if not self.inside(target):
            raise ValueError("bad file name")
        # The same drawing added twice under another name would stand beside
        # itself as two sheets of one revision. Byte-identical is the same file.
        digest = hashlib.sha256(data).hexdigest()
        for f in self.inbox.glob("*.pdf"):
            if f.name != name and hashlib.sha256(f.read_bytes()).hexdigest() == digest:
                return f.name
        target.write_bytes(data)
        return name

    def add_drawings(self, name: str, data: bytes) -> list[str]:
        """Add a file; a multi-page PDF becomes one drawing per page, each
        listed - and removable - on its own."""
        import build_us_beams
        first = self.add(name, data)
        path = self.inbox / first
        pages = build_us_beams.split_pages(path, self.inbox)
        if pages == [path]:
            return [first]
        path.unlink()
        return [p.name for p in pages]

    def remove(self, name: str) -> None:
        target = self.inbox / Path(name).name
        if self.inside(target) and target.is_file():
            target.unlink()

    def clear(self) -> None:
        for d in (self.inbox, self.out, self.view):
            shutil.rmtree(d, ignore_errors=True)
            d.mkdir(parents=True, exist_ok=True)

    def convert(self) -> dict:
        import build_us_beams
        import export_viewer
        with self.lock:
            t = time.perf_counter()
            shutil.rmtree(self.out, ignore_errors=True)
            self.out.mkdir(parents=True)
            pdfs = sorted(self.inbox.glob("*.pdf"))
            if pdfs:
                # what each sheet shows about its kind is recorded into this
                # workspace's own copy of the drawing-type profiles
                build_us_beams.convert(pdfs, self.out, schema=self.schema, learn=self.root / "drawing_types")
            export_viewer.export(self.out, self.view)
            return {"sheets": len(pdfs), "seconds": round(time.perf_counter() - t, 2)}

    def data(self) -> bytes:
        p = self.view / "data.json"
        if p.exists():
            return p.read_bytes()
        return json.dumps({"sheets": [], "revisions": {"drawings": {},
                           "mark_clashes_between_current_drawings": []}, "failed": []}).encode()

    def zip_of(self, folder: Path) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for f in sorted(folder.rglob("*")):
                if f.is_file():
                    z.write(f, f.relative_to(folder))
        return buf.getvalue()


def handler_for(ws: Workspace):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):                      # quiet console
            pass

        def _send(self, code: int, body: bytes, ctype: str = "application/json",
                  filename: str | None = None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            if filename:
                self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, obj):
            self._send(code, json.dumps(obj).encode())

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            path = urllib.parse.unquote(u.path)
            if path in ("/", "/index.html"):
                return self._send(200, sys.modules[__name__].static_bytes("index.html"), TYPES[".html"])
            if path.startswith("/static/"):
                name = Path(path).name
                body = sys.modules[__name__].static_bytes(name)
                if body is not None:
                    return self._send(200, body, TYPES.get(Path(name).suffix, "application/octet-stream"))
                return self._json(404, {"error": "not found"})
            if path == "/data.json":
                return self._send(200, ws.data())
            if path == "/sources":
                # The drawing sources this build recognises, from the stored
                # drawing types, so the page never names a fixed list.
                from src import drawing_types
                return self._json(200, {"sources": [
                    {"name": t.name, "title": t.title, "reader": t.reader}
                    for t in drawing_types.load()]})
            if path == "/version":
                return self._json(200, {"build": sys.modules[__name__].BUILD or _build()})
            if path == "/download/all.zip":
                return self._send(200, ws.zip_of(ws.out), TYPES[".zip"], "ACY9_IFC_and_NC1.zip")
            m = re.fullmatch(r"/download/nc1/([^/]+)\.zip", path)
            if m:
                folder = ws.out / "nc1" / m.group(1)
                if ws.inside(folder) and folder.is_dir():
                    return self._send(200, ws.zip_of(folder), TYPES[".zip"], f"{m.group(1)}_NC1.zip")
                return self._json(404, {"error": "no NC files for that drawing"})
            m = re.fullmatch(r"/download/(ifc|evidence|register)/([^/]+)", path)
            if m:
                folder = ws.out / m.group(2)
                pat = {"ifc": "*.ifc", "evidence": "*_Evidence_and_Validation.json",
                       "register": "*_NC_Release_Register.csv"}[m.group(1)]
                hit = next(folder.glob(pat), None) if ws.inside(folder) and folder.is_dir() else None
                if hit:
                    return self._send(200, hit.read_bytes(), TYPES.get(hit.suffix, "application/octet-stream"), hit.name)
                return self._json(404, {"error": "not found"})
            return self._json(404, {"error": "not found"})

        def do_POST(self):
            u = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(u.query)
            try:
                if u.path == "/upload":
                    n = int(self.headers.get("Content-Length") or 0)
                    if n <= 0 or n > MAX_UPLOAD:
                        return self._json(413, {"error": "file empty or too large"})
                    names = ws.add_drawings((q.get("name") or ["drawing.pdf"])[0], self.rfile.read(n))
                    return self._json(200, {"added": names[0], "drawings": names})
                if u.path == "/convert":
                    return self._json(200, ws.convert())
                if u.path == "/remove":
                    # several at once: one re-read for the lot
                    for nm in q.get("name") or []:
                        ws.remove(nm)
                    return self._json(200, ws.convert())
                if u.path == "/clear":
                    ws.clear()
                    return self._json(200, ws.convert())
                if u.path == "/quit":
                    # A newer copy has been started and is taking over.
                    self._json(200, {"stopping": True})
                    threading.Thread(target=self.server.shutdown, daemon=True).start()
                    return None
            except ValueError as e:
                return self._json(400, {"error": str(e)})
            except Exception as e:                       # noqa: BLE001
                return self._json(500, {"error": f"{type(e).__name__}: {e}"})
            return self._json(404, {"error": "not found"})

    return Handler


def _open_browser(url: str) -> None:
    """Open the page the way the desktop would. Python's webbrowser module can
    fail quietly on Windows, so ask Windows itself first."""
    try:
        if sys.platform == "win32":
            import os
            os.startfile(url)                          # noqa: S606 - our own URL
            return
    except OSError:
        pass
    try:
        webbrowser.open(url)
    except Exception:                                  # noqa: BLE001
        pass


def _build() -> str:
    """Which copy of the converter this is. A packaged build sets its own."""
    import hashlib
    h = hashlib.sha256(Path(__file__).read_bytes())
    for name in ("index.html",):
        h.update(static_bytes(name) or b"")
    return h.hexdigest()[:12]


BUILD: str | None = None


def _already_running(port: int) -> bool:
    """Is this converter already answering on that port? Then use it."""
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/data.json", timeout=1.5) as r:
            return "sheets" in json.loads(r.read() or b"{}")
    except Exception:                                  # noqa: BLE001
        return False


def _running_build(port: int) -> str | None:
    """The build of the copy answering on that port; None for one too old to say."""
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/version", timeout=1.5) as r:
            return json.loads(r.read() or b"{}").get("build")
    except Exception:                                  # noqa: BLE001
        return None


def _replace_running(port: int) -> bool:
    """Ask an older copy to stop, and wait for its port to come free."""
    import time
    import urllib.request
    try:
        urllib.request.urlopen(urllib.request.Request(
            f"http://127.0.0.1:{port}/quit", data=b"", method="POST"), timeout=1.5).read()
    except Exception:                                  # noqa: BLE001
        pass
    for _ in range(30):
        if not _already_running(port):
            return True
        time.sleep(0.1)
    return False


def _bind(handler, port: int, tries: int = 20):
    """The first free port from ``port`` up. Something else on 8765 is no
    reason not to start."""
    last = None
    for p in range(port, port + tries):
        try:
            return ThreadingHTTPServer(("127.0.0.1", p), handler), p
        except OSError as e:
            last = e
    raise OSError(f"no free port between {port} and {port + tries - 1}: {last}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="ACY9 sheet converter, a local app")
    ap.add_argument("--workspace", type=Path, default=Path.home() / "ACY9_converter")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--schema", choices=("IFC2X3", "IFC4"), default="IFC2X3",
                    help="IFC schema written (default IFC2X3; IFC4 as the zonal-interpreter spec asks)")
    a = ap.parse_args(argv)
    mine = BUILD or _build()
    if _already_running(a.port):
        url = f"http://127.0.0.1:{a.port}/"
        if _running_build(a.port) == mine:
            print(f"The converter is already running at {url} - opening it.", flush=True)
            if not a.no_browser:
                _open_browser(url)
            return 0
        # An older copy: opening it would show the old reader, so this one
        # takes its place.
        print("An older copy of the converter is running - replacing it.", flush=True)
        if not _replace_running(a.port):
            print("It did not stop by itself. Close the other converter window, "
                  "then start this one again.", flush=True)
            return 1
        print("The older copy has stopped.", flush=True)
    ws = Workspace(a.workspace, a.schema)
    if not (ws.view / "data.json").exists():
        ws.convert()
    srv, port = _bind(handler_for(ws), a.port)
    url = f"http://127.0.0.1:{port}/"
    print(f"ACY9 converter running at {url}")
    if port != a.port:
        print(f"(port {a.port} was in use by something else, so it is on {port})")
    print(f"workspace: {ws.root}")
    print("If no browser window opens, copy the address above into one.")
    print("Close this window, or press Ctrl+C, to stop it.", flush=True)
    if not a.no_browser:
        threading.Timer(0.6, lambda: _open_browser(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
