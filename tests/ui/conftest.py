"""Browser tests for the Steel Yield screens, driven by Playwright.

Each test gets the app on its own empty folder and a fresh browser profile,
and fails on any uncaught error in the page. The whole folder skips when
Playwright or a browser is not installed:

    pip install playwright            # then either Google Chrome installed,
    python -m playwright install chromium   # or Playwright's own Chromium

Set SY_UI_HEADED=1 to watch them run.
"""

from __future__ import annotations

import os
import socket
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

pw = pytest.importorskip("playwright.sync_api")

ROOT = Path(__file__).resolve().parents[2]
BEAM_NC1 = (ROOT / "tests" / "test_model_readers.py").read_text().split('BEAM = """')[1].split('"""')[0]
ADMIN = {"username": "admin", "name": "Ada Admin", "password": "ui-test-password-1"}


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope="session")
def browser():
    headed = bool(os.environ.get("SY_UI_HEADED"))
    with pw.sync_playwright() as p:
        b = None
        for kw in ({"channel": "chrome"}, {"channel": "msedge"}, {}):
            try:
                b = p.chromium.launch(headless=not headed, **kw)
                break
            except Exception:                              # noqa: BLE001 - try the next browser
                continue
        if b is None:
            pytest.skip("no browser for Playwright: install Chrome, or run 'python -m playwright install chromium'")
        yield b
        b.close()


def _start(tmp_path, https=False):
    from quoting.server import serve
    srv, port, reg = serve(tmp_path / "home", _free_port(), https=https)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    scheme = "https" if https else "http"
    return srv, SimpleNamespace(url=f"{scheme}://localhost:{port}/", reg=reg, home=reg.home, port=port)


@pytest.fixture
def app(tmp_path):
    """The app on an empty folder, with one catalogue line the test beam (UB254*146*31) prices against."""
    srv, a = _start(tmp_path)
    a.reg.catalogue.save({"designation": "UB254*146*31", "grade": "", "price": 1000, "kg_per_m": 31.1,
                          "lengths": [{"length_mm": 9000}]})
    yield a
    srv.shutdown()


@pytest.fixture
def https_app(tmp_path):
    srv, a = _start(tmp_path, https=True)
    yield a
    srv.shutdown()


class Page:
    """A browser page on the app that collects the page's own errors."""

    def __init__(self, ctx, url):
        self.ctx, self.url = ctx, url
        self.pg = ctx.new_page()
        self.pg.set_default_timeout(15000)
        self.errors: list[str] = []
        self.pg.on("pageerror", lambda e: self.errors.append(f"uncaught: {e}"))
        # Failed requests the app answers on purpose (a wrong password is a 400) are not page errors.
        self.pg.on("console", lambda m: m.type == "error" and "Failed to load resource" not in m.text
                   and self.errors.append(m.text))
        self.pg.on("dialog", lambda d: d.accept(self.answer) if d.type == "prompt" else d.accept())
        self.answer = ""

    def __getattr__(self, k):
        return getattr(self.pg, k)

    def go(self, path=""):
        self.pg.goto(self.url + path.lstrip("/"))
        return self

    def sign_in(self, user=ADMIN):
        self.go()
        self.pg.fill("#a-user", user["username"])
        self.pg.fill("#a-pw", user["password"])
        self.pg.click("#af button[type=submit]")
        return self

    def signed_in(self, user=ADMIN):
        """Signed in and on the quotes page."""
        self.sign_in(user)
        self.pg.wait_for_selector("#qp-new")
        return self

    def nav(self, view):
        self.pg.click(f".topnav button[data-view={view}]")


@pytest.fixture
def page(browser, app):
    ctx = browser.new_context()
    p = Page(ctx, app.url)
    yield p
    errors = list(p.errors)
    ctx.close()
    assert not errors, "errors in the page: " + "; ".join(errors)


@pytest.fixture
def admin(app):
    """The admin account made, as the first person on a new install would."""
    app.reg.auth.first_admin(ADMIN["username"], ADMIN["name"], ADMIN["password"])
    return ADMIN


def new_page(browser, app):
    return Page(browser.new_context(), app.url)


def wait_until(fn, timeout=20.0, every=0.2):
    end = time.time() + timeout
    while time.time() < end:
        got = fn()
        if got:
            return got
        time.sleep(every)
    raise AssertionError("timed out waiting")
