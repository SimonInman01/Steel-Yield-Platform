"""The quote register: numbered jobs, their files, their price and their state.

Every quote lives in its own folder under the quotes home:

    <home>/Q00042 - Customer Name/
        quote.json     number, customer, operator, dates, state, totals
        in/            the files loaded (drawings, NC1, IFC; zips unpacked)
        out/           per file: IFC, NC1, bill of work; then the job's
                       bill_of_work.csv, job_Priced.csv, job_Price_Summary.csv
    <home>/rates.yaml  the rates every quote is priced with

Numbers are sequential and never reused: the next one is one past the
highest ever issued, whether or not that quote still exists.

A quote moves DRAFT -> PROCESSING -> READY -> APPROVED -> SENT (or FAILED,
which can be run again). Once approved its files and price are fixed: what
was approved is what is sent.
"""

from __future__ import annotations

import contextlib
import csv
import io
import json
import re
import shutil
import threading
import traceback
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_RATES = ROOT / "rates" / "example_rates.yaml"
ACCEPT = {".pdf", ".nc1", ".nc", ".ifc", ".dxf", ".dwg", ".zip"}
#: Formats shown but switched off, and why. DWG needs the ODA converter,
#: which needs a licence; until there is one a DWG is refused, not guessed at.
def _disabled() -> dict[str, str]:
    """Formats shown but switched off, and why: DWG until dwg2dxf is installed."""
    from src.dxf_reader import DWG_HELP, dwg2dxf_path
    return {} if dwg2dxf_path() else {".dwg": DWG_HELP}
SAFE = re.compile(r"[^A-Za-z0-9 ._()&\-]+")
MAX_FILES = 5000
STATES = ("DRAFT", "PROCESSING", "READY", "FAILED", "APPROVED", "SENT")


def now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class QuoteError(ValueError):
    """Something the operator asked for that cannot be done, in words they can act on."""


class Register:
    def __init__(self, home: Path, prefix: str = "Q", digits: int = 5, inventory: Path | None = None):
        self.home = Path(home).expanduser().resolve()
        self.home.mkdir(parents=True, exist_ok=True)
        self.prefix, self.digits = prefix, digits
        self._lock = threading.RLock()
        self.rates_path = self.home / "rates.yaml"
        if not self.rates_path.exists() and EXAMPLE_RATES.exists():
            shutil.copyfile(EXAMPLE_RATES, self.rates_path)
        from .catalogue import Catalogue
        from .db import DB
        from .sales import Sales
        fresh = not (self.home / "steel_yield.db").exists()
        self.db = DB(self.home / "steel_yield.db")
        from .master import Master
        self.master = Master(self.db)
        self.catalogue = Catalogue(self.db, self.master)
        self.sales = Sales(self.db)
        from .stock import Stock
        if inventory:
            from .inventory import InventoryStock
            self.stock = InventoryStock(self.db, self.catalogue, inventory)
        else:
            self.stock = Stock(self.db, self.catalogue)
        from .auth import Auth
        self.auth = Auth(self.db)
        if fresh or self.db.migrated:
            self.import_all()

    def import_all(self) -> int:
        """Bring every quote folder into the database (done once, on first use)."""
        n = 0
        for p in sorted(self.home.iterdir()):
            if (p / "quote.json").is_file():
                q = self._load(p)
                if q.get("customer"):
                    self.sales.ensure_customer(q["customer"])
                self.db.sync_quote(q, p)
                n += 1
        return n

    # -- the fabricator's own branding ------------------------------------------
    #
    # The quote goes out as the fabricator's document: their name, logo,
    # contact details and colour. Steel Yield shows only as a small mark in
    # the footer. Kept in <home>/branding.json and <home>/logo.<ext>; each
    # approved quote keeps its own copy, so a later change of logo or address
    # does not alter a quote already approved.

    BRAND_FIELDS = ("company", "address", "phone", "email", "website", "registration",
                    "vat_number", "colour", "terms")
    LOGO_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                  ".svg": "image/svg+xml"}
    MAX_LOGO = 2 * 1024 * 1024

    def branding(self, folder: Path | None = None) -> dict:
        base = folder / "brand" if folder and (folder / "brand" / "branding.json").exists() else self.home
        b = {}
        if (base / "branding.json").exists():
            b = json.loads((base / "branding.json").read_text(encoding="utf-8"))
        b = {k: str(b.get(k) or "") for k in self.BRAND_FIELDS}
        logo = next((base / f"logo{e}" for e in self.LOGO_TYPES if (base / f"logo{e}").is_file()), None)
        b["logo"] = logo.name if logo else ""
        b["logo_path"] = str(logo) if logo else ""
        return b

    def set_branding(self, fields: dict) -> dict:
        b = {k: str((fields or {}).get(k) or "").strip()[:2000] for k in self.BRAND_FIELDS}
        if b["colour"] and not re.fullmatch(r"#[0-9A-Fa-f]{6}", b["colour"]):
            raise QuoteError("Pick the colour as #RRGGBB, for example #0b4f8a.")
        if b["email"] and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", b["email"]):
            raise QuoteError(f"{b['email']} is not an email address.")
        with self._lock:
            (self.home / "branding.json").write_text(json.dumps(b, indent=2), encoding="utf-8")
        return self.branding()

    def set_logo(self, name: str, data: bytes) -> dict:
        ext = Path(name or "").suffix.lower()
        if ext not in self.LOGO_TYPES:
            raise QuoteError("Use a PNG, JPG or SVG file for the logo.")
        if not data:
            raise QuoteError("That logo file is empty.")
        if len(data) > self.MAX_LOGO:
            raise QuoteError("Keep the logo under 2 MB.")
        ok = {".png": data.startswith(b"\x89PNG"), ".jpg": data.startswith(b"\xff\xd8"),
              ".jpeg": data.startswith(b"\xff\xd8"),
              ".svg": b"<svg" in data[:4000].lower()}[ext]
        if not ok:
            raise QuoteError(f"{name} is not a {ext[1:].upper()} image inside.")
        with self._lock:
            for e in self.LOGO_TYPES:
                (self.home / f"logo{e}").unlink(missing_ok=True)
            (self.home / f"logo{'.jpg' if ext == '.jpeg' else ext}").write_bytes(data)
        return self.branding()

    def remove_logo(self) -> dict:
        with self._lock:
            for e in self.LOGO_TYPES:
                (self.home / f"logo{e}").unlink(missing_ok=True)
        return self.branding()

    def _keep_brand(self, folder: Path) -> None:
        """Copy today's branding into the quote, so it is sent as approved."""
        dest = folder / "brand"
        if dest.exists():
            shutil.rmtree(dest)
        dest.mkdir()
        b = self.branding()
        (dest / "branding.json").write_text(
            json.dumps({k: b[k] for k in self.BRAND_FIELDS}, indent=2), encoding="utf-8")
        if b["logo_path"]:
            shutil.copyfile(b["logo_path"], dest / b["logo"])

    def _render(self, folder: Path, q: dict) -> str:
        from .document import render
        return render(q, self.branding(folder))

    # -- numbering ------------------------------------------------------------

    def _counter(self) -> Path:
        return self.home / "register.json"

    def _next_number(self) -> str:
        pat = re.compile(rf"^{re.escape(self.prefix)}(\d{{{self.digits},}})\b")
        seen = [int(m.group(1)) for p in self.home.iterdir() if (m := pat.match(p.name))]
        issued = 0
        if self._counter().exists():
            issued = json.loads(self._counter().read_text()).get("last_issued", 0)
        n = max([issued, *seen]) + 1
        self._counter().write_text(json.dumps({"last_issued": n}))
        return f"{self.prefix}{n:0{self.digits}d}"

    # -- quotes ---------------------------------------------------------------

    def create(self, customer: str, operator: str) -> dict:
        customer, operator = (customer or "").strip(), (operator or "").strip()
        if not customer:
            raise QuoteError("Enter the customer's name.")
        cust = self.sales.ensure_customer(customer)
        if cust["status"] == "Closed":
            raise QuoteError(f"{cust['name']} is a closed customer; reopen them under Settings, Customers.")
        customer = cust["name"]
        if not operator:
            raise QuoteError("Enter your name as the operator.")
        with self._lock:
            number = self._next_number()
            folder = self.home / f"{number} - {SAFE.sub('', customer)[:60].strip() or 'Customer'}"
            (folder / "in").mkdir(parents=True)
            (folder / "out").mkdir()
            q = {"number": number, "customer": customer, "operator": operator,
                 "created": now(), "status": "DRAFT", "sales_status": "Open", "files": [],
                 "date_quoted": None, "approved_by": None, "sent_at": None,
                 "email": None, "result": None, "error": None, "history": []}
            self._log(q, "created", operator)
            self._save(folder, q)
            return self._public(folder, q)

    def _folder(self, number: str) -> Path:
        if not re.fullmatch(rf"{re.escape(self.prefix)}\d+", number or ""):
            raise QuoteError(f"No quote {number!r}.")
        hit = next((p for p in self.home.iterdir()
                    if p.is_dir() and p.name.split(" - ")[0] == number), None)
        if hit is None:
            raise QuoteError(f"No quote {number}.")
        return hit

    def _load(self, folder: Path) -> dict:
        return json.loads((folder / "quote.json").read_text(encoding="utf-8"))

    def _save(self, folder: Path, q: dict) -> None:
        tmp = folder / "quote.json.tmp"
        tmp.write_text(json.dumps(q, indent=2), encoding="utf-8")
        tmp.replace(folder / "quote.json")
        self.db.sync_quote(q, folder)

    # -- rates ------------------------------------------------------------------------

    def rates(self) -> dict:
        """The rates file as the page edits it, with each machine's, overhead's
        and labour rate's cost per hour worked out."""
        import yaml
        from src import pricing
        data = yaml.safe_load(self.rates_path.read_text(encoding="utf-8")) or {}
        data.setdefault("resources", {})
        for t in ("labour", "machines", "overheads"):
            data["resources"].setdefault(t, {})
        hourly, problems = {}, []
        for t in ("labour", "machines", "overheads"):
            for k in data["resources"][t]:
                try:
                    hourly[f"{t}/{k}"] = round(pricing.hourly(data["resources"], t, k), 4)
                except ValueError as exc:
                    problems.append(str(exc))
        try:
            pricing.load(self.rates_path)
        except ValueError as exc:
            problems.append(str(exc))
        return {"data": data, "hourly": hourly, "problems": problems, "file": str(self.rates_path),
                "measures": {k: v[1] for k, v in pricing.MEASURES.items()},
                "models": {k: list(v) for k, v in pricing.MODELS.items()}}

    def set_rates(self, data: dict, operator: str) -> dict:
        """Check the rates as pricing would read them, then keep them. The file
        as it was before the first change from this page is kept beside it as
        rates.yaml.bak (its comments are not carried into the new file)."""
        import tempfile

        import yaml
        from src import pricing
        if not (operator or "").strip():
            raise QuoteError("Enter your name so the change is recorded against it.")
        if not isinstance(data, dict) or not isinstance(data.get("items"), dict) or not data["items"]:
            raise QuoteError("The rates need at least one item.")
        text = yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8") as fh:
            fh.write(text)
            tmp = Path(fh.name)
        try:
            pricing.load(tmp)
        except ValueError as exc:
            raise QuoteError(str(exc)) from None
        finally:
            tmp.unlink(missing_ok=True)
        with self._lock:
            bak = self.rates_path.with_suffix(".yaml.bak")
            if not bak.exists():
                shutil.copyfile(self.rates_path, bak)
            head = (f"# Steel Yield rates. Saved from Settings, Rates by {operator.strip()} on {now()}.\n"
                    "# Rates are COST; quotes add markup. The file as it was is in rates.yaml.bak.\n")
            tmp = self.rates_path.with_suffix(".yaml.tmp")
            tmp.write_text(head + text, encoding="utf-8")
            tmp.replace(self.rates_path)
        return self.rates()

    def set_sales_status(self, number: str, status: str, operator: str) -> dict:
        """Where the quote stands with the customer. Won raises a sales order."""
        allowed = self.db.settings()["sales_statuses"]
        if status not in allowed:
            raise QuoteError(f"Choose one of: {', '.join(allowed)}.")
        if not (operator or "").strip():
            raise QuoteError("Enter your name so the change is recorded against it.")
        with self._lock:
            folder = self._folder(number)
            q = self._load(folder)
            if status == "Won" and not q.get("result"):
                raise QuoteError("Price the quote before marking it won.")
            old = q.get("sales_status") or "Open"
            q["sales_status"] = status
            self._log(q, f"status: {old} -> {status}", operator)
            self._save(folder, q)
            if status == "Won":
                so = self.sales.raise_order(number)
                if not q.get("so_number"):
                    q["so_number"] = so["son"]
                    self._log(q, f"sales order {so['son']} raised", operator)
                    self._save(folder, q)
            return self._public(folder, q)

    @staticmethod
    def _log(q: dict, what: str, who: str | None = None) -> None:
        q.setdefault("history", []).append({"at": now(), "what": what, "by": who})

    def _public(self, folder: Path, q: dict) -> dict:
        return {**q, "folder": str(folder)}

    def get(self, number: str) -> dict:
        folder = self._folder(number)
        return self._public(folder, self._load(folder))

    def list(self) -> list[dict]:
        out = []
        for p in sorted(self.home.iterdir(), reverse=True):
            if (p / "quote.json").is_file():
                q = self._load(p)
                res = q.get("result") or {}
                out.append({k: q.get(k) for k in ("number", "customer", "operator", "created",
                                                   "status", "date_quoted", "sales_status",
                                                   "so_number")}
                           | {"total": res.get("total"), "currency": res.get("currency")})
        return out

    # -- files ----------------------------------------------------------------

    def _editable(self, q: dict) -> None:
        if q["status"] in ("APPROVED", "SENT"):
            raise QuoteError(f"{q['number']} is {q['status'].lower()}; its files are fixed.")
        if q["status"] == "PROCESSING":
            raise QuoteError("Wait for the pricing to finish.")

    def add_file(self, number: str, name: str, data: bytes) -> dict:
        with self._lock:
            folder = self._folder(number)
            q = self._load(folder)
            self._editable(q)
            name = SAFE.sub("", Path(name or "").name).strip()
            ext = Path(name).suffix.lower()
            off = _disabled()
            if ext in off:
                raise QuoteError(f"{name}: {off[ext]}")
            if ext not in ACCEPT:
                raise QuoteError(f"{name or 'That file'} is not a drawing (PDF, DXF, DWG), "
                                 "NC1, IFC or a zip of them.")
            if not data:
                raise QuoteError(f"{name} is empty.")
            if ext == ".pdf" and not data.startswith(b"%PDF"):
                raise QuoteError(f"{name} is not a PDF inside.")
            if ext == ".ifc" and b"ISO-10303-21" not in data[:200]:
                raise QuoteError(f"{name} is not an IFC file inside.")
            if ext == ".dwg" and not data.startswith(b"AC10"):
                raise QuoteError(f"{name} is not a DWG file inside.")
            if ext == ".dxf" and b"SECTION" not in data[:4000].upper() and not \
                    data.startswith(b"AutoCAD Binary DXF"):
                raise QuoteError(f"{name} is not a DXF file inside.")
            added = []
            if ext == ".zip":
                added = self._unzip(folder / "in", data, name)
            else:
                (folder / "in" / name).write_bytes(data)
                added = [name]
            q["files"] = sorted(set(q["files"]) | set(added))
            q["status"], q["result"], q["error"] = "DRAFT", None, None
            self._log(q, f"added {name}" + (f" ({len(added)} files)" if ext == ".zip" else ""))
            self._save(folder, q)
            return self._public(folder, q)

    def _unzip(self, dest: Path, data: bytes, name: str) -> list[str]:
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile:
            raise QuoteError(f"{name} is not a zip file inside.") from None
        added = []
        for info in z.infolist():
            base = SAFE.sub("", Path(info.filename).name).strip()
            if info.is_dir() or not base or base.startswith(".") or "__MACOSX" in info.filename:
                continue
            if Path(base).suffix.lower() not in ACCEPT - {".zip"}:
                continue
            if len(added) >= MAX_FILES:
                raise QuoteError(f"{name} holds more than {MAX_FILES} files.")
            # Flattened, by name only: nothing in a zip writes outside in/.
            (dest / base).write_bytes(z.read(info))
            added.append(base)
        if not added:
            raise QuoteError(f"{name} holds no drawings, NC1 or IFC files.")
        return added

    def remove_file(self, number: str, name: str) -> dict:
        with self._lock:
            folder = self._folder(number)
            q = self._load(folder)
            self._editable(q)
            if name in q["files"]:
                (folder / "in" / name).unlink(missing_ok=True)
                q["files"].remove(name)
                q["status"], q["result"] = "DRAFT", None
                self._log(q, f"removed {name}")
                self._save(folder, q)
            return self._public(folder, q)

    # -- processing -------------------------------------------------------------

    def process(self, number: str, wait: bool = False) -> dict:
        with self._lock:
            folder = self._folder(number)
            q = self._load(folder)
            self._editable(q)
            if not q["files"]:
                raise QuoteError("Load at least one file first.")
            q["status"], q["error"] = "PROCESSING", None
            self._log(q, "pricing started")
            self._save(folder, q)
        t = threading.Thread(target=self._run, args=(folder,), daemon=True)
        t.start()
        if wait:
            t.join()
        return self.get(number)

    def _run(self, folder: Path) -> None:
        try:
            runs = read_job(folder / "in", folder / "out")
            with self._lock:
                q = self._load(folder)
                result = self._reprice(folder, q, runs)
                q["result"], q["status"] = result, "READY"
                self._log(q, f"priced at {result['total']:,.2f} {result['currency']}")
                self._save(folder, q)
        except Exception as exc:                          # noqa: BLE001
            with self._lock:
                q = self._load(folder)
                q["status"] = "FAILED"
                q["error"] = f"{type(exc).__name__}: {exc}"
                q["trace"] = traceback.format_exc()[-4000:]
                self._log(q, "pricing failed")
                self._save(folder, q)

    # -- adjusting: the bill, the markup, the discount -------------------------

    def _adj(self, folder: Path) -> dict:
        from .bom import empty
        p = folder / "adjustments.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else empty()

    def _reprice(self, folder: Path, q: dict, runs: list[dict] | None = None) -> dict:
        return price_job(folder / "out", self.rates_path, self._adj(folder), q.get("terms"),
                         runs if runs is not None else (q.get("result") or {}).get("runs", []),
                         self.currencies()["rates"], self.catalogue,
                         self.db.settings()["material_items"], self._material(folder, q))

    def _material(self, folder: Path, q: dict) -> dict:
        """How this quote prices its material, and its nest if it has one."""
        cfg = self.db.settings()["material_pricing"]
        p = folder / "nest.json"
        return {"mode": q.get("material_mode") or cfg["mode"],
                "remnant_percent": cfg["remnant_charge_percent"],
                "nest": json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None}

    def _adjustable(self, folder: Path, operator: str) -> dict:
        q = self._load(folder)
        if q["status"] != "READY":
            raise QuoteError({"APPROVED": "The quote is approved; its price is fixed.",
                              "SENT": "The quote is sent; its price is fixed.",
                              "PROCESSING": "Wait for the pricing to finish."}
                             .get(q["status"], "Price the quote first."))
        if not (operator or "").strip():
            raise QuoteError("Enter your name so the change is recorded against it.")
        return q

    # -- currencies -------------------------------------------------------------

    def currencies(self) -> dict:
        """The rates' own currency, and conversion rates the operator keeps:
        {"base": "GBP", "rates": {"EUR": {"rate": 1.17, "as_of": ..., "by": ...}}}.
        1 unit of base = rate units of the other. Kept by hand - the app is
        offline - so each carries the date it was set."""
        import sys
        sys.path.insert(0, str(ROOT))
        from src import pricing
        try:
            base = pricing.load(self.rates_path).get("currency", "") or "GBP"
        except Exception:                                   # noqa: BLE001
            base = "GBP"
        p = self.home / "currencies.json"
        rates = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        rates.pop(base, None)
        return {"base": base, "rates": dict(sorted(rates.items()))}

    def set_currency(self, code: str, rate, operator: str) -> dict:
        code = str(code or "").strip().upper()
        if not re.fullmatch(r"[A-Z]{3}", code):
            raise QuoteError("Use the three-letter currency code, e.g. EUR or USD.")
        cur = self.currencies()
        if code == cur["base"]:
            raise QuoteError(f"{code} is the currency the rates are in.")
        try:
            r = float(rate)
        except (TypeError, ValueError):
            raise QuoteError("The conversion rate must be a number.") from None
        if not 0 < r < 1e6:
            raise QuoteError("The conversion rate must be more than 0.")
        if not (operator or "").strip():
            raise QuoteError("Enter your name so the rate is recorded against it.")
        with self._lock:
            rates = cur["rates"]
            rates[code] = {"rate": round(r, 6), "as_of": now(), "by": operator.strip()}
            (self.home / "currencies.json").write_text(json.dumps(rates, indent=2), encoding="utf-8")
        return self.currencies()

    def remove_currency(self, code: str) -> dict:
        with self._lock:
            rates = self.currencies()["rates"]
            rates.pop(str(code or "").upper(), None)
            (self.home / "currencies.json").write_text(json.dumps(rates, indent=2), encoding="utf-8")
        return self.currencies()

    # -- notes --------------------------------------------------------------------

    def set_notes(self, number: str, operator: str, notes: dict) -> dict:
        """Notes on the quote: ``customer`` (printed on the quote), ``internal``
        (never printed), and ``items`` {work item: note printed under it}."""
        with self._lock:
            folder = self._folder(number)
            q = self._load(folder)
            if q["status"] in ("APPROVED", "SENT"):
                raise QuoteError(f"The quote is {q['status'].lower()}; its notes are fixed.")
            if not (operator or "").strip():
                raise QuoteError("Enter your name so the note is recorded against it.")
            old = q.get("notes") or {}
            new = {"customer": str(notes.get("customer") or "").strip()[:4000],
                   "internal": str(notes.get("internal") or "").strip()[:4000],
                   "items": {str(k): str(v).strip()[:500]
                             for k, v in (notes.get("items") or {}).items() if str(v).strip()}}
            q["notes"] = new
            for k, what in (("customer", "note to customer"), ("internal", "internal note")):
                if old.get(k, "") != new[k]:
                    self._log(q, f"{what} {'changed' if new[k] else 'cleared'}", operator.strip())
            if old.get("items", {}) != new["items"]:
                self._log(q, "work line notes: " + (", ".join(new["items"]) or "cleared"),
                          operator.strip())
            self._save(folder, q)
            return self._public(folder, q)

    # -- what each file gave ------------------------------------------------------

    def _run_dir(self, folder: Path, run: dict) -> Path | None:
        bill = run.get("bill")
        if not bill:
            return None
        d = Path(bill).resolve().parent
        out = (folder / "out").resolve()
        return d if out in d.parents else None

    def details(self, number: str) -> list[dict]:
        """Per file (and per sheet of a combined PDF): what was read - title
        block, scale, the bill lines it gave as they now stand, and its issues."""
        folder = self._folder(number)
        q = self._load(folder)
        runs = (q.get("result") or {}).get("runs") or []
        rows = self.bom(number)["rows"] if (folder / "out" / "bill_as_read.csv").exists() else []
        out = []
        for i, run in enumerate(runs):
            d = {"index": i, "source": run["source"], "file": run.get("file") or run["source"],
                 "sheet": run.get("sheet"), "ok": run["ok"], "error": run.get("error"),
                 "parts": run.get("parts"), "pieces": run.get("pieces"),
                 "title_block": {}, "scale": None, "views": [], "issues": [], "conflicts": [],
                 "questions": [], "welds": None, "has_sheet": False, "has_overlay": False,
                 "summary": {}}
            rd = self._run_dir(folder, run) if run["ok"] else None
            drawings = set(run.get("drawings") or [])
            d["bom"] = [r for r in rows if r.get("drawing") in drawings and not r["_added"]]
            if rd:
                ev = next(rd.glob("*_Evidence_and_Validation.json"), None)
                if ev:
                    e = json.loads(ev.read_text(encoding="utf-8"))
                    d["title_block"] = {k: v for k, v in (e.get("title_block_keys") or {}).items()
                                        if str(v).strip()}
                    sc = e.get("scale_calibration") or {}
                    d["scale"] = {"resolved": sc.get("resolved"),
                                  "pt_per_mm": sc.get("pt_per_mm"),
                                  "why": sc.get("block_reason")}
                    d["views"] = [v.get("label") or v.get("kind") for v in
                                  ((e.get("layout") or {}).get("views") or [])]
                    d["issues"] = list(e.get("blockers") or [])
                    d["conflicts"] = [c.get("description") for c in e.get("conflicts") or []]
                    d["questions"] = [x.get("asks") for x in e.get("open_questions") or []]
                    w = e.get("weld_rules") or {}
                    d["welds"] = {k: {"welds": v.get("welds"), "mm": v.get("total_length_mm")}
                                  for k, v in w.items() if isinstance(v, dict)}
                rep = next(rd.glob("*_Model_Conversion_Report.json"), None)
                if rep:
                    r = json.loads(rep.read_text(encoding="utf-8"))
                    d["summary"] = {k: v for k, v in r.items()
                                    if isinstance(v, (int, float, str)) and k not in ("outputs",)}
                    d["issues"] += [f"{x.get('file')}: {x.get('error')}" for x in r.get("failed") or []
                                    if isinstance(x, dict)]
                d["has_overlay"] = next(rd.glob("*_Source_Evidence_Overlay.pdf"), None) is not None
                d["has_sheet"] = self._sheet_pdf(folder, run) is not None
            out.append(d)
        return out

    def features(self, number: str, index: int) -> list[dict]:
        """Every part one file gave, with each feature cut into it: holes,
        outline and cut-outs, end cuts (mitres and bevels on member ends),
        copes, notches, corner cuts and bends - as a nesting or saw-drill
        line lists them."""
        folder = self._folder(number)
        runs = ((self._load(folder).get("result") or {}).get("runs") or [])
        if not 0 <= index < len(runs):
            raise QuoteError("No such file in this quote.")
        rd = self._run_dir(folder, runs[index]) if runs[index]["ok"] else None
        if not rd:
            return []
        # Welds are counted per assembly, not per part: they go with its main member.
        welds: dict = {}
        drawings = set(runs[index].get("drawings") or [])
        bill = folder / "out" / "bill_of_work.csv"
        if bill.is_file():
            with bill.open(encoding="utf-8-sig", newline="") as fh:
                for r in csv.DictReader(fh, delimiter=";"):
                    if r.get("line") == "WELD" and r.get("drawing") in drawings:
                        welds.setdefault(r.get("assembly"), []).append(
                            {"size": r.get("weld_size") or "", "mm": r.get("weld_mm") or None,
                             "what": r.get("description") or ""})
        out = []
        for f in sorted(rd.rglob("*_Fabrication_Features.json")):
            doc = json.loads(f.read_text(encoding="utf-8"))
            for a in doc.get("assemblies") or []:
                parts = a.get("parts") or []
                main = next((p for p in parts if p.get("part_mark") == a.get("assembly_mark")),
                            next((p for p in parts if p.get("part_type") == "MAIN_MEMBER"), None))
                for p in parts:
                    out.append(part_features(p, a, welds.get(a.get("assembly_mark"), [])
                                             if p is main else []))
        return out

    def nc_part(self, number: str, index: int, mark: str, assembly: str = "") -> dict:
        """One part's DSTV NC1, written from what was read off the drawing, for the
        NC viewer. The bevel angles go in the ST header (items 17-20, DSTV sign),
        which the plain writer leaves square. Where the writer refuses (a hole with
        no position, a section not resolved) the reason comes back instead."""
        import tempfile

        from src.fabrication_schema import Part
        from src.nc1_writer import status_lines, write_nc1

        from .db import _end_cuts
        folder = self._folder(number)
        runs = ((self._load(folder).get("result") or {}).get("runs") or [])
        if not 0 <= index < len(runs):
            raise QuoteError("No such file in this quote.")
        rd = self._run_dir(folder, runs[index]) if runs[index]["ok"] else None
        if not rd:
            raise QuoteError("This file was not read.")
        for f in sorted(rd.rglob("*_Fabrication_Features.json")):
            doc = json.loads(f.read_text(encoding="utf-8"))
            candidates = []
            for a in doc.get("assemblies") or []:
                asm_mark = a.get("assembly_mark") or ""
                for p in a.get("parts") or []:
                    pm = p.get("part_mark") or asm_mark
                    if pm == mark:
                        candidates.append((asm_mark == assembly if assembly else True, a, p))
            candidates.sort(key=lambda item: not item[0])
            for _, a, p in candidates[:1]:
                    part = Part.model_validate(p)
                    prof = p.get("profile") or {}
                    ends = _end_cuts(f.parent).get((mark, str(prof.get("designation") or ""))) or {}
                    nest = ends.get("nest") or {}
                    view = {"mark": mark, "name": prof.get("designation"), "code": prof.get("dstv_code"),
                            "grade": (p.get("material") or {}).get("grade"), "qty": p.get("quantity_in_project") or 1,
                            "length": p.get("manufacturing_length_mm") or 0, "h": prof.get("depth_mm"),
                            "b": prof.get("width_mm"), "tw": prof.get("web_thickness_mm"),
                            "tf": prof.get("flange_thickness_mm"), "r": prof.get("fillet_radius_mm"),
                            "kgm": prof.get("mass_per_m"), "file": f.name.replace("_Fabrication_Features.json", ""),
                            "order": number, "tiltS": nest.get("tiltS", 0), "tiltE": nest.get("tiltE", 0),
                            "flS": nest.get("flS", 0), "flE": nest.get("flE", 0),
                            "plane": "flange" if (nest.get("flS") or nest.get("flE")) and not (nest.get("tiltS") or nest.get("tiltE")) else "web",
                            "tiltSrc": "from the drawing's end cuts" if ends else ""}
                    if prof.get("dstv_code") == "B":          # a plate: its face is as tall as it is wide
                        view.update(h=p.get("width_mm") or prof.get("width_mm"), b=p.get("thickness_mm"),
                                    tw=p.get("thickness_mm"), tf=p.get("thickness_mm"))
                    try:
                        with tempfile.TemporaryDirectory() as td:
                            out = write_nc1(part, Path(td) / "part.nc1", order=number,
                                            drawing=view["file"],
                                            status_lines=status_lines(part, view["file"], None, "PREVIEW"))
                            text = out.read_text(encoding="ascii")
                    except (ValueError, NotImplementedError) as e:
                        return {"part": view, "nc": None, "error": str(e)}
                    if part.profile and part.profile.dstv_code != "B":
                        text = _nc_header_angles(text, view)
                    view["raw"] = text
                    return {"part": view, "nc": text, "error": None}
        raise QuoteError(f"No part {mark} in this file.")

    def features_csv(self, number: str) -> bytes:
        """One line per feature, every file in the quote."""
        import io
        runs = ((self._load(self._folder(number)).get("result") or {}).get("runs") or [])
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";")
        w.writerow(["file", "assembly", "part", "profile", "grade", "length_mm", "qty",
                    "feature", "id", "detail", "face", "x_mm", "y_mm", "size_mm", "status"])
        for i, run in enumerate(runs):
            for p in self.features(number, i):
                base = [run["source"], p["assembly"], p["mark"], p["profile"], p["grade"],
                        p["length_mm"], p["qty"]]
                rows = feature_rows(p)
                for r in rows or [{"feature": "", "id": "", "detail": "no features read"}]:
                    w.writerow(base + [r.get(k, "") if r.get(k) is not None else ""
                                       for k in ("feature", "id", "detail", "face", "x_mm",
                                                 "y_mm", "size_mm", "status")])
        return ("\ufeff" + buf.getvalue()).encode("utf-8")

    def _sheet_pdf(self, folder: Path, run: dict) -> Path | None:
        if run.get("sheet"):
            for p in (folder / "out" / "_work" / "sheets").glob(f"{run['sheet']}.pdf"):
                return p
        p = folder / "in" / (run.get("file") or "")
        return p if p.suffix.lower() == ".pdf" and p.is_file() else None

    def view_png(self, number: str, index: int, kind: str, dpi: int = 110) -> bytes:
        """The sheet as read (``sheet``), or with what was read marked (``overlay``)."""
        import pymupdf
        folder = self._folder(number)
        runs = ((self._load(folder).get("result") or {}).get("runs") or [])
        if not 0 <= index < len(runs):
            raise QuoteError("No such file in this quote.")
        run = runs[index]
        pdf = None
        if kind == "overlay":
            rd = self._run_dir(folder, run)
            pdf = next(rd.glob("*_Source_Evidence_Overlay.pdf"), None) if rd else None
        elif kind == "sheet":
            pdf = self._sheet_pdf(folder, run)
        if not pdf:
            raise QuoteError("No picture of that sheet.")
        dpi = max(30, min(int(dpi), 200))
        with pymupdf.open(pdf) as doc:
            page = doc[0]
            zoom = dpi / 72 * min(1.0, 3370 / max(page.rect.width, 1))
            return page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).tobytes("png")

    def bom(self, number: str) -> dict:
        from src import bill_of_work
        from .bom import EDITABLE, apply
        folder = self._folder(number)
        base = folder / "out" / "bill_as_read.csv"
        if not base.exists():
            raise QuoteError("Price the quote first.")
        rows, stats = apply(bill_of_work.read(base), self._adj(folder))
        return {"rows": rows, "stats": stats, "editable": list(EDITABLE)}

    def adjust_bom(self, number: str, operator: str, req: dict) -> dict:
        from src import bill_of_work
        from .bom import BomError, change
        with self._lock:
            folder = self._folder(number)
            q = self._adjustable(folder, operator)
            try:
                adj, said = change(self._adj(folder),
                                   bill_of_work.read(folder / "out" / "bill_as_read.csv"), req)
            except BomError as e:
                raise QuoteError(str(e)) from None
            (folder / "adjustments.json").write_text(json.dumps(adj, indent=2), encoding="utf-8")
            before = (q["result"] or {}).get("total")
            q["result"] = self._reprice(folder, q)
            for line in said:
                self._log(q, "bill: " + line, operator.strip())
            if before != q["result"]["total"]:
                self._log(q, f"re-priced {before:,.2f} -> {q['result']['total']:,.2f}",
                          operator.strip())
            self._save(folder, q)
            return self._public(folder, q)

    def set_terms(self, number: str, operator: str, terms: dict) -> dict:
        from .commercial import TermsError, check
        with self._lock:
            folder = self._folder(number)
            q = self._adjustable(folder, operator)
            items = [i["item"] for i in (q["result"] or {}).get("items", [])]
            try:
                new = check(terms or {}, items)
            except TermsError as e:
                raise QuoteError(str(e)) from None
            cur = self.currencies()
            if new["currency"] in (None, cur["base"]):
                new["currency"] = None
            elif new["currency"] not in cur["rates"]:
                raise QuoteError(f"No conversion rate held for {new['currency']}; "
                                 "add it under Currencies.")
            old = (q["result"] or {}).get("terms") or {}
            q["terms"] = new
            q["result"] = self._reprice(folder, q)
            said = []
            if old.get("markup_percent") != new["markup_percent"]:
                said.append(f"markup {old.get('markup_percent', 0):g}% -> {new['markup_percent']:g}%")
            if old.get("item_markup", {}) != new["item_markup"]:
                said.append("item markups " + (", ".join(f"{k} {v:g}%" for k, v in
                                                          new["item_markup"].items()) or "cleared"))
            if (old.get("currency") or None) != new["currency"]:
                said.append(f"currency {new['currency'] or self.currencies()['base']}"
                            + (f" at {q['result']['fx']['rate']:g}" if q["result"].get("fx") else ""))
            if old.get("discount") != new["discount"]:
                d = new["discount"]
                said.append("no discount" if not d else
                            f"discount {d['value']:g}{'%' if d['type'] == 'percent' else ' ' + q['result']['currency']}"
                            + (f" ({d['reason']})" if d["reason"] else ""))
            for line in said or ["terms saved, unchanged"]:
                self._log(q, line, operator.strip())
            self._save(folder, q)
            return self._public(folder, q)

    # -- material: flat rate or the quote's nest -------------------------------

    def nest_parts(self, number: str) -> dict:
        """The quote's parts in the nesting engine's form, with their features
        and the catalogue's stock, and the nest held for the quote."""
        import sys
        sys.path.insert(0, str(ROOT))
        from src import bill_of_work
        from . import quote_nest
        from .db import _end_cuts
        from .nesting import stock_for
        folder = self._folder(number)
        q = self._load(folder)
        bill = folder / "out" / "bill_of_work.csv"
        if not bill.is_file():
            raise QuoteError("Price the quote first.")
        rows = bill_of_work.read(bill)
        parts, skipped = quote_nest.parts_for(rows, _end_cuts(folder / "out"), number, self._feats(number))
        p = folder / "nest.json"
        nest = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None
        fp = quote_nest.fingerprint(rows)
        mat = self._material(folder, q)
        return {"orders": [number], "parts": parts, "skipped": skipped,
                "stock": stock_for(parts, self.catalogue), "fingerprint": fp,
                "mode": mat["mode"], "remnant_percent": mat["remnant_percent"],
                "nest": nest, "stale": bool(nest) and nest.get("fingerprint") != fp}

    def _feats(self, number: str) -> dict:
        """Every part's features in a quote, by (assembly, mark) and by mark alone."""
        feats: dict = {}
        try:
            q = self._load(self._folder(number))
        except QuoteError:
            return feats
        for i, run in enumerate((q.get("result") or {}).get("runs") or []):
            if run.get("ok"):
                for pf in self.features(number, i):
                    feats.setdefault((pf.get("assembly"), pf.get("mark")), pf)
                    feats.setdefault((None, pf.get("mark")), pf)
        return feats

    def order_parts(self, sons: list[str] | None = None, batch: int | None = None,
                    any_status: bool = False) -> dict:
        """Live orders' parts in the engine's form, with features, and the stock
        they may be nested on: free pieces and those already reserved to them."""
        from .nesting import nc_parts
        from .quote_nest import brief
        lines, got = self.sales.live_lines(sons, batch, any_status)
        for ln in lines:
            ln["key"] = f"{ln['order']}|{ln.get('drawing') or ''}|{ln.get('assembly') or ''}|{ln.get('mark') or ''}"
        parts, skipped = nc_parts(lines)
        feats = {qn: self._feats(qn) for qn in {ln["quote"] for ln in lines}}
        by_key = {ln["key"]: ln for ln in lines}
        for p in parts:
            ln = by_key.get(p["key"]) or {}
            f = feats.get(ln.get("quote")) or {}
            pf = f.get((ln.get("assembly"), p["mark"])) or f.get((None, p["mark"]))
            p["features"] = brief(pf) if pf else []
            p["drawing"] = ln.get("drawing")
            p["assembly"] = "" if ln.get("assembly") in (None, "UNKNOWN") else ln["assembly"]
            p["holes"] = sum(int(n) for n in re.findall(r"x(\d+)(?:\||$)", str(ln.get("holes") or "")))
        return {"orders": got, "parts": parts, "skipped": skipped,
                "stock": self.stock.stock_for(parts, got)}

    def send_to_nesting(self, sons: list[str] | None, batch: int | None) -> dict:
        """Orders or a batch, left as a cut list on the suite's Nesting page."""
        if not self.stock.joined:
            raise QuoteError("Nesting is part of this app here.")
        got = self.order_parts(sons, batch)
        got["customers"] = {o["son"]: o["customer"] for o in self.sales.orders()}
        b = next((x for x in self.sales.batches() if x["id"] == batch), None) if batch is not None else None
        return self.stock.send(got, b)

    def set_material(self, number: str, operator: str, mode: str, nest: dict | None) -> dict:
        """Price this quote's material flat or from its nest; a nest sent with
        it is checked against the quote's parts and kept."""
        from . import quote_nest
        if mode not in quote_nest.MODES:
            raise QuoteError("Material is priced at a flat rate or from the nest.")
        with self._lock:
            folder = self._folder(number)
            q = self._adjustable(folder, operator)
            if nest is not None:
                got = self.nest_parts(number)
                try:
                    kept = quote_nest.check(nest, got["parts"], got["fingerprint"])
                except ValueError as e:
                    raise QuoteError(str(e)) from None
                kept["made_at"] = now()
                (folder / "nest.json").write_text(json.dumps(kept, indent=1), encoding="utf-8")
                self._log(q, f"nested: {sum(len(g['bars']) for g in kept['groups'])} bar(s)",
                          operator.strip())
            was = q.get("material_mode") or self.db.settings()["material_pricing"]["mode"]
            q["material_mode"] = mode
            q["result"] = self._reprice(folder, q)
            if was != mode:
                self._log(q, f"material {'from the nest' if mode == 'nested' else 'at a flat rate'}",
                          operator.strip())
            self._save(folder, q)
            return self._public(folder, q)

    # -- approval and sending ---------------------------------------------------

    def approve(self, number: str, operator: str, accept_exclusions: bool = False) -> dict:
        with self._lock:
            folder = self._folder(number)
            q = self._load(folder)
            operator = (operator or "").strip()
            if q["status"] != "READY":
                raise QuoteError({"APPROVED": "Already approved.", "SENT": "Already sent.",
                                  "PROCESSING": "Wait for the pricing to finish."}
                                 .get(q["status"], "Price the quote before approving it."))
            if not operator:
                raise QuoteError("Enter your name to approve.")
            excl = (q["result"] or {}).get("exclusions") or []
            if excl and not accept_exclusions:
                raise QuoteError(f"{len(excl)} item(s) could not be priced. Tick to quote "
                                 "them as exclusions, or fix the rates and price again.")
            self._keep_brand(folder)
            q["status"], q["approved_by"], q["date_quoted"] = "APPROVED", operator, now()
            self._log(q, "approved" + (f" with {len(excl)} exclusion(s)" if excl else ""), operator)
            self._save(folder, q)
            return self._public(folder, q)

    def send(self, number: str, operator: str, email: str | None) -> dict:
        with self._lock:
            folder = self._folder(number)
            q = self._load(folder)
            if q["status"] not in ("APPROVED", "SENT"):
                raise QuoteError("Approve the quote before sending it.")
            email = (email or "").strip() or None
            if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
                raise QuoteError(f"{email} is not an email address.")
            (folder / f"{q['number']} Quote.html").write_text(self._render(folder, q),
                                                              encoding="utf-8")
            first = q["status"] == "APPROVED"
            q["status"], q["email"] = "SENT", email
            q["sent_at"] = q.get("sent_at") or now()
            self._log(q, ("sent" if first else "sent again") + (f" to {email}" if email else ""),
                      (operator or "").strip() or q["approved_by"])
            self._save(folder, q)
            return self._public(folder, q)

    def document(self, number: str) -> str:
        folder = self._folder(number)
        q = self._load(folder)
        if q["status"] not in ("APPROVED", "SENT", "READY"):
            raise QuoteError("Price the quote to see its document.")
        return self._render(folder, q)

    def output_file(self, number: str, name: str) -> Path:
        folder = self._folder(number)
        allowed = {"bill_of_work.csv", "job_Priced.csv", "job_Price_Summary.csv",
                   "bill_of_work_summary.csv"}
        if name not in allowed:
            raise QuoteError("Not a file this quote offers.")
        p = folder / "out" / name
        if not p.is_file():
            raise QuoteError("Price the quote first.")
        return p


# -- features of a part -----------------------------------------------------------------

FACES = {"v": "web", "o": "top flange", "u": "bottom flange", "h": "back"}


def _r(x, nd=1):
    return None if x is None else round(float(x), nd)


def _nc_header_angles(text: str, view: dict) -> str:
    """Put the end-cut angles into ST items 17-20. DSTV gives the web cut with the
    opposite sign to the nest engine's lean (the engine reads -item 17 as tiltS)."""
    lines = text.split("\n")
    st = lines.index("ST")
    first = st + 2                      # skip the ** comment after ST: item 1 follows
    vals = [-(view["tiltS"] or 0), -(view["tiltE"] or 0), view["flS"] or 0, view["flE"] or 0]
    for k, v in enumerate(vals):
        lines[first + 16 + k] = f"  {v + 0.0:.3f}"
    return "\n".join(lines)

def part_features(p: dict, a: dict, welds: list) -> dict:
    """A part from the features file, cut down to what a workshop list shows."""
    f = p.get("features") or {}
    prof = p.get("profile") or {}
    designation = str(prof.get("designation") or prof.get("raw_text") or "").upper()
    plate = (str(prof.get("family") or "").upper() in {"PL", "PLT", "FL", "BL", "FLT", "PLATE"}
             or designation.startswith(("PL", "FL", "BL")) or prof.get("dstv_code") == "B")
    holes = []
    for h in f.get("holes") or []:
        holes.append({"id": h.get("feature_id"), "kind": h.get("kind"),
                      "dia": _r(h.get("diameter_mm")), "slot": _r(h.get("slot_length_mm")),
                      "slot_axis": h.get("slot_axis"),
                      "face": "plate" if plate else FACES.get(h.get("face"), h.get("face")),
                      "x": _r(h.get("x_mm")), "y": _r(h.get("y_mm")),
                      "status": h.get("validation_status"), "why": h.get("block_reason")})
    groups: dict = {}
    for h in holes:
        key = (h["kind"], h["dia"], h["slot"], h["face"])
        groups[key] = groups.get(key, 0) + 1
    contours = []
    for c in f.get("contours") or []:
        pts = list(c.get("points") or [])
        if len(pts) > 1 and pts[0] == pts[-1]:      # a closed ring repeats its start
            pts.pop()
        xs, ys = [q[0] for q in pts], [q[1] for q in pts]
        contours.append({"id": c.get("contour_id"), "outer": c.get("is_outer", True),
                         "points": [[_r(x), _r(y)] for x, y in pts], "corners": len(pts),
                         "size": [_r(max(xs) - min(xs)), _r(max(ys) - min(ys))] if pts else None,
                         "area_mm2": _r(c.get("area_mm2"), 0), "closed": c.get("closed"),
                         "status": c.get("status")})
    end_cuts = _end_cuts(f.get("end_cuts") or [], prof)
    ends = end_summary(end_cuts)
    return {
        "mark": p.get("part_mark"), "assembly": a.get("assembly_mark"),
        "type": p.get("part_type"), "plate": plate, "profile": prof.get("designation") or prof.get("raw_text"),
        "family": prof.get("family"), "profile_resolved": prof.get("resolved"),
        "grade": (p.get("material") or {}).get("grade"),
        "qty": p.get("quantity_in_project"), "length_mm": _r(p.get("manufacturing_length_mm")),
        "depth_mm": _r(prof.get("depth_mm") or prof.get("width_mm")), "width_mm": _r(p.get("width_mm") or prof.get("width_mm")), "thickness_mm": _r(p.get("thickness_mm")),
        "mass_kg": _r(p.get("mass_kg") if p.get("mass_kg") is not None else p.get("mass_kg_computed"), 2),
        "end1": _end_word(p.get("end1_condition"), end_cuts, "START"),
        "end2": _end_word(p.get("end2_condition"), end_cuts, "FINISH"),
        "ends": ends,
        "end_plate": p.get("end_plate_class"),
        "corner_relief": p.get("corner_relief"), "corner_relief_mm": _r(p.get("corner_relief_mm")),
        "holes": holes,
        "hole_groups": [{"kind": k[0], "dia": k[1], "slot": k[2], "face": k[3], "count": n}
                        for k, n in groups.items()],
        "contours": contours, "end_cuts": end_cuts,
        "copes": [{"end": c.get("end"), "flange": c.get("flange"), "length": _r(c.get("length_mm")),
                   "depth": _r(c.get("depth_mm")), "radius": _r(c.get("radius_mm"))}
                  for c in f.get("cope_features") or []],
        "notches": [{"edge": n.get("edge"), "start": _r(n.get("start_mm")), "length": _r(n.get("length_mm")),
                     "depth": _r(n.get("depth_mm")), "radius": _r(n.get("radius_mm")),
                     "face": FACES.get(n.get("face"), n.get("face"))}
                    for n in f.get("notch_features") or []],
        "corner_cuts": [{"end": c.get("end"), "corner": c.get("corner"), "kind": c.get("kind"),
                         "along": _r(c.get("along_mm")), "across": _r(c.get("across_mm")),
                         "radius": _r(c.get("radius_mm"))}
                        for c in f.get("corner_cuts") or []],
        "bends": [{"id": b.get("bend_id"), "at": _r(b.get("at_mm")), "angle": _r(b.get("angle_deg")),
                   "direction": b.get("direction"), "radius": _r(b.get("inside_radius_mm"))}
                  for b in f.get("bend_features") or []],
        "mitres": f.get("mitres") or 0, "scribes": f.get("scribes") or 0,
        "welds": welds,
        "geometry": p.get("geometry_status"), "release": p.get("release_state"),
        "blocks": p.get("nc_block_reasons") or [],
    }


def _end_cuts(cuts: list, prof: dict) -> list[dict]:
    """Each end cut as the workshop reads it: which end, the angle, the plane
    it leans in (a skew seen in the web, cut across the flanges; or one seen
    in plan, across the web), and how far the cut runs along the member over
    the section - the printed offset where there is one."""
    import math
    out = []
    for e in cuts:
        ang = float(e.get("angle_deg") or 0)
        n = e.get("normal") or [1, 0, 0]
        ny, nz = abs(float(n[1] if len(n) > 1 else 0)), abs(float(n[2] if len(n) > 2 else 0))
        plane = "web" if ny >= nz else "flange"
        raw = str((e.get("evidence") or {}).get("raw_value") or "")
        m = re.search(r"offset (\d+(?:\.\d+)?) printed", raw)
        over = prof.get("depth_mm") if plane == "web" else prof.get("width_mm")
        off = float(m.group(1)) if m else (over * math.tan(math.radians(ang)) if over and ang else None)
        out.append({"end": e.get("end"), "angle": _r(ang, 2),
                    "kind": "square" if abs(ang) < 0.05 else "bevel",
                    "plane": None if abs(ang) < 0.05 else plane,
                    "offset": _r(off, 1) if off else None, "over": _r(over), "printed": bool(m),
                    "normal": [float(v) for v in n[:3]], "source": e.get("source")})
    return out


def end_summary(cuts: list[dict]) -> dict | None:
    """The member's ends in one line: bevelled at one end or both, and if both,
    whether the two cuts are parallel (a parallelogram, both leaning the same
    way) or opposed (a trapezium). Two cuts either way - the saw is set twice."""
    bev = [c for c in cuts if c["kind"] == "bevel"]
    if not bev:
        return None
    if len(bev) == 1:
        c = bev[0]
        return {"cuts": 1, "both": False, "text": f"bevel at the {c['end'].lower()} end only, {c['angle']}°"
                + (f", {c['offset']:g} mm over the {c['plane']}" if c["offset"] else "")}
    a, b = bev[0], bev[1]
    # Parallel cut planes have opposite outward normals.
    na, nb = a["normal"], b["normal"]
    dot = sum(x * y for x, y in zip(na, nb))
    shape = "parallel (parallelogram)" if dot < -0.999 else "opposed (trapezium)" if dot < 0 else "mixed"
    same = abs((a["angle"] or 0) - (b["angle"] or 0)) < 0.05
    ang = f"{a['angle']}°" if same else f"{a['angle']}° / {b['angle']}°"
    off = a["offset"] if same and a["offset"] == b["offset"] else None
    return {"cuts": 2, "both": True, "shape": shape.split()[0],
            "text": f"bevel both ends, {ang}, {shape}" + (f", {off:g} mm over the {a['plane']}" if off else "")}


def _end_word(cond, cuts: list[dict], end: str):
    """The end's condition as stated, or, where nothing was stated, its cut."""
    if cond and cond != "UNKNOWN":
        return cond
    c = next((x for x in cuts if x["end"] == end), None)
    if not c:
        return cond
    return "SQUARE" if c["kind"] == "square" else f"BEVEL {c['angle']}°"


def feature_rows(p: dict) -> list[dict]:
    """The features of one part as flat rows, for the CSV."""
    rows = []
    for h in p["holes"]:
        det = f"slot {h['dia']} x {h['slot']}" if h["kind"] == "SLOT" else f"{(h['kind'] or 'ROUND').lower()} hole"
        rows.append({"feature": "hole", "id": h["id"], "detail": det, "face": h["face"],
                     "x_mm": h["x"], "y_mm": h["y"], "size_mm": h["dia"], "status": h["status"]})
    for c in p["contours"]:
        rows.append({"feature": "contour" if c["outer"] else "cut-out", "id": c["id"],
                     "detail": " ".join(f"({x},{y})" for x, y in c["points"]),
                     "size_mm": "x".join(str(v) for v in c["size"] or []), "status": c["status"]})
    if p.get("ends"):
        rows.append({"feature": "ends", "detail": p["ends"]["text"], "size_mm": p["ends"]["cuts"]})
    for e in p["end_cuts"]:
        rows.append({"feature": "end cut", "id": e["end"],
                     "detail": f"{e['kind']} {e['angle']} deg" + (f" in the {e['plane']}" if e["plane"] else ""),
                     "size_mm": e["offset"] or ""})
    for c in p["copes"]:
        rows.append({"feature": "cope", "id": c["end"], "detail": f"{c['flange']} flange",
                     "size_mm": f"{c['length']}x{c['depth']}" + (f" R{c['radius']}" if c["radius"] else "")})
    for n in p["notches"]:
        rows.append({"feature": "notch", "id": n["edge"], "face": n["face"], "x_mm": n["start"],
                     "size_mm": f"{n['length']}x{n['depth']}" + (f" R{n['radius']}" if n["radius"] else "")})
    for c in p["corner_cuts"]:
        rows.append({"feature": "corner cut", "id": f"{c['end']} {c['corner']}",
                     "detail": (c["kind"] or "").lower(),
                     "size_mm": f"{c['along']}x{c['across']}" + (f" R{c['radius']}" if c["radius"] else "")})
    for b in p["bends"]:
        rows.append({"feature": "bend", "id": b["id"], "x_mm": b["at"],
                     "detail": f"{b['angle']} deg {(b['direction'] or '').lower()}",
                     "size_mm": f"R{b['radius']}" if b["radius"] else ""})
    for w in p["welds"]:
        rows.append({"feature": "assembly weld", "detail": " ".join(x for x in (w["what"], w["size"]) if x),
                     "size_mm": w["mm"]})
    return rows


# -- steel from the catalogue -----------------------------------------------------------

def _catalogue_steel(priced: list[dict], rows: list[dict], catalogue) -> tuple[int, list[str]]:
    """Re-cost each part's steel from the catalogue where it holds the section
    and grade. The quantity stays in tonnes so the steel line still adds up;
    the rule says how it was priced (per tonne or per metre, which length)."""
    parts = {}
    for r in rows:
        if r.get("line") == "PART":
            parts.setdefault((r.get("drawing"), r.get("assembly"), r.get("mark")), r)
    n, long = 0, []
    for p in priced:
        if p.get("item") != "steel" or p.get("line") != "PART":
            continue
        row = parts.get((p.get("drawing"), p.get("assembly"), p.get("mark")))
        if not row:
            continue
        got = catalogue.price_steel(row)
        if not got:
            continue
        tonnes = float(p["quantity"]) if p.get("quantity") not in ("", None) else None
        p["cost"] = got["cost"]
        p["rule"] = got["rule"]
        p["rate"] = round(got["cost"] / tonnes, 4) if tonnes else got["rate"]
        if p.get("status") == "UNPRICED" and tonnes is not None:
            p["status"] = "PRICED"
        if got["long"]:
            long.append(f"{row.get('drawing')}/{row.get('mark')}")
        n += 1
    return n, long


def _write_priced(priced, summ, out: Path, pricing) -> None:
    for path, cols, data in ((out / "job_Priced.csv", pricing.COLUMNS, priced),
                             (out / "job_Price_Summary.csv", pricing.SUMMARY_COLUMNS, summ)):
        with path.open("w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=cols, delimiter=";")
            w.writeheader()
            w.writerows({c: r.get(c, "") for c in cols} for r in data)


# -- the job itself -------------------------------------------------------------------

def read_job(src: Path, out: Path) -> list[dict]:
    """Convert everything loaded and gather one bill, as read: out/bill_as_read.csv.
    Returns what happened to each file."""
    import sys
    sys.path.insert(0, str(ROOT))
    from src import bill_of_work
    from src.cli import convert
    from src.model_convert import convert_model

    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    files = sorted(p for p in src.iterdir() if p.is_file())
    runs = []
    rows: list[dict] = []

    def one(label, fn, file=None, sheet=None):
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                bill = fn()
            got = bill_of_work.read(bill)
            rows.extend(got)
            parts = [r for r in got if r["line"] == "PART"]
            runs.append({"source": label, "ok": True, "parts": len(parts),
                         "pieces": sum(int(float(r["qty_total"] or 0)) for r in parts),
                         "file": file or label, "sheet": sheet,
                         "drawings": sorted({r["drawing"] for r in got if r.get("drawing")}),
                         "bill": str(bill)})
        except Exception as exc:                          # noqa: BLE001
            runs.append({"source": label, "ok": False, "error": f"{type(exc).__name__}: {exc}"[:300],
                         "file": file or label, "sheet": sheet})

    from src.pdf_pages import split
    for pdf in (p for p in files if p.suffix.lower() == ".pdf"):
        try:
            sheets = split(pdf, out / "_work" / "sheets")
        except Exception as exc:                          # noqa: BLE001
            runs.append({"source": pdf.name, "ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]})
            continue
        for sheet in sheets:          # a combined PDF: every sheet read as its own drawing
            label = pdf.name if len(sheets) == 1 else f"{pdf.name}, sheet {sheets.index(sheet) + 1} of {len(sheets)}"
            one(label, lambda s=sheet: Path(convert(s, out / s.stem)["outputs"]["Bill of work"]),
                file=pdf.name, sheet=sheet.stem)
    nc1 = [p for p in files if p.suffix.lower() in (".nc1", ".nc")]
    if nc1:
        folder = out / "_work" / "NC1"           # its name labels the parts
        folder.mkdir(parents=True)
        for p in nc1:
            shutil.copyfile(p, folder / (p.stem + ".nc1"))
        one(f"{len(nc1)} NC1 file(s)",
            lambda: Path(convert_model(folder, out / "NC1")["outputs"]["Bill of work"]))
    cad = [p for p in files if p.suffix.lower() in (".dxf", ".dwg")]
    if cad:
        from src.dxf_reader import DxfError, classify, render_pdf
        sheets, profs = [], []
        for p in cad:
            try:
                (sheets if classify(p) == "DRAWING" else profs).append(p)
            except DxfError as exc:
                runs.append({"source": p.name, "ok": False, "error": str(exc)[:300]})
        for p in sheets:              # drawing sheets: drawn to PDF, read as drawings
            one(p.name, lambda p=p: Path(convert(
                render_pdf(p, out / "_work" / "sheets" / f"{p.stem}.pdf"),
                out / p.stem)["outputs"]["Bill of work"]), file=p.name, sheet=p.stem)
        if profs:                     # cut profiles: read as parts, all together
            folder = out / "_work" / "DXF"
            folder.mkdir(parents=True)
            for p in profs:
                shutil.copyfile(p, folder / p.name)
            one(f"{len(profs)} DXF profile file(s)",
                lambda: Path(convert_model(folder, out / "DXF")["outputs"]["Bill of work"]))
    for ifc in (p for p in files if p.suffix.lower() == ".ifc"):
        one(ifc.name, lambda ifc=ifc: Path(convert_model(ifc, out / ifc.stem)["outputs"]["Bill of work"]))

    if not rows:
        raise QuoteError("Nothing could be read from the files: "
                         + "; ".join(r.get("error", "") for r in runs if not r["ok"]))
    bill_of_work.write(rows, out / "bill_as_read.csv")
    return runs


def price_job(out: Path, rates_path: Path, adj: dict, terms: dict | None,
              runs: list[dict], fx: dict | None = None, catalogue=None,
              material_items=("steel", "bought_in"), material: dict | None = None) -> dict:
    """Lay the operator's adjustments over the bill as read, price it, apply
    markup and discount. Writes the adjusted bill and the priced lines."""
    import sys
    sys.path.insert(0, str(ROOT))
    from src import bill_of_work, pricing
    from . import bom, commercial

    base = bill_of_work.read(out / "bill_as_read.csv")
    shown, stats = bom.apply(base, adj)
    rows = bom.priceable(shown)
    bill_of_work.write(rows, out / "bill_of_work.csv")
    bill_of_work.write_summary(rows, out / "bill_of_work_summary.csv")
    rates = pricing.load(rates_path)
    priced = pricing.price(rows, rates)
    from_cat, too_long = (_catalogue_steel(priced, rows, catalogue) if catalogue is not None
                          else (0, []))
    # Material: a flat rate (above), or the bars the quote's nest buys.
    from . import quote_nest
    material = material or {}
    fp = quote_nest.fingerprint(rows)
    mode = material.get("mode") or "flat"
    nest, rem_lines, mat_notes = material.get("nest"), [], []
    nested = mode == "nested" and catalogue is not None and bool(nest) and nest.get("fingerprint") == fp
    if nested:
        rem_lines, mat_notes = quote_nest.price_nest(priced, rows, catalogue, nest,
                                                     float(material.get("remnant_percent", 100)))
    elif mode == "nested":
        mat_notes.append("Material is set to be priced from the nest, but the quote "
                         + ("has changed since it was nested" if nest else "is not nested yet")
                         + "; steel is at the flat rate until it is nested")
    summ = pricing.summary(priced, rates)
    if rem_lines:
        rl = quote_nest.summary_line(rem_lines)
        summ.insert(len(summ) - 1, rl)
        summ[-1]["cost"] = round(summ[-1]["cost"] + rl["cost"], 2)
    _write_priced(priced + rem_lines, summ, out, pricing)
    terms = terms or commercial.defaults(rates)
    base = rates.get("currency", "")
    want = (terms.get("currency") or base) if terms else base
    rate, as_of = 1.0, None
    if want != base:
        hit = (fx or {}).get(want)
        if not hit:
            raise QuoteError(f"No conversion rate held for {want}; add it under Currencies.")
        rate, as_of = float(hit["rate"]), hit.get("as_of")
    # Everything is worked in the quote's currency, so a discount of 50 is 50.
    build = commercial.apply([{**i, "cost": float(i.get("cost") or 0) * rate}
                              for i in summ[:-1]], terms)
    base_total = round(build["total"] / rate, 2)

    parts = [r for r in rows if r["line"] == "PART"]
    steel_kg = sum(float(r["kg_total"]) for r in parts if r["kg_total"] not in ("", None))
    excl: dict[tuple, dict] = {}
    for p in priced:
        if p["status"] == "UNPRICED":
            k = (p["item"], p["rule"])
            e = excl.setdefault(k, {"item": p["item"], "reason": p["rule"], "lines": 0,
                                    "examples": []})
            e["lines"] += 1
            if len(e["examples"]) < 3 and p["mark"]:
                e["examples"].append(f"{p['drawing']}/{p['mark']}")
    attention = []
    no_grade = sum(1 for r in parts if r["grade"] in ("", "NOT_STATED"))
    if no_grade:
        attention.append(f"{no_grade} part line(s) have no material grade on the drawing")
    seen = sum(int(float(r["holes_total"] or 0)) for r in rows if r["line"] == "HOLES_SEEN")
    if seen:
        attention.append(f"{seen} hole outline(s) on assembly views are not assigned to parts")
    joints = sum(int(float(r["weld_joints_unmeasured"] or 0)) for r in rows if r["line"] == "WELD")
    if joints:
        attention.append(f"{joints} weld joint(s) run full length with no printed length - "
                         "priced per joint")
    failed = [r for r in runs if not r["ok"]]
    if failed:
        attention.append(f"{len(failed)} file(s) could not be read")
    if stats["no_longer_found"]:
        attention.append(f"{stats['no_longer_found']} earlier adjustment(s) refer to lines no "
                         "longer in the files and were not applied")
    attention.extend(mat_notes)
    if too_long and not nested:
        attention.append(f"{len(too_long)} part line(s) are longer than any stock length held "
                         f"(e.g. {', '.join(too_long[:3])}); priced without a length premium")
    example = rates_path.read_bytes() == EXAMPLE_RATES.read_bytes() if EXAMPLE_RATES.exists() else False
    mat = set(material_items) | ({"remnant"} if "steel" in material_items else set())
    m_cost = sum(float(i.get("cost") or 0) for i in build["lines"] if i["item"] in mat)
    m_sell = sum(float(i.get("sell") or 0) for i in build["lines"] if i["item"] in mat)
    all_cost = sum(float(i.get("cost") or 0) for i in build["lines"])
    all_sell = sum(float(i.get("sell") or 0) for i in build["lines"])
    split = {"material_items": sorted(mat),
             "material_cost": round(m_cost, 2), "processing_cost": round(all_cost - m_cost, 2),
             "material_sell": round(m_sell, 2), "processing_sell": round(all_sell - m_sell, 2),
             "material_percent_of_cost": round(100 * m_cost / all_cost, 1) if all_cost else None,
             "processing_percent_of_cost": round(100 * (all_cost - m_cost) / all_cost, 1) if all_cost else None,
             "steel_lines_from_catalogue": from_cat}
    return {
        "currency": want,
        "base_currency": base,
        "fx": {"rate": rate, "as_of": as_of, "base_total": base_total} if want != base else None,
        "total": build["total"],
        "items": build["lines"],
        "commercial": {k: v for k, v in build.items() if k != "lines"},
        "terms": terms,
        "adjustments": stats,
        "exclusions": list(excl.values()),
        "attention": attention,
        "runs": runs,
        "steel_t": round(steel_kg / 1000, 3),
        "pieces": sum(int(float(r["qty_total"] or 0)) for r in parts),
        "part_lines": len(parts),
        "rates_file": str(rates_path),
        "rates_are_example": example,
        "split": split,
        "material": {"mode": mode, "nested": nested, "fingerprint": fp,
                     "stale": mode == "nested" and not nested,
                     "remnant_percent": float(material.get("remnant_percent", 100)),
                     "remnant_t": round(sum(float(r["quantity"]) for r in rem_lines), 3),
                     "remnant_cost": round(sum(float(r["cost"]) for r in rem_lines), 2)},
        "priced_at": now(),
    }
