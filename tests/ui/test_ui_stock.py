"""Stock, sales orders, a production batch cut, and the settings that drive them, through the screens."""

from conftest import wait_until
from test_ui_quotes import priced_quote


def approve(page):
    box = page.locator("#approve-excl, input[type=checkbox][id^=excl]")
    for i in range(box.count()):
        box.nth(i).check()
    page.click("#approve")
    page.wait_for_selector(".note.ok:has-text('Approved by')")


def book_in(page, length, qty=1, kind="bar", rack=""):
    if not page.is_visible("h1:has-text('Stock')"):
        page.nav("stock")
        page.wait_for_selector("h1:has-text('Stock')")
    if not page.is_visible("#bkform"):
        page.click("summary:has-text('Book in a delivery')")
    page.fill("#bk-len", str(length))
    page.fill("#bk-qty", str(qty))
    page.select_option("#bk-kind", kind)
    page.fill("#bk-loc", rack)
    page.click("#bkform button[type=submit]")


def test_booking_in_checks_the_length_and_lists_the_pieces(page, admin, app):
    page.signed_in()
    book_in(page, "")
    page.wait_for_selector("#bkerr:has-text('Enter the length')")
    book_in(page, 9000, qty=2, rack="A1")
    page.wait_for_selector("text=2 pieces shown")
    items = app.reg.stock.items()
    assert [(i["length_mm"], i["status"], i["location"]) for i in items] == [(9000, "free", "A1")] * 2

    page.answer = "B7"                                   # the rack asked for when moving a piece
    page.locator("[data-mv]").first.click()
    wait_until(lambda: any(i["location"] == "B7" for i in app.reg.stock.items()))
    page.locator("[data-rm]").first.click()              # booked in by mistake
    wait_until(lambda: len(app.reg.stock.items()) == 1)


def test_won_order_reserves_stock_then_the_batch_is_nested_and_cut(page, admin, app):
    page.signed_in()
    book_in(page, 9000, rack="A1")
    page.wait_for_selector("text=1 piece shown")
    page.nav("quotes")
    n = priced_quote(page, app)
    approve(page)
    assert page.is_checked("#s-res")                    # reserve on raising the order, by default
    page.select_option("#s-status", "Won")
    page.click("#s-save")
    page.wait_for_selector("#s-so, #s-err:not(:empty)")
    assert page.inner_text("#s-err") == "" if page.locator("#s-err").count() else True
    so = app.reg.get(n)["so_number"]
    piece = wait_until(lambda: next((i for i in app.reg.stock.items(status="reserved")), None))
    assert piece["son"] == so and piece["length_mm"] == 9000
    # The drawing's beam is wanted 3 times, one to a 9000 bar: the bar in stock takes one, two are bought.
    assert [(b["length_mm"], b["qty"], b["status"]) for b in app.reg.stock.buy()] == [(9000, 2, "To order")]

    # The order's material panel shows the reserved bar.
    page.nav("orders")
    page.click(f"[data-om='{so}']")
    page.wait_for_selector(f"#omat :text('Material for {so}')")
    assert "from stock" in page.inner_text("#omat").lower() or "#" + str(piece["id"]) in page.inner_text("#omat")

    # A batch of the order, nested and marked cut: the bar is used, its remnant booked in free.
    page.check(f".osel[value='{so}']")
    page.fill("#bname", "Friday")
    page.click("#omake")
    page.wait_for_selector("[data-nb]")
    page.click("[data-nb]")
    page.wait_for_selector("#bcut", timeout=30000)
    assert "1 from stock" in page.inner_text("#nres")
    page.click("#bcut")
    page.wait_for_selector("#nres .chip:has-text('Cut')")
    assert wait_until(lambda: app.reg.stock.items(status="used"))[0]["id"] == piece["id"]
    rem = app.reg.stock.items(status="free", kind="remnant")
    assert rem and all(3000 < r["length_mm"] < 3800 for r in rem)

    page.nav("stock")
    page.select_option("#sf-k", "remnant")
    page.click("#sfilter button[type=submit]")
    page.wait_for_selector(f"text={len(rem)} piece{'s' if len(rem) > 1 else ''} shown")


def test_order_without_stock_lists_bars_to_buy_and_receiving_them_reserves(page, admin, app):
    page.signed_in()
    n = priced_quote(page, app)
    approve(page)
    page.select_option("#s-status", "Won")
    page.click("#s-save")
    page.wait_for_selector("#s-so, #s-err:not(:empty)")
    assert page.inner_text("#s-err") == "" if page.locator("#s-err").count() else True
    so = app.reg.get(n)["so_number"]
    wait_until(lambda: app.reg.stock.buy())
    page.nav("stock")
    page.wait_for_selector("text=To buy")
    page.answer = "PO-123"
    page.click("[data-ord]")
    wait_until(lambda: app.reg.stock.buy()[0]["status"] == "Ordered")
    page.answer = "C3"
    page.click("[data-rcv]")
    got = wait_until(lambda: app.reg.stock.items(status="reserved"))
    assert got[0]["son"] == so and got[0]["location"] == "C3"


def test_material_pricing_setting(page, admin, app):
    page.signed_in()
    page.nav("settings")
    page.click("[data-tab=nesting]")
    page.fill("#mp-pct", "150")
    page.click("#mpform button[type=submit]")           # the browser holds back more than 100%
    assert page.eval_on_selector("#mp-pct", "e => e.validity.rangeOverflow")
    page.check("[name=mpmode][value=nested]")
    page.fill("#mp-pct", "50")
    page.click("#mpform button[type=submit]")
    page.wait_for_selector("#mpok:has-text('Saved')")
    s = app.reg.db.settings()["material_pricing"]
    assert s["mode"] == "nested" and float(s["remnant_charge_percent"]) == 50


def test_every_screen_opens_without_errors(page, admin, app):
    page.signed_in()
    for view in ("quotes", "orders", "nesting", "stock", "help", "account"):
        page.nav(view)
        page.wait_for_selector("main h1, main h2")
    page.nav("settings")
    for tab in page.locator("[data-tab]").evaluate_all("els => els.map(e => e.dataset.tab)"):
        page.click(f"[data-tab={tab}]")
        page.wait_for_timeout(300)
