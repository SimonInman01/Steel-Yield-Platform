"""Signing in, two-factor, your account and users, through the screens."""

import time

from conftest import ADMIN, new_page

from quoting.auth import totp


def code_for(secret_text: str, ahead: int = 0) -> str:
    return totp(secret_text.replace(" ", ""), int(time.time() // 30) + ahead)


def test_first_start_makes_the_admin(page, app):
    page.go()
    page.wait_for_selector("text=Set up Steel Yield")
    page.fill("#a-user", "boss")
    page.fill("#a-name", "Bo Boss")
    page.fill("#a-pw", "short")
    page.fill("#a-pw2", "short")
    page.click("#af button[type=submit]")               # the browser holds a short password back
    assert page.eval_on_selector("#a-pw", "e => !e.validity.valid && e.validity.tooShort")
    assert not app.reg.auth.has_users()
    page.fill("#a-pw", "a long password 1")
    page.fill("#a-pw2", "a long password 2")
    page.click("#af button[type=submit]")
    page.wait_for_selector("#aerr:has-text('differ')")
    page.fill("#a-pw2", "a long password 1")
    page.click("#af button[type=submit]")
    page.wait_for_selector("#qp-new")
    assert page.inner_text(".topnav button[data-view=account]") == "Bo Boss"
    assert app.reg.auth.users()[0]["role"] == "admin"


def test_wrong_password_then_sign_in_and_out(page, admin):
    page.sign_in({**admin, "password": "not the password"})
    page.wait_for_selector("#aerr:has-text('wrong')")
    assert page.input_value("#a-pw") == ""
    page.fill("#a-pw", admin["password"])
    page.click("#af button[type=submit]")
    page.wait_for_selector("#qp-new")
    page.nav("account")
    page.click("#a-out")
    page.wait_for_selector("text=Sign in")
    page.go("/")                                     # nothing open after signing out
    page.wait_for_selector("#a-user")


def test_two_factor_set_up_then_needed_to_sign_in(page, admin, browser, app):
    page.signed_in()
    page.nav("account")
    page.click("#t-new")
    key = page.inner_text("#tf div[style*=monospace]")
    page.fill("#c-code", "000000" if code_for(key) != "000000" else "111111")
    page.click("#cf button[type=submit]")
    page.wait_for_selector("#terr:has-text('does not match')")
    page.fill("#c-code", code_for(key))
    page.click("#cf button[type=submit]")
    page.wait_for_selector("#tf pre")
    recovery = page.inner_text("#tf pre").split()
    assert len(recovery) == 10
    page.click("#t-done")
    page.wait_for_selector("#tf .chip:has-text('On')")

    # Signing in again: the password alone does not open the app.
    other = new_page(browser, app)
    other.sign_in()
    other.wait_for_selector("text=Two-factor code")
    other.fill("#a-code", "123")
    other.click("#af button[type=submit]")
    other.wait_for_selector("#aerr:has-text('not right')")
    other.fill("#a-code", recovery[0])               # a recovery code works once
    other.click("#af button[type=submit]")
    other.wait_for_selector("#qp-new")
    assert not other.errors
    other.ctx.close()


def test_admin_adds_a_user_who_sets_their_own_password(page, admin, browser, app):
    page.signed_in()
    page.nav("settings")
    page.click("[data-tab=users]")
    page.fill("#u-user", "pat")
    page.fill("#u-name", "Pat Estimator")
    page.fill("#u-pw", "first-password-9")
    page.click("#uf button[type=submit]")
    page.wait_for_selector("td:has-text('Pat Estimator')")

    pat = new_page(browser, app)
    pat.sign_in({"username": "pat", "password": "first-password-9"})
    pat.wait_for_selector("text=Choose a new password to carry on")
    pat.fill("#p-old", "first-password-9")
    pat.fill("#p-new", "pats-own-password")
    pat.fill("#p-new2", "pats-own-password")
    pat.click("#pf button[type=submit]")
    pat.wait_for_selector("#qp-new")
    pat.nav("settings")
    pat.click("[data-tab=users]")
    pat.wait_for_selector("text=Only an admin manages users")
    assert not pat.errors
    pat.ctx.close()


def test_required_two_factor_holds_back_a_user_without_it(page, admin, browser, app):
    app.reg.auth.create("pat", "Pat", "pats-own-password", must_change=False)
    page.signed_in()
    page.nav("settings")
    page.click("[data-tab=users]")
    page.check("#u-req")
    pat = new_page(browser, app)
    pat.sign_in({"username": "pat", "password": "pats-own-password"})
    pat.wait_for_selector("text=Two-factor sign-in is required here")
    assert pat.locator("#qp-new").count() == 0
    pat.ctx.close()


def test_the_app_over_https(browser, https_app):
    https_app.reg.auth.first_admin(ADMIN["username"], ADMIN["name"], ADMIN["password"])
    ctx = browser.new_context(ignore_https_errors=True)     # the install's own certificate
    from conftest import Page
    p = Page(ctx, https_app.url)
    p.signed_in()
    cookie = next(c for c in ctx.cookies() if c["name"] == "sy_session")
    assert cookie["secure"] and cookie["httpOnly"] and cookie["sameSite"] == "Strict"
    p.nav("account")
    p.wait_for_selector("text=connected over HTTPS")
    assert not p.errors
    ctx.close()
