"""Signing in: passwords, lockout, two-factor codes, recovery codes, the server's gate, HTTPS."""

import http.cookiejar
import json
import shutil
import ssl
import threading
import time
import urllib.error
import urllib.request

import pytest

from quoting import auth as A
from quoting.db import DB


@pytest.fixture
def au(tmp_path):
    return A.Auth(DB(tmp_path / "steel_yield.db"))


def test_passwords_are_salted_scrypt():
    h1, h2 = A.hash_password("correct horse battery"), A.hash_password("correct horse battery")
    assert h1 != h2 and h1.startswith("scrypt$")
    assert A.check_password("correct horse battery", h1) and not A.check_password("wrong", h1)


def test_totp_matches_rfc6238():
    # RFC 6238 SHA-1 test secret "12345678901234567890": T=59 s gives 94287082 (8 digits) -> 287082.
    import base64
    secret = base64.b32encode(b"12345678901234567890").decode().rstrip("=")
    assert A.totp(secret, 59 // 30) == "287082"
    assert A.totp_match(secret, "287 082", 0, at=59) == 1
    assert A.totp_match(secret, "287082", 1, at=59) is None          # a code works once
    assert A.totp_match(secret, "000000", 0, at=59) is None


def test_first_admin_then_sign_in(au):
    assert not au.has_users()
    au.first_admin("boss", "The Boss", "a long password")
    with pytest.raises(A.AuthError, match="already has users"):
        au.first_admin("other", "", "a long password")
    r = au.sign_in("BOSS", "a long password", "127.0.0.1", False)
    assert r["stage"] == "full" and au.session(r["token"])["username"] == "boss"
    au.sign_out(r["token"])
    assert au.session(r["token"]) is None


def test_short_password_refused_and_lockout(au):
    with pytest.raises(A.AuthError, match="at least"):
        au.create("pat", "Pat", "short")
    au.create("pat", "Pat", "a long password")
    for _ in range(A.MAX_FAILED):
        with pytest.raises(A.AuthError, match="wrong"):
            au.sign_in("pat", "nope nope nope", None, False)
    with pytest.raises(A.AuthError, match="Too many"):
        au.sign_in("pat", "a long password", None, False)
    admin = au.create("boss", "Boss", "a long password", "admin")
    au.update(au.db.one("SELECT id FROM users WHERE username='pat'")["id"], {"unlock": True}, admin)
    assert au.sign_in("pat", "a long password", None, False)["stage"] == "full"


def test_two_factor_with_recovery_codes(au):
    au.create("pat", "Pat", "a long password")
    u = au.db.one("SELECT * FROM users WHERE username='pat'")
    s = au.begin_2fa(u)["secret"].replace(" ", "")
    now = int(time.time() // 30)
    got = au.confirm_2fa(u, A.totp(s, now))
    codes = got["recovery_codes"]
    assert len(codes) == 10 and got["user"]["totp_on"]
    r = au.sign_in("pat", "a long password", None, False)
    assert r["stage"] == "2fa" and au.session(r["token"]) is None    # no access on the password alone
    with pytest.raises(A.AuthError, match="not right"):
        au.second_factor(r["token"], "123456" if A.totp(s, now + 1) != "123456" else "654321", None)
    full = au.second_factor(r["token"], codes[0], None)
    assert full["recovery_left"] == 9 and au.session(full["token"])
    r = au.sign_in("pat", "a long password", None, False)
    with pytest.raises(A.AuthError):
        au.second_factor(r["token"], codes[0], None)                  # each recovery code once


def test_admin_cannot_remove_the_last_admin(au):
    boss = au.create("boss", "Boss", "a long password", "admin")
    with pytest.raises(A.AuthError, match="at least one admin"):
        au.update(boss["id"], {"role": "user"}, boss)


# -- the server's gate ------------------------------------------------------------------

@pytest.fixture
def app(tmp_path):
    from quoting.server import serve
    srv, port, _ = serve(tmp_path / "q", 18880, https=False)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{port}"
    srv.shutdown()


def _req(opener, url, data=None, sy=True):
    req = urllib.request.Request(url, data=json.dumps(data).encode() if data is not None else None,
                                 method="POST" if data is not None else "GET",
                                 headers={"Content-Type": "application/json", **({"X-SY": "1"} if sy else {})})
    try:
        with opener.open(req, timeout=20) as r:
            return r.status, json.loads(r.read() or b"{}"), r.headers
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}"), e.headers


def test_everything_needs_signing_in(app):
    jar = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    assert _req(op, app + "/api/quotes")[0] == 401
    assert _req(op, app + "/api/auth/state")[1]["has_users"] is False
    code, _, h = _req(op, app + "/api/auth/setup", {"username": "boss", "name": "Boss", "password": "a long password"})
    assert code == 200 and "HttpOnly" in h["Set-Cookie"] and "SameSite=Strict" in h["Set-Cookie"]
    assert _req(op, app + "/api/quotes")[0] == 200
    # A write without the page's header is refused, even signed in.
    assert _req(op, app + "/api/quotes", {"customer": "X"}, sy=False)[0] == 403
    code, q, _ = _req(op, app + "/api/quotes", {"customer": "Acme", "operator": "someone else"})
    assert code == 200 and q["operator"] == "Boss"                      # recorded against who is signed in
    # A new user must choose their own password first; only admins manage users or settings.
    assert _req(op, app + "/api/users", {"username": "pat", "name": "Pat", "password": "first password1"})[0] == 200
    op2 = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    assert _req(op2, app + "/api/auth/login", {"username": "pat", "password": "first password1"})[0] == 200
    assert _req(op2, app + "/api/quotes")[1].get("must_change")
    assert _req(op2, app + "/api/auth/password", {"old": "first password1", "new": "pat's own password"})[0] == 200
    assert _req(op2, app + "/api/quotes")[0] == 200
    assert _req(op2, app + "/api/users")[0] == 403
    assert _req(op2, app + "/api/settings", {"key": "require_2fa", "value": True})[0] == 403
    # Required two-factor holds back a user who has not set it up.
    assert _req(op, app + "/api/settings", {"key": "require_2fa", "value": True})[0] == 200
    assert _req(op2, app + "/api/quotes")[1].get("setup_2fa")
    _req(op2, app + "/api/auth/logout", {})
    assert _req(op2, app + "/api/quotes")[0] == 401


def _can_make_certs():
    import importlib.util
    return importlib.util.find_spec("cryptography") is not None or bool(shutil.which("openssl"))


@pytest.mark.skipif(not _can_make_certs(), reason="needs the cryptography package or the openssl command")
def test_https_with_a_certificate_made_for_this_install(tmp_path):
    from quoting import tls
    from quoting.server import serve
    srv, port, reg = serve(tmp_path / "q", 18980, https=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        cert, key = tls.paths(reg.home)
        assert cert.is_file() and key.is_file()
        ctx = ssl.create_default_context(cafile=str(cert))
        with urllib.request.urlopen(f"https://localhost:{port}/api/auth/state", context=ctx, timeout=20) as r:
            assert json.loads(r.read())["https"] is True
        with pytest.raises((urllib.error.URLError, ConnectionError)):
            urllib.request.urlopen(f"http://localhost:{port}/api/auth/state", timeout=5)
    finally:
        srv.shutdown()


def test_a_key_that_spells_out_its_curve_is_made_again(tmp_path):
    """Chrome and Edge refuse an EC key with explicit curve parameters (LibreSSL's old default)."""
    from quoting import tls
    if not _can_make_certs():
        pytest.skip("needs the cryptography package or the openssl command")
    cert, key = tls.ensure(tmp_path)
    assert tls._named_curve(key)
    first = cert.read_bytes()
    assert tls.ensure(tmp_path)[0].read_bytes() == first            # kept while it is good
    key.write_text("-----BEGIN EC PRIVATE KEY-----\nMAA=\n-----END EC PRIVATE KEY-----\n")
    tls.ensure(tmp_path)
    assert tls._named_curve(key) and cert.read_bytes() != first
