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
ACCEPT = {".pdf", ".nc1", ".nc", ".ifc", ".zip"}
#: Formats shown but switched off, and why. DWG needs the ODA converter,
#: which needs a licence; until there is one a DWG is refused, not guessed at.
DISABLED = {".dwg": "DWG needs the ODA File Converter licence, which is not set up yet. "
                    "Load the drawing as a PDF instead."}
SAFE = re.compile(r"[^A-Za-z0-9 ._()&\-]+")
MAX_FILES = 5000
STATES = ("DRAFT", "PROCESSING", "READY", "FAILED", "APPROVED", "SENT")


def now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class QuoteError(ValueError):
    """Something the operator asked for that cannot be done, in words they can act on."""


class Register:
    def __init__(self, home: Path, prefix: str = "Q", digits: int = 5):
        self.home = Path(home).expanduser().resolve()
        self.home.mkdir(parents=True, exist_ok=True)
        self.prefix, self.digits = prefix, digits
        self._lock = threading.RLock()
        self.rates_path = self.home / "rates.yaml"
        if not self.rates_path.exists() and EXAMPLE_RATES.exists():
            shutil.copyfile(EXAMPLE_RATES, self.rates_path)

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
        if not operator:
            raise QuoteError("Enter your name as the operator.")
        with self._lock:
            number = self._next_number()
            folder = self.home / f"{number} - {SAFE.sub('', customer)[:60].strip() or 'Customer'}"
            (folder / "in").mkdir(parents=True)
            (folder / "out").mkdir()
            q = {"number": number, "customer": customer, "operator": operator,
                 "created": now(), "status": "DRAFT", "files": [],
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
                                                   "status", "date_quoted")}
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
            if ext in DISABLED:
                raise QuoteError(f"{name}: {DISABLED[ext]}")
            if ext not in ACCEPT:
                raise QuoteError(f"{name or 'That file'} is not a drawing (PDF), NC1, IFC "
                                 "or a zip of them.")
            if not data:
                raise QuoteError(f"{name} is empty.")
            if ext == ".pdf" and not data.startswith(b"%PDF"):
                raise QuoteError(f"{name} is not a PDF inside.")
            if ext == ".ifc" and b"ISO-10303-21" not in data[:200]:
                raise QuoteError(f"{name} is not an IFC file inside.")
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
            result = run_job(folder / "in", folder / "out", self.rates_path)
            with self._lock:
                q = self._load(folder)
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
            from .document import render
            (folder / f"{q['number']} Quote.html").write_text(render(q), encoding="utf-8")
            first = q["status"] == "APPROVED"
            q["status"], q["email"] = "SENT", email
            q["sent_at"] = q.get("sent_at") or now()
            self._log(q, ("sent" if first else "sent again") + (f" to {email}" if email else ""),
                      (operator or "").strip() or q["approved_by"])
            self._save(folder, q)
            return self._public(folder, q)

    def document(self, number: str) -> str:
        from .document import render
        q = self.get(number)
        if q["status"] not in ("APPROVED", "SENT"):
            raise QuoteError("The quote document is made once the quote is approved.")
        return render(q)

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


# -- the job itself -------------------------------------------------------------------

def run_job(src: Path, out: Path, rates_path: Path) -> dict:
    """Convert everything loaded, gather one bill of work, price it."""
    import sys
    sys.path.insert(0, str(ROOT))
    from src import bill_of_work, pricing
    from src.cli import convert
    from src.model_convert import convert_model

    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    files = sorted(p for p in src.iterdir() if p.is_file())
    runs = []
    rows: list[dict] = []

    def one(label, fn):
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                bill = fn()
            got = bill_of_work.read(bill)
            rows.extend(got)
            parts = [r for r in got if r["line"] == "PART"]
            runs.append({"source": label, "ok": True, "parts": len(parts),
                         "pieces": sum(int(float(r["qty_total"] or 0)) for r in parts)})
        except Exception as exc:                          # noqa: BLE001
            runs.append({"source": label, "ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]})

    for pdf in (p for p in files if p.suffix.lower() == ".pdf"):
        one(pdf.name, lambda pdf=pdf: Path(convert(pdf, out / pdf.stem)["outputs"]["Bill of work"]))
    nc1 = [p for p in files if p.suffix.lower() in (".nc1", ".nc")]
    if nc1:
        folder = out / "_work" / "NC1"           # its name labels the parts
        folder.mkdir(parents=True)
        for p in nc1:
            shutil.copyfile(p, folder / (p.stem + ".nc1"))
        one(f"{len(nc1)} NC1 file(s)",
            lambda: Path(convert_model(folder, out / "NC1")["outputs"]["Bill of work"]))
    for ifc in (p for p in files if p.suffix.lower() == ".ifc"):
        one(ifc.name, lambda ifc=ifc: Path(convert_model(ifc, out / ifc.stem)["outputs"]["Bill of work"]))

    if not rows:
        raise QuoteError("Nothing could be read from the files: "
                         + "; ".join(r.get("error", "") for r in runs if not r["ok"]))
    bill_of_work.write(rows, out / "bill_of_work.csv")
    bill_of_work.write_summary(rows, out / "bill_of_work_summary.csv")
    rates = pricing.load(rates_path)
    priced = pricing.price(rows, rates)
    summ = pricing.summary(priced, rates)
    pricing.write(rows, rates, out, "job")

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
    example = rates_path.read_bytes() == EXAMPLE_RATES.read_bytes() if EXAMPLE_RATES.exists() else False
    return {
        "currency": rates.get("currency", ""),
        "total": summ[-1]["cost"],
        "items": [s for s in summ[:-1]],
        "exclusions": list(excl.values()),
        "attention": attention,
        "runs": runs,
        "steel_t": round(steel_kg / 1000, 3),
        "pieces": sum(int(float(r["qty_total"] or 0)) for r in parts),
        "part_lines": len(parts),
        "rates_file": str(rates_path),
        "rates_are_example": example,
        "priced_at": now(),
    }
