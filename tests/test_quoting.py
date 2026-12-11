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


def test_files_are_checked_by_what_they_are(reg, monkeypatch):
    n = reg.create("Acme", "Sam")["number"]
    from src import dxf_reader
    monkeypatch.setattr(dxf_reader, "dwg2dxf_path", lambda: None)
    with pytest.raises(QuoteError, match="dwg2dxf"):
        reg.add_file(n, "plan.dwg", b"AC1032")
    monkeypatch.setattr(dxf_reader, "dwg2dxf_path", lambda: "/usr/bin/dwg2dxf")
    with pytest.raises(QuoteError, match="not a DWG"):
        reg.add_file(n, "plan.dwg", b"%PDF")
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
    import http.cookiejar
    global _OPENER
    srv, port, _reg = serve(tmp_path / "quotes", 18780, https=False)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    _OPENER = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    url = f"http://127.0.0.1:{port}"
    code, _ = _call(url + "/api/auth/setup", {"username": "sam", "name": "Sam", "password": "a long test password"})
    assert code == 200
    yield url
    srv.shutdown()


_OPENER = urllib.request.build_opener()


def _call(url, data=None, raw=False, ctype="application/json"):
    body = data if raw else (json.dumps(data).encode() if data is not None else None)
    req = urllib.request.Request(url, data=body, method="POST" if body is not None else "GET",
                                 headers={"Content-Type": ctype, "X-SY": "1"})
    try:
        with _OPENER.open(req, timeout=60) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_the_page_and_its_config(app, monkeypatch):
    from src import dxf_reader
    monkeypatch.setattr(dxf_reader, "dwg2dxf_path", lambda: None)
    code, page = _call(app + "/")
    assert code == 200 and b"Steel Yield" in page and b"Quotes" in page
    code, cfg = _call(app + "/api/config")
    cfg = json.loads(cfg)
    assert ".dwg" in cfg["disabled"] and ".pdf" in cfg["accept"]


def test_the_whole_flow_over_http(app, monkeypatch):
    from src import dxf_reader
    monkeypatch.setattr(dxf_reader, "dwg2dxf_path", lambda: None)
    code, q = _call(app + "/api/quotes", {"customer": "Acme Steel", "operator": "Sam"})
    n = json.loads(q)["number"]
    code, err = _call(app + f"/api/quotes/{n}/price", {})
    assert code == 400 and b"Load at least one file" in err
    code, err = _call(app + f"/api/quotes/{n}/files?name=plan.dwg", b"AC1032", raw=True)
    assert code == 400 and b"dwg2dxf" in err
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
    assert code == 200 and b"not yet approved" in doc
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


# -- branding, the bill, profit and discount --------------------------------------------

def test_the_quote_carries_the_fabricators_brand_and_steel_yield_small(reg):
    with pytest.raises(QuoteError, match="RRGGBB"):
        reg.set_branding({"company": "Acme Fabrication", "colour": "blue"})
    reg.set_branding({"company": "Acme Fabrication", "colour": "#0b4f8a",
                      "address": "1 Mill Lane\nSteeltown", "vat_number": "GB1"})
    with pytest.raises(QuoteError, match="not a PNG"):
        reg.set_logo("logo.png", b"hello")
    reg.set_logo("logo.svg", b'<svg xmlns="http://www.w3.org/2000/svg"></svg>')
    q = _priced(reg)
    reg.approve(q["number"], "Sam", accept_exclusions=True)
    reg.set_branding({"company": "Renamed Ltd"})          # after approval: not on this quote
    doc = reg.document(q["number"])
    assert "Acme Fabrication" in doc and "Renamed" not in doc
    assert "data:image/svg+xml;base64," in doc and "#0b4f8a" in doc and "VAT no. GB1" in doc
    assert "Prepared with Steel Yield" in doc


def test_markup_and_discount(reg):
    q = _priced(reg)
    n, r = q["number"], q["result"]
    c = r["commercial"]
    assert c["subtotal"] == pytest.approx(round(c["cost"] * 1.15, 2), abs=0.05)
    first = r["items"][0]["item"]
    with pytest.raises(QuoteError, match="your name"):
        reg.set_terms(n, "", {"markup_percent": 20})
    with pytest.raises(QuoteError, match="between 0 and 100"):
        reg.set_terms(n, "Sam", {"markup_percent": 20, "discount": {"type": "percent", "value": 120}})
    q = reg.set_terms(n, "Sam", {"markup_percent": 20, "item_markup": {first: 50},
                                 "discount": {"type": "amount", "value": 10, "reason": "Loyalty"}})
    c, items = q["result"]["commercial"], q["result"]["items"]
    want = sum(round(i["cost"] * (1.5 if i["item"] == first else 1.2), 2) for i in items)
    assert c["subtotal"] == pytest.approx(want, abs=0.02)
    assert c["discount"] == 10 and c["total"] == pytest.approx(c["subtotal"] - 10)
    assert c["profit"] == pytest.approx(c["total"] - c["cost"])
    assert q["result"]["total"] == c["total"]
    assert any("discount 10" in h["what"] and h["by"] == "Sam" for h in q["history"])
    reg.approve(n, "Sam", accept_exclusions=True)
    doc = reg.document(n)
    assert "Discount - Loyalty" in doc and "Subtotal" in doc
    with pytest.raises(QuoteError, match="fixed"):
        reg.set_terms(n, "Sam", {"markup_percent": 0})


def test_the_bill_can_be_adjusted_and_keeps_its_adjustments(reg):
    q = _priced(reg)
    n = q["number"]
    bill = reg.bom(n)
    part = next(r for r in bill["rows"] if r["line"] == "PART")
    before = q["result"]["total"]
    qty = float(part["qty_total"])
    with pytest.raises(QuoteError, match="0 or more"):
        reg.adjust_bom(n, "Sam", {"set": {part["_id"]: {"qty_total": "-1"}}})
    q = reg.adjust_bom(n, "Sam", {"set": {part["_id"]: {"qty_total": str(qty * 2)}}})
    row = next(r for r in reg.bom(n)["rows"] if r["_id"] == part["_id"])
    assert row["_changed"] and float(row["kg_total"]) == pytest.approx(float(part["kg_total"]) * 2, rel=1e-3)
    assert q["result"]["total"] > before
    q = reg.adjust_bom(n, "Sam", {"add": {"kind": "BOUGHT_IN", "description": "M20 bolt sets",
                                         "qty_total": "40"}})
    assert q["result"]["adjustments"]["added"] == 1
    with pytest.raises(QuoteError, match="weight"):
        reg.adjust_bom(n, "Sam", {"add": {"kind": "PART", "description": "Cleat", "qty_total": "2"}})
    q = reg.adjust_bom(n, "Sam", {"remove": [part["_id"]]})
    assert q["result"]["adjustments"]["removed"] == 1
    # reading the files again keeps every adjustment
    q = reg.process(n, wait=True)
    assert q["result"]["adjustments"] == {"edited": 1, "removed": 1, "added": 1, "no_longer_found": 0}
    q = reg.adjust_bom(n, "Sam", {"restore": [part["_id"]], "reset": [part["_id"]]})
    q = reg.adjust_bom(n, "Sam", {"reset_all": True})
    assert q["result"]["adjustments"]["added"] == 0 and q["result"]["total"] == pytest.approx(before)
    assert sum(h["what"].startswith("bill:") for h in q["history"]) >= 5


# -- notes and currency ------------------------------------------------------------------

def test_notes_at_quote_and_line_level(reg):
    q = _priced(reg)
    n = q["number"]
    item = next(i["item"] for i in q["result"]["items"] if i["sell"] > 0)
    with pytest.raises(QuoteError, match="your name"):
        reg.set_notes(n, "", {"customer": "x"})
    q = reg.set_notes(n, "Sam", {"customer": "Delivery in two loads.\nGalvanising by others.",
                                 "internal": "Margin is thin - ask Jo",
                                 "items": {item: "To C3, 120 micron", "nothing": ""}})
    assert q["notes"]["items"] == {item: "To C3, 120 micron"}
    part = next(r for r in reg.bom(n)["rows"] if r["line"] == "PART")
    before = q["result"]["total"]
    q = reg.adjust_bom(n, "Sam", {"set": {part["_id"]: {"note": "check stock"}}})
    assert q["result"]["total"] == before                 # a note is not priced
    assert next(r for r in reg.bom(n)["rows"] if r["_id"] == part["_id"])["note"] == "check stock"
    reg.approve(n, "Sam", accept_exclusions=True)
    doc = reg.document(n)
    assert "Delivery in two loads.<br>Galvanising by others." in doc and "To C3, 120 micron" in doc
    assert "Margin is thin" not in doc and "check stock" not in doc
    with pytest.raises(QuoteError, match="fixed"):
        reg.set_notes(n, "Sam", {"customer": "late"})


def test_a_quote_in_another_currency(reg):
    with pytest.raises(QuoteError, match="three-letter"):
        reg.set_currency("EURO", 1.17, "Sam")
    with pytest.raises(QuoteError, match="more than 0"):
        reg.set_currency("EUR", 0, "Sam")
    with pytest.raises(QuoteError, match="rates are in"):
        reg.set_currency("GBP", 1, "Sam")
    reg.set_currency("eur", 1.17, "Sam")
    assert reg.currencies() ["rates"]["EUR"]["rate"] == 1.17
    q = _priced(reg)
    n, base = q["number"], q["result"]["total"]
    with pytest.raises(QuoteError, match="No conversion rate held for JPY"):
        reg.set_terms(n, "Sam", {"markup_percent": 15, "currency": "JPY"})
    q = reg.set_terms(n, "Sam", {"markup_percent": 15, "currency": "EUR",
                                 "discount": {"type": "amount", "value": 50, "reason": "Offer"}})
    r = q["result"]
    assert r["currency"] == "EUR" and r["base_currency"] == "GBP" and r["fx"]["rate"] == 1.17
    assert r["commercial"]["discount"] == 50                 # exactly, in euros
    assert r["total"] == pytest.approx(base * 1.17 - 50, abs=0.1)
    reg.approve(n, "Sam", accept_exclusions=True)
    reg.set_currency("EUR", 2.0, "Sam")                      # later change: quote keeps its rate
    assert reg.get(n)["result"]["fx"]["rate"] == 1.17
    doc = reg.document(n)
    assert "€" in doc and "All prices in EUR" in doc


def test_a_combined_pdf_is_quoted_sheet_by_sheet_with_details(reg, tmp_path):
    import pymupdf
    src = Path(__file__).resolve().parent
    import os
    roots = [src.parent / "drawings", Path(os.environ.get("MERK_SAMPLES", "/nonexistent"))]
    one = next((p for r in roots if r.exists() for p in sorted(r.rglob("*.pdf"))), None)
    if one is None:
        pytest.skip("no sample drawing PDF")
    doc = pymupdf.open()
    for _ in range(2):
        doc.insert_pdf(pymupdf.open(one))
    q = reg.create("Acme", "Sam")
    reg.add_file(q["number"], "set.pdf", doc.tobytes())
    q = reg.process(q["number"], wait=True)
    runs = q["result"]["runs"]
    assert [r["source"] for r in runs] == ["set.pdf, sheet 1 of 2", "set.pdf, sheet 2 of 2"]
    details = reg.details(q["number"])
    assert len(details) == 2 and all(d["has_sheet"] for d in details)
    assert reg.view_png(q["number"], 0, "sheet", dpi=30).startswith(b"\x89PNG")
    with pytest.raises(QuoteError):
        reg.view_png(q["number"], 5, "sheet")


def test_details_carry_the_bom_of_each_file(reg):
    q = _priced(reg)
    (d,) = reg.details(q["number"])
    assert d["ok"] and d["bom"] and all(r["drawing"] == d["bom"][0]["drawing"] for r in d["bom"])
    assert d["summary"].get("parts") == 1


def test_each_part_lists_its_features(reg):
    from quoting.register import feature_rows, part_features
    part = {"part_mark": "F1", "part_type": "PLATE", "quantity_in_project": 4,
            "manufacturing_length_mm": 210, "mass_kg": None, "mass_kg_computed": 2.5,
            "profile": {"designation": "PL10*150"}, "material": {"grade": "S355"},
            "features": {
                "holes": [{"feature_id": "H1", "kind": "ROUND", "diameter_mm": 22, "x_mm": 35, "y_mm": 40, "face": "v"},
                          {"feature_id": "H2", "kind": "ROUND", "diameter_mm": 22, "x_mm": 175, "y_mm": 40, "face": "v"},
                          {"feature_id": "S1", "kind": "SLOT", "diameter_mm": 18, "slot_length_mm": 40, "x_mm": 105, "y_mm": 110, "face": "v"}],
                "contours": [{"contour_id": "OUT", "points": [[0, 0], [210, 0], [210, 150], [0, 150], [0, 0]], "is_outer": True}],
                "end_cuts": [{"end": "START", "angle_deg": 30}],
                "cope_features": [{"end": "FINISH", "flange": "TOP", "length_mm": 80, "depth_mm": 40}],
                "notch_features": [{"edge": "TOP", "start_mm": 100, "length_mm": 50, "depth_mm": 20}],
                "corner_cuts": [{"end": "START", "corner": "TOE", "kind": "CHAMFER", "along_mm": 15, "across_mm": 15}],
                "bend_features": [{"bend_id": "B1", "at_mm": 60, "angle_deg": 90, "direction": "UP"}]}}
    p = part_features(part, {"assembly_mark": "A1"}, [{"size": "a5", "mm": "400", "what": "2 welds"}])
    assert p["plate"] and p["mass_kg"] == 2.5 and p["contours"][0]["corners"] == 4
    assert {(g["kind"], g["dia"], g["count"]) for g in p["hole_groups"]} == {("ROUND", 22.0, 2), ("SLOT", 18.0, 1)}
    assert all(h["face"] == "plate" for h in p["holes"])
    assert p["end_cuts"][0]["kind"] == "bevel"
    kinds = [r["feature"] for r in feature_rows(p)]
    assert kinds == ["hole", "hole", "hole", "contour", "ends", "end cut", "cope", "notch",
                     "corner cut", "bend", "assembly weld"]


def test_features_of_a_quoted_file_and_the_csv(reg):
    q = _priced(reg)
    parts = reg.features(q["number"], 0)
    assert parts and all("holes" in p for p in parts)
    body = reg.features_csv(q["number"]).decode("utf-8-sig")
    assert body.splitlines()[0].startswith("file;assembly;part;profile")
    with pytest.raises(QuoteError):
        reg.features(q["number"], 7)


def test_bevels_at_both_ends_are_named_with_their_cuts():
    from quoting.register import end_summary, part_features
    ev = {"raw_value": "START end leans 4.99 deg over the 298 mm depth; offset 26 printed"}
    part = {"part_mark": "M/179", "profile": {"designation": "UB310*32", "depth_mm": 298, "width_mm": 149},
            "end1_condition": "UNKNOWN", "end2_condition": "UNKNOWN",
            "features": {"end_cuts": [
                {"end": "START", "normal": [-0.996195, -0.087157, 0], "angle_deg": 4.99, "evidence": ev},
                {"end": "FINISH", "normal": [0.996195, 0.087151, 0], "angle_deg": 4.99, "evidence": ev}]}}
    got = part_features(part, {"assembly_mark": "RB21/2"}, [])
    assert got["ends"]["cuts"] == 2 and got["ends"]["shape"] == "parallel"
    assert "bevel both ends, 4.99°" in got["ends"]["text"]
    assert (got["end1"], got["end2"]) == ("BEVEL 4.99°", "BEVEL 4.99°")
    assert [(e["plane"], e["offset"], e["printed"]) for e in got["end_cuts"]] == [("web", 26, True)] * 2
    # Leaning towards each other: a trapezium.
    part["features"]["end_cuts"][1]["normal"] = [0.996195, -0.087151, 0]
    assert part_features(part, {}, [])["ends"]["shape"] == "opposed"
    assert end_summary([]) is None
