"""Steel Yield Quotes - a local app.

    python -m quoting.server [--home DIR] [--port 8780] [--no-browser]

Load drawings, NC1 or IFC files, get the price, approve it, send the quote.
Bound to 127.0.0.1, so files never leave this machine. Quotes are kept under
``--home`` (default ``~/Documents/Steel Yield Quotes``), one folder each, with
``rates.yaml`` beside them.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from quoting.register import QuoteError, Register, _disabled  # noqa: E402

STATIC = Path(__file__).resolve().parent / "static"
MAX_UPLOAD = 500 * 1024 * 1024
NUM = r"([A-Z]+\d+)"


def _clean(b: dict) -> dict:
    """Branding for the page: no file paths."""
    return {k: v for k, v in b.items() if k != "logo_path"}


def handler_for(reg: Register):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body: bytes, ctype="application/json", filename=None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if filename:
                self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code, obj):
            self._send(code, json.dumps(obj).encode())

        def _body(self) -> bytes:
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_UPLOAD:
                raise QuoteError("That file is larger than 500 MB.")
            return self.rfile.read(n) if n > 0 else b""

        def _form(self) -> dict:
            raw = self._body()
            return json.loads(raw) if raw else {}

        def _guard(self, fn):
            try:
                return fn()
            except QuoteError as e:
                return self._json(400, {"error": str(e)})
            except Exception as e:                          # noqa: BLE001
                return self._json(500, {"error": f"Something went wrong: {type(e).__name__}: {e}"})

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            path = urllib.parse.unquote(u.path)
            if path in ("/", "/index.html"):
                return self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
            if path == "/api/config":
                off = _disabled()
                return self._json(200, {"accept": [e for e in (".pdf", ".dxf", ".dwg", ".nc1",
                                                               ".ifc", ".zip") if e not in off],
                                        "disabled": off, "rates_file": str(reg.rates_path),
                                        "home": str(reg.home)})
            if path == "/api/quotes":
                return self._json(200, reg.list())
            if path == "/api/branding":
                return self._json(200, _clean(reg.branding()))
            if path == "/api/currencies":
                return self._json(200, reg.currencies())
            if path == "/branding/logo":
                b = reg.branding()
                if not b["logo_path"]:
                    return self._json(404, {"error": "no logo"})
                return self._send(200, Path(b["logo_path"]).read_bytes(),
                                  reg.LOGO_TYPES[Path(b["logo_path"]).suffix.lower()])
            m = re.fullmatch(rf"/api/quotes/{NUM}/features/(\d+)", path)
            if m:
                return self._guard(lambda: self._json(200, reg.features(m.group(1), int(m.group(2)))))
            m = re.fullmatch(rf"/quotes/{NUM}/features\.csv", path)
            if m:
                return self._guard(lambda: self._send(200, reg.features_csv(m.group(1)), "text/csv",
                                                      filename=f"{m.group(1)} features.csv"))
            m = re.fullmatch(rf"/api/quotes/{NUM}/details", path)
            if m:
                return self._guard(lambda: self._json(200, reg.details(m.group(1))))
            m = re.fullmatch(rf"/quotes/{NUM}/view/(\d+)/(sheet|overlay)\.png", path)
            if m:
                raw = (urllib.parse.parse_qs(u.query).get("dpi") or ["110"])[0]
                dpi = int(raw) if raw.isdigit() else 110
                return self._guard(lambda: self._send(
                    200, reg.view_png(m.group(1), int(m.group(2)), m.group(3), dpi), "image/png"))
            m = re.fullmatch(rf"/api/quotes/{NUM}/bom", path)
            if m:
                return self._guard(lambda: self._json(200, reg.bom(m.group(1))))
            m = re.fullmatch(rf"/api/quotes/{NUM}", path)
            if m:
                return self._guard(lambda: self._json(200, reg.get(m.group(1))))
            m = re.fullmatch(rf"/quotes/{NUM}/quote\.html", path)
            if m:
                return self._guard(lambda: self._send(
                    200, reg.document(m.group(1)).encode(), "text/html; charset=utf-8"))
            m = re.fullmatch(rf"/quotes/{NUM}/files/([A-Za-z_]+\.csv)", path)
            if m:
                def dl():
                    p = reg.output_file(m.group(1), m.group(2))
                    return self._send(200, p.read_bytes(), "text/csv; charset=utf-8",
                                      f"{m.group(1)} {p.name}")
                return self._guard(dl)
            return self._json(404, {"error": "not found"})

        def do_POST(self):
            u = urllib.parse.urlparse(self.path)
            path = urllib.parse.unquote(u.path)
            q = urllib.parse.parse_qs(u.query)
            if path == "/api/quotes":
                return self._guard(lambda: (lambda f: self._json(
                    200, reg.create(f.get("customer"), f.get("operator"))))(self._form()))
            if path == "/api/branding":
                return self._guard(lambda: self._json(200, _clean(reg.set_branding(self._form()))))
            if path == "/api/branding/logo":
                return self._guard(lambda: self._json(200, _clean(reg.set_logo(
                    (q.get("name") or [""])[0], self._body()))))
            if path == "/api/currencies":
                return self._guard(lambda: (lambda f: self._json(200, reg.set_currency(
                    f.get("code"), f.get("rate"), f.get("operator"))))(self._form()))
            if path == "/api/currencies/remove":
                return self._guard(lambda: self._json(200, reg.remove_currency(
                    self._form().get("code"))))
            if path == "/api/branding/logo/remove":
                return self._guard(lambda: self._json(200, _clean(reg.remove_logo())))
            m = re.fullmatch(rf"/api/quotes/{NUM}/(files|remove|price|approve|send|bom|terms|notes)", path)
            if not m:
                return self._json(404, {"error": "not found"})
            n, action = m.group(1), m.group(2)

            def act():
                if action == "files":
                    return self._json(200, reg.add_file(n, (q.get("name") or [""])[0], self._body()))
                f = self._form()
                if action == "remove":
                    return self._json(200, reg.remove_file(n, f.get("name", "")))
                if action == "price":
                    return self._json(200, reg.process(n))
                if action == "bom":
                    return self._json(200, reg.adjust_bom(n, f.pop("operator", ""), f))
                if action == "notes":
                    return self._json(200, reg.set_notes(n, f.get("operator", ""), f.get("notes") or {}))
                if action == "terms":
                    return self._json(200, reg.set_terms(n, f.get("operator", ""), f.get("terms") or {}))
                if action == "approve":
                    return self._json(200, reg.approve(n, f.get("operator"),
                                                       bool(f.get("accept_exclusions"))))
                return self._json(200, reg.send(n, f.get("operator"), f.get("email")))
            return self._guard(act)

    return Handler


def serve(home: Path, port: int):
    reg = Register(home)
    last = None
    for p in range(port, port + 20):
        try:
            return ThreadingHTTPServer(("127.0.0.1", p), handler_for(reg)), p, reg
        except OSError as e:
            last = e
    raise OSError(f"no free port from {port}: {last}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Steel Yield Quotes, a local app")
    ap.add_argument("--home", type=Path, default=Path.home() / "Documents" / "Steel Yield Quotes")
    ap.add_argument("--port", type=int, default=8780)
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args(argv)
    srv, port, reg = serve(a.home, a.port)
    url = f"http://127.0.0.1:{port}/"
    print(f"Steel Yield Quotes running at {url}")
    print(f"Quotes are kept in {reg.home}; rates in {reg.rates_path}")
    print("Close this window, or press Ctrl+C, to stop it.", flush=True)
    if not a.no_browser:
        import webbrowser
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
