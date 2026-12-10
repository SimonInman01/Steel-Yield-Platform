"""Steel Yield Quotes: the register's rules and the app's interface.

Load files, price, approve, send - and every way the operator can be
stopped along it, with the message they see. The interface tests talk to a
real server on a spare port, as the page does.
"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from quoting.register import QuoteError, Register

ROOT = Path(__file__).resolve().parent.parent

BEAM_NC1 = (ROOT / "tests" / "test_model_readers.py").read_text().split('BEAM = """')[1].split('"""')[0]


@pytest.fixture
def reg(tmp_path):
    return Register(tmp_path / "quotes")


def _priced(reg, customer="Acme Steel"):
    q = reg.create(customer, "Sam")
    reg.add_file(q["number"], "B1.nc1", BEAM_NC1.encode())
    return reg.process(q["number"], wait=True)


def test_numbers_are_sequential_and_never_reused(reg):
    a = reg.create("Acme Steel", "Sam")
    b = reg.create("Bolt & Co", "Sam")
    assert (a["number"], b["number"]) == ("Q00001", "Q00002")
    import shutil
    shutil.rmtree(b["folder"])
    assert reg.create("Corus", "Sam")["number"] == "Q00003"
    assert Path(a["folder"]).name == "Q00001 - Acme Steel"


def test_a_quote_needs_a_customer_and_an_operator(reg):
    with pytest.raises(QuoteError, match="customer"):
        reg.create("  ", "Sam")
    with pytest.raises(QuoteError, match="your name"):
        reg.create("Acme", "")


def test_files_are_checked_by_what_they_are(reg):
    n = reg.create("Acme", "Sam")["number"]
    with pytest.raises(QuoteError, match="ODA"):
        reg.add_file(n, "plan.dwg", b"AC1032")
    with pytest.raises(QuoteError, match="not a PDF inside"):
        reg.add_file(n, "x.pdf", b"hello")
    with pytest.raises(QuoteError, match="not an IFC"):
        reg.add_file(n, "x.ifc", b"%PDF-1.7")
    with pytest.raises(QuoteError, match="not a drawing"):
        reg.add_file(n, "notes.docx", b"PK")
    q = reg.add_file(n, "../../evil.nc1", BEAM_NC1.encode())
    assert q["files"] == ["evil.nc1"]
    assert (Path(q["folder"]) / "in" / "evil.nc1").is_file()


def test_a_zip_is_unpacked_flat_and_keeps_only_what_can_be_read(reg, tmp_path):
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("job/B1.nc1", BEAM_NC1)
        z.writestr("../../escape/B2.nc1", BEAM_NC1)
        z.writestr("__MACOSX/._B1.nc1", "x")
        z.writestr("readme.txt", "x")
    n = reg.create("Acme", "Sam")["number"]
    q = reg.add_file(n, "job.zip", buf.getvalue())
    assert q["files"] == ["B1.nc1", "B2.nc1"]
    assert not (tmp_path / "escape").exists()


def test_price_approve_send(reg):
    q = _priced(reg)
    assert q["status"] == "READY", q.get("error")
    r = q["result"]
    assert r["total"] > 0 and r["pieces"] == 3 and r["rates_are_example"]
    n = q["number"]
    with pytest.raises(QuoteError, match="Approve the quote before sending"):
        reg.send(n, "Sam", None)
    if r["exclusions"]:
        with pytest.raises(QuoteError, match="could not be priced"):
            reg.approve(n, "Sam")
    q = reg.approve(n, "Sam", accept_exclusions=True)
    assert q["status"] == "APPROVED" and q["approved_by"] == "Sam" and q["date_quoted"]
    with pytest.raises(QuoteError, match="fixed"):
        reg.add_file(n, "B2.nc1", BEAM_NC1.encode())
    with pytest.raises(QuoteError, match="not an email"):
        reg.send(n, "Sam", "nope")
    q = reg.send(n, "Sam", "buyer@example.com")
    assert q["status"] == "SENT" and q["email"] == "buyer@example.com"
    doc = (Path(q["folder"]) / f"{n} Quote.html").read_text()
    assert "Quotation Q00001" in doc and "Acme Steel" in doc and "Steel Yield" in doc
    last = [h["what"] for h in q["history"]][-2:]
    assert last[0].startswith("approved") and last[1] == "sent to buyer@example.com"


def test_the_quote_document_escapes_what_the_operator_typed(reg):
    q = _priced(reg, customer="<script>alert(1)</script> Ltd")
    reg.approve(q["number"], "Sam", accept_exclusions=True)
    doc = reg.document(q["number"])
    assert "<script>alert" not in doc and "&lt;script&gt;" in doc


def test_a_failed_job_says_why_and_can_be_run_again(reg):
    n = reg.create("Acme", "Sam")["number"]
    reg.add_file(n, "bad.nc1", b"not an nc1 at all")
    q = reg.process(n, wait=True)
    assert q["status"] in ("FAILED", "READY")
    if q["status"] == "FAILED":
        assert q["error"]
        reg.add_file(n, "B1.nc1", BEAM_NC1.encode())
        assert reg.process(n, wait=True)["status"] == "READY"


# -- the interface, over HTTP ----------------------------------------------------------

@pytest.fixture
def app(tmp_path):
    from quoting.server import serve
    srv, port, _reg = serve(tmp_path / "quotes", 18780)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{port}"
    srv.shutdown()


def _call(url, data=None, raw=False, ctype="application/json"):
    body = data if raw else (json.dumps(data).encode() if data is not None else None)
    req = urllib.request.Request(url, data=body, method="POST" if body is not None else "GET",
                                 headers={"Content-Type": ctype})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_the_page_and_its_config(app):
    code, page = _call(app + "/")
    assert code == 200 and b"Steel Yield" in page and b"Quotes" in page
    code, cfg = _call(app + "/api/config")
    cfg = json.loads(cfg)
    assert ".dwg" in cfg["disabled"] and ".pdf" in cfg["accept"]


def test_the_whole_flow_over_http(app):
    code, q = _call(app + "/api/quotes", {"customer": "Acme Steel", "operator": "Sam"})
    n = json.loads(q)["number"]
    code, err = _call(app + f"/api/quotes/{n}/price", {})
    assert code == 400 and b"Load at least one file" in err
    code, err = _call(app + f"/api/quotes/{n}/files?name=plan.dwg", b"AC1032", raw=True)
    assert code == 400 and b"ODA" in err
    code, _ = _call(app + f"/api/quotes/{n}/files?name=B1.nc1", BEAM_NC1.encode(), raw=True)
    assert code == 200
    _call(app + f"/api/quotes/{n}/price", {})
    import time
    for _ in range(120):
        status = json.loads(_call(app + f"/api/quotes/{n}")[1])["status"]
        if status != "PROCESSING":
            break
        time.sleep(0.25)
    assert status == "READY"
    code, doc = _call(app + f"/quotes/{n}/quote.html")
    assert code == 400 and b"approved" in doc
    code, _ = _call(app + f"/api/quotes/{n}/approve", {"operator": "Sam", "accept_exclusions": True})
    assert code == 200
    code, doc = _call(app + f"/quotes/{n}/quote.html")
    assert code == 200 and b"Quotation " + n.encode() in doc
    code, csv = _call(app + f"/quotes/{n}/files/job_Price_Summary.csv")
    assert code == 200 and b"TOTAL" in csv
    code, _ = _call(app + f"/quotes/{n}/files/..%2F..%2Fquote.json")
    assert code in (400, 404)
    code, q = _call(app + f"/api/quotes/{n}/send", {"operator": "Sam", "email": "buyer@example.com"})
    assert code == 200 and json.loads(q)["status"] == "SENT"
    listing = json.loads(_call(app + "/api/quotes")[1])
    assert listing[0]["number"] == n and listing[0]["status"] == "SENT" and listing[0]["total"] > 0
