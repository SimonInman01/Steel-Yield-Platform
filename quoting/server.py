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

from quoting.catalogue import CatalogueError  # noqa: E402
from quoting.master import MasterError  # noqa: E402
from quoting.stock import StockError  # noqa: E402
from quoting.register import QuoteError, Register, _disabled  # noqa: E402
from quoting.sales import SalesError  # noqa: E402

FIXED_SALES = ["Open", "Awaiting approval", "Won", "Closed"]
DENOMINATORS = (2, 4, 8, 16, 32, 64)


def check_setting(reg: Register, key: str, value):
    """A setting as the page sends it, checked before it is kept."""
    if key == "units":
        if value.get("system") not in ("ISO", "imperial"):
            raise QuoteError("Units are ISO (metric) or imperial.")
        if int(value.get("denominator") or 16) not in DENOMINATORS:
            raise QuoteError("Round inches to 1/2, 1/4, 1/8, 1/16, 1/32 or 1/64.")
        return {"system": value["system"], "denominator": int(value.get("denominator") or 16)}
    if key in ("sales_statuses", "order_statuses", "live_order_statuses"):
        vals = [str(v).strip() for v in value if str(v).strip()]
        if len(set(v.lower() for v in vals)) != len(vals):
            raise QuoteError("Each status once only.")
        if key == "sales_statuses" and not all(f in vals for f in FIXED_SALES):
            raise QuoteError("Open, Awaiting approval, Won and Closed always stay; add your own beside them.")
        if key == "live_order_statuses":
            known = reg.db.settings()["order_statuses"]
            if not vals or any(v not in known for v in vals):
                raise QuoteError("Live statuses must be order statuses.")
        return vals
    if key == "nesting":
        out = {}
        for k in ("kerf_mm", "trim_mm", "min_offcut_mm"):
            v = float(value.get(k))
            if v < 0:
                raise QuoteError("Nesting settings cannot be negative.")
            out[k] = v
        return out
    if key == "nest_engine":
        if not isinstance(value, dict):
            raise QuoteError("Nesting settings are not understood.")
        return value
    if key == "material_pricing":
        mode = value.get("mode")
        if mode not in ("flat", "nested"):
            raise QuoteError("Material is priced at a flat rate or from the nest.")
        try:
            pct = float(value.get("remnant_charge_percent"))
        except (TypeError, ValueError):
            raise QuoteError("Enter the share of remnant value to charge, 0 to 100.") from None
        if not 0 <= pct <= 100:
            raise QuoteError("Enter the share of remnant value to charge, 0 to 100.")
        return {"mode": mode, "remnant_charge_percent": pct}
    if key in ("bill_columns", "material_items"):
        return [str(v) for v in value]
    if key == "region":
        from .master import REGIONS
        if value not in REGIONS:
            raise QuoteError("Choose a region from the list.")
        return value
    raise QuoteError(f"Unknown setting {key}.")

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
            except (QuoteError, CatalogueError, SalesError, MasterError, StockError) as e:
                return self._json(400, {"error": str(e)})
            except (ValueError, KeyError, TypeError) as e:
                return self._json(400, {"error": f"Not understood: {e}"})
            except Exception as e:                          # noqa: BLE001
                return self._json(500, {"error": f"Something went wrong: {type(e).__name__}: {e}"})

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            path = urllib.parse.unquote(u.path)
            if path in ("/", "/index.html"):
                return self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
            if path in ("/static/app2.js", "/static/nest_engine.js", "/static/nc_viewer.js"):
                return self._send(200, (STATIC / path.rsplit("/", 1)[1]).read_bytes(), "text/javascript; charset=utf-8")
            qs = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
            if path == "/api/settings":
                return self._json(200, reg.db.settings())
            if path == "/api/customers":
                return self._guard(lambda: self._json(200, reg.sales.customers(qs.get("q", ""), qs.get("status", ""))))
            m = re.fullmatch(r"/api/customers/(\d+)", path)
            if m:
                return self._guard(lambda: self._json(200, reg.sales.customer(int(m.group(1)))))
            if path == "/api/search/quotes":
                return self._guard(lambda: self._json(200, reg.sales.quotes(
                    qs.get("customer", ""), qs.get("month", ""), qs.get("status", ""), qs.get("q", ""))))
            if path == "/api/orders":
                return self._guard(lambda: self._json(200, reg.sales.orders(
                    qs.get("customer", ""), qs.get("month", ""), qs.get("son", ""), qs.get("status", ""),
                    qs.get("batch", ""))))
            if path == "/api/batches":
                return self._guard(lambda: self._json(200, reg.sales.batches()))
            if path == "/api/stock":
                return self._guard(lambda: self._json(200, reg.stock.items(
                    qs.get("q", ""), qs.get("kind", ""), qs.get("status", ""), qs.get("son", ""))))
            if path == "/api/stock/buy":
                return self._guard(lambda: self._json(200, reg.stock.buy(qs.get("status", ""))))
            if path == "/api/stock/summary":
                return self._guard(lambda: self._json(200, reg.stock.summary()))
            m = re.fullmatch(r"/api/orders/(SO\d+)/material", path)
            if m:
                return self._guard(lambda: self._json(200, {**reg.order_parts([m.group(1)]),
                                                            "material": reg.stock.material(m.group(1))}))
            m = re.fullmatch(r"/api/batches/(\d+)/material", path)
            if m:
                def bmat(bid=int(m.group(1))):
                    mat = reg.stock.batch_material(bid)
                    return self._json(200, {**reg.order_parts(None, bid, bool(mat["cut_at"])), "material": mat})
                return self._guard(bmat)
            if path == "/api/catalogue":
                return self._guard(lambda: self._json(200, reg.catalogue.items(qs.get("q", ""))))
            if path == "/api/master":
                return self._guard(lambda: self._json(200, reg.master.status()))
            if path == "/api/master/sections":
                return self._guard(lambda: self._json(200, reg.master.search(qs.get("q", ""), qs.get("type", ""))))
            if path == "/api/master/grades":
                return self._guard(lambda: self._json(200, reg.master.grades()))
            if path == "/catalogue.csv":
                return self._guard(lambda: self._send(200, reg.catalogue.export_csv(), "text/csv",
                                                      filename="Steel Yield catalogue.csv"))
            if path == "/api/rates":
                return self._guard(lambda: self._json(200, reg.rates()))
            if path == "/api/rates/items":
                return self._guard(lambda: self._json(200, list(__import__("src.pricing", fromlist=["load"])
                                                               .load(reg.rates_path)["items"])))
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
            m = re.fullmatch(rf"/api/quotes/{NUM}/nest", path)
            if m:
                return self._guard(lambda: self._json(200, reg.nest_parts(m.group(1))))
            m = re.fullmatch(rf"/api/quotes/{NUM}/nc/(\d+)", path)
            if m:
                mark = qs.get("mark", "")
                return self._guard(lambda: self._json(200, reg.nc_part(m.group(1), int(m.group(2)), mark)))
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
            extra = self._extra_post(path, q)
            if extra is not None:
                return extra
            m = re.fullmatch(rf"/api/quotes/{NUM}/(files|remove|price|approve|send|bom|terms|notes|material)", path)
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
                if action == "material":
                    return self._json(200, reg.set_material(n, f.get("operator", ""), f.get("mode"),
                                                            f.get("nest")))
                if action == "terms":
                    return self._json(200, reg.set_terms(n, f.get("operator", ""), f.get("terms") or {}))
                if action == "approve":
                    return self._json(200, reg.approve(n, f.get("operator"),
                                                       bool(f.get("accept_exclusions"))))
                return self._json(200, reg.send(n, f.get("operator"), f.get("email")))
            return self._guard(act)

        def _extra_post(self, path, q):
            def run(fn):
                return self._guard(lambda: self._json(200, fn(self._form())))
            if path == "/api/settings":
                def setting(f):
                    key = f.get("key")
                    reg.db.set_setting(key, check_setting(reg, key, f.get("value")))
                    return reg.db.settings()
                return run(setting)
            if path == "/api/rates":
                return run(lambda f: reg.set_rates(f.get("data"), f.get("operator")))
            if path == "/api/customers":
                return run(lambda f: reg.sales.save_customer(f))
            if path == "/api/catalogue":
                return run(lambda f: reg.catalogue.save(f))
            if path == "/api/catalogue/remove":
                return run(lambda f: {"removed": reg.catalogue.remove(f.get("ids") or [])})
            if path == "/api/catalogue/bulk":
                return run(lambda f: {"changed": reg.catalogue.bulk(
                    f.get("ids") or [], f.get("action"), f.get("value"), f.get("premium"))})
            if path == "/api/catalogue/seed":
                return run(lambda f: {"added": reg.catalogue.seed_from_quotes()})
            if path == "/api/catalogue/import/preview":
                return run(lambda f: reg.catalogue.import_preview(f.get("csv") or ""))
            if path == "/api/catalogue/import/apply":
                return run(lambda f: reg.catalogue.import_apply(f.get("csv") or "", f.get("accept") or [],
                                                               f.get("remove") or []))
            if path in ("/api/master/sections", "/api/master/grades"):
                def load():
                    body = self._body()
                    st = (reg.master.load_sections if path.endswith("sections") else reg.master.load_grades)(body)
                    return self._json(200, {**reg.master.status(), "relinked": reg.catalogue.relink(), "loaded_now": st})
                return self._guard(load)
            if path == "/api/catalogue/import":
                return self._guard(lambda: self._json(200, reg.catalogue.import_csv(self._body())))
            m = re.fullmatch(rf"/api/quotes/{NUM}/status", path)
            if m:
                return run(lambda f: reg.set_sales_status(m.group(1), f.get("status"), f.get("operator")))
            m = re.fullmatch(r"/api/orders/(SO\d+)", path)
            if m:
                def setord(f):
                    o = reg.sales.set_order(m.group(1), f.get("status"), f.get("notes"))
                    if o["status"] not in reg.db.settings()["live_order_statuses"]:
                        reg.stock.release(o["son"])          # a closed order holds no material
                    return o
                return run(setord)
            m = re.fullmatch(r"/api/orders/(SO\d+)/(reserve|release)", path)
            if m:
                son = m.group(1)
                if m.group(2) == "release":
                    return run(lambda f: reg.stock.release(son))
                return run(lambda f: reg.stock.reserve(son, f.get("nest") or {},
                                                       reg.order_parts([son])["parts"]))
            m = re.fullmatch(r"/api/batches/(\d+)/(nest|cut)", path)
            if m:
                bid = int(m.group(1))

                def bnest(f):
                    got = reg.order_parts(None, bid)
                    if m.group(2) == "nest":
                        return reg.stock.save_batch_nest(bid, f.get("nest") or {}, got["parts"], got["orders"])
                    return reg.stock.cut(bid, got["orders"])
                return run(bnest)
            if path == "/api/stock":
                return run(lambda f: reg.stock.book_in(f))
            m = re.fullmatch(r"/api/stock/(\d+)(/remove)?", path)
            if m:
                sid = int(m.group(1))
                if m.group(2):
                    return run(lambda f: reg.stock.remove(sid) or {"ok": True})
                return run(lambda f: reg.stock.update(sid, f))
            m = re.fullmatch(r"/api/stock/buy/(\d+)", path)
            if m:
                return run(lambda f: reg.stock.set_buy(int(m.group(1)), f.get("status"), f.get("ref", ""),
                                                       f.get("location", "")))
            if path == "/api/batches":
                return run(lambda f: reg.sales.make_batch(f.get("name"), f.get("orders") or []))
            if path == "/api/batches/release":
                return run(lambda f: reg.sales.release_from_batch(f.get("son")) or {"ok": True})
            if path == "/api/nest/parts":
                def go(f):
                    from quoting.nesting import nc_parts, stock_for
                    lines, sons = reg.sales.live_lines(f.get("orders") or None,
                                                       f.get("batch") if f.get("batch") not in ("", None) else None)
                    parts, skipped = nc_parts(lines)
                    return {"orders": sons, "parts": parts, "skipped": skipped,
                            "stock": stock_for(parts, reg.catalogue)}
                return run(go)
            return None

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
