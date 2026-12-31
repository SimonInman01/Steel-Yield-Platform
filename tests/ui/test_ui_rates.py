"""Settings, Rates: several activities changed at once, and a looked-up rate table searched and filtered as a grid.
Also the header (Help and the user on the right) and the NC viewer's section, faces and hole checks."""

from conftest import wait_until


def rates_tab(page):
    page.signed_in()
    page.evaluate("localStorage.setItem('sy.operator', 'Ada')")     # a change is recorded against a name
    page.nav("settings")
    page.click("[data-tab=rates]")
    page.wait_for_selector("details.act[data-act=welding]")


def test_help_and_the_user_sit_at_the_right_of_the_header(page, admin, app):
    page.signed_in()
    help_box = page.locator(".topnav button[data-view=help]").bounding_box()
    user_box = page.locator(".topnav button[data-view=account]").bounding_box()
    settings_box = page.locator(".topnav button[data-view=settings]").bounding_box()
    width = page.evaluate("document.querySelector('header.top').clientWidth")
    assert user_box["x"] + user_box["width"] > width - 60          # the user is in the top right corner
    assert help_box["x"] > settings_box["x"] + 200                  # Help is with it, not with the tabs
    assert page.inner_text("header.top .logo .name") == "SteelYield"


def test_a_weld_rate_table_is_searched_filtered_and_changed_by_percent(page, admin, app):
    rates_tab(page)
    page.click("details.act[data-act=welding] summary")
    grid = "details.act[data-act=welding] [data-grid]"
    page.wait_for_selector(f"{grid} tbody tr[data-r]")
    total = page.locator(f"{grid} tbody tr[data-r]").count()
    page.fill(f"{grid} [data-g=q]", "a5")
    assert page.locator(f"{grid} tbody tr[data-r]").count() == 1
    assert page.inner_text(f"{grid} [data-g=n]") == f"1 of {total} shown"
    page.fill(f"{grid} [data-g=pct]", "10")
    page.click(f"{grid} [data-g=apply]")
    page.fill(f"{grid} [data-g=q]", "")
    page.fill(f"{grid} [data-g=lo]", "26")                   # the rate range filter
    page.fill(f"{grid} [data-g=hi]", "27")
    assert page.input_value(f"{grid} tbody tr[data-r] [data-gr]") == "26.4"
    page.click("#rsave")
    page.wait_for_selector("#rok:has-text('Saved')")
    welding = app.reg.rates()["data"]["items"]["welding"]["rates"]
    assert welding["a5"] == 26.4 and welding["a4"] == 18.0       # only the row shown was changed


def test_two_part_keys_filter_by_each_field(page, admin, app):
    rates_tab(page)
    page.click("details.act[data-act=steel] summary")
    grid = "details.act[data-act=steel] [data-grid]"
    assert page.locator(f"{grid} thead th").all_inner_texts()[:2] == ["GRADE", "FAMILY"] or \
        [t.lower() for t in page.locator(f"{grid} thead th").all_inner_texts()[:2]] == ["grade", "family"]
    page.select_option(f"{grid} [data-g=p][data-i='1']", "PLT")
    assert page.locator(f"{grid} tbody tr[data-r]").count() == 1


def test_ticked_activities_change_together(page, admin, app):
    rates_tab(page)
    before = app.reg.rates()["data"]["items"]
    for name in ("slots", "painting"):
        page.check(f".asel[value={name}]")
    page.wait_for_selector("#abulk:not([hidden])")
    assert page.inner_text("#acount") == "2 ticked"
    page.fill("#aval", "10")
    page.click("#ago")
    page.wait_for_selector("#aflash:has-text('2 activities: rates changed by +10%')")
    page.select_option("#aact", "set_markup")
    page.fill("#aval", "22")
    page.click("#ago")
    page.click("#rsave")
    page.wait_for_selector("#rok:has-text('Saved')")
    after = app.reg.rates()["data"]["items"]
    for name in ("slots", "painting"):
        assert after[name]["rate"] == round(before[name]["rate"] * 1.1, 2)
        assert after[name]["markup_percent"] == 22
    assert after["sawing"]["formula"] == before["sawing"]["formula"]     # not ticked, not touched
    assert "markup_percent" not in after["sawing"]


def test_the_activity_filters_narrow_the_list(page, admin, app):
    rates_tab(page)
    page.fill("#af-q", "weld")
    wait_until(lambda: page.inner_text("#af-n").startswith("2 of"))
    page.check("#af-all")                                         # ticks only what is shown
    assert page.inner_text("#acount") == "2 ticked"


def test_the_nc_viewer_draws_the_section_and_flags_holes_in_the_radius(page, admin, app):
    page.signed_in()
    found = page.evaluate("""() => {
      const raw = 'ST\\nBO\\n  v 150.00 110.00 22.00\\n  v 400.00 25.00 18.00\\n  o 300.00 55.00 14.00\\nEN';
      const el = document.createElement('div'); document.body.appendChild(el);
      SYNC.mount(el, {mark: 'T1', name: 'IPE220', code: '', grade: 'S275', qty: 1, length: 6099, h: 220, b: 110, tw: 5.9, tf: 9.2, r: 12, raw});
      return {faces: [...el.querySelectorAll('.face .ft b')].map(b => b.textContent),
              checks: [...el.querySelectorAll('table.ht tr.bad td:last-child')].map(td => td.textContent),
              section: !!el.querySelector('.sec svg path'), holes: el.querySelectorAll('svg[data-face] ellipse').length};
    }""")
    assert found["section"]
    assert found["faces"] == ["Web, front (v)", "Top flange (o)", "Bottom flange (u)"]
    assert found["checks"] == ["in the root radius", "on the web"]
    assert found["holes"] == 3
