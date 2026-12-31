"""A quote through the screens: make it, load a drawing, price it, nest the material, approve, win it."""

from conftest import BEAM_NC1, wait_until


def total(app, n):
    return ((app.reg.get(n).get("result") or {}).get("total"))


def make_quote(page, customer="Acme Steel"):
    page.click("#qp-new")
    page.click("#newform button[type=submit]")
    page.wait_for_selector("#newerr:has-text('customer')")
    page.fill("#customer", customer)
    page.click("#newform button[type=submit]")
    page.wait_for_selector("#browse")


def priced_quote(page, app):
    make_quote(page)
    n = app.reg.list()[0]["number"]
    page.set_input_files("#picker", files=[{"name": "B1.nc1", "mimeType": "text/plain", "buffer": BEAM_NC1.encode()}])
    page.wait_for_selector("#files :text('B1.nc1')")
    page.click("#price")
    page.wait_for_selector("#matcard", timeout=60000)
    return n


def test_a_new_quote_needs_a_customer_and_is_listed(page, admin, app):
    page.signed_in()
    make_quote(page, "Bridge & Co <b>")
    q = app.reg.list()[0]
    assert q["customer"] == "Bridge & Co <b>" and q["operator"] == admin["name"]
    page.nav("quotes")
    page.fill("#qp-text", "bridge")
    page.wait_for_selector(f"[data-qopen='{q['number']}']")
    assert page.locator("td:has-text('Bridge & Co <b>')").count() == 1      # shown as text, not markup
    page.fill("#qp-text", "nothing like it")
    page.wait_for_selector("text=No quote matches.")


def test_load_price_nest_approve_and_win(page, admin, app):
    page.signed_in()
    n = priced_quote(page, app)
    q = app.reg.get(n)
    flat = total(app, n)
    assert q["status"] == "READY" and flat > 0

    # Nested material: the beam on a 9000 bar leaves a remnant the quote charges for.
    page.check("input[name=matmode][value=nested]")
    page.wait_for_selector("#matnest :text('Bar 1 · 9000 mm')", timeout=30000)
    wait_until(lambda: ((app.reg.get(n).get("result") or {}).get("material") or {}).get("mode") == "nested")
    lines = page.inner_text("main")
    assert "Remnant off-cuts" in lines
    assert wait_until(lambda: total(app, n) != flat and total(app, n)) > flat

    # Back to the flat rate puts the price back.
    page.check("input[name=matmode][value=flat]")
    wait_until(lambda: abs(total(app, n) - flat) < 0.005)
    page.check("input[name=matmode][value=nested]")
    page.wait_for_selector("#matnest :text('Bar 1 · 9000 mm')", timeout=30000)

    # Approve, then the material is fixed.
    box = page.locator("#approve-excl, input[type=checkbox][id^=excl]")
    for i in range(box.count()):
        box.nth(i).check()
    page.click("#approve")
    page.wait_for_selector("text=Approved by Ada Admin")
    assert page.is_disabled("input[name=matmode][value=flat]")
    assert app.reg.get(n)["status"] == "APPROVED"

    # Won raises a sales order and reserves what stock there is (none here: all to buy).
    page.select_option("#s-status", "Won")
    page.click("#s-save")
    page.wait_for_selector("#s-so")
    so = app.reg.get(n)["so_number"]
    assert so
    page.click("#s-so")
    page.wait_for_selector("h1:has-text('Sales orders')")
    assert page.locator(f"main :text-is('{so}'):visible").count() >= 1
