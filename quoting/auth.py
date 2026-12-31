"""Users, sign-in and two-factor codes for Steel Yield.

Everything is Python's standard library:

    passwords     scrypt, a fresh salt per password, never stored or logged
    sessions      a random token in an HttpOnly, SameSite=Strict cookie; only
                  its SHA-256 is kept, so the database cannot be used to sign in
    lockout       five wrong passwords or codes lock the account for 15 minutes
    two-factor    authenticator-app codes (TOTP, RFC 6238: 6 digits, 30 s),
                  optional per user unless an admin requires it, with ten
                  one-time recovery codes for a lost phone

The first person to open a new install creates the admin account. Admins add
users, reset passwords and two-factor, and can require two-factor for all.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import struct
import time
import urllib.parse
from datetime import datetime, timezone

from .db import DB

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE COLLATE NOCASE, name TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'user', pw_hash TEXT NOT NULL, must_change INTEGER NOT NULL DEFAULT 0,
  totp_secret TEXT, totp_on INTEGER NOT NULL DEFAULT 0, totp_last INTEGER NOT NULL DEFAULT 0,
  recovery TEXT NOT NULL DEFAULT '[]', active INTEGER NOT NULL DEFAULT 1,
  failed INTEGER NOT NULL DEFAULT 0, locked_until REAL NOT NULL DEFAULT 0,
  created TEXT NOT NULL, last_login TEXT);
CREATE TABLE IF NOT EXISTS sessions (
  token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  stage TEXT NOT NULL, created REAL NOT NULL, expires REAL NOT NULL, ip TEXT);
CREATE TABLE IF NOT EXISTS auth_log (
  at TEXT NOT NULL, username TEXT, event TEXT NOT NULL, ip TEXT);
"""

ROLES = ("admin", "user")
MIN_PASSWORD = 10
SESSION_HOURS = 12            # idle time before signing in again
PENDING_MINUTES = 5           # between the password and the code
MAX_FAILED = 5
LOCK_MINUTES = 15
COOKIE = "sy_session"
ISSUER = "Steel Yield"


class AuthError(ValueError):
    """Shown to the user as it stands."""


def _now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


# -- passwords ------------------------------------------------------------------------

def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    n, r, p = 2 ** 14, 8, 1
    h = hashlib.scrypt(pw.encode(), salt=salt, n=n, r=r, p=p, dklen=32)
    return f"scrypt${n}${r}${p}${base64.b64encode(salt).decode()}${base64.b64encode(h).decode()}"


def check_password(pw: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, h = stored.split("$")
        got = hashlib.scrypt(pw.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p),
                             dklen=len(base64.b64decode(h)))
        return hmac.compare_digest(got, base64.b64decode(h))
    except (ValueError, TypeError):
        return False


def _good_password(pw: str, username: str) -> None:
    if len(pw or "") < MIN_PASSWORD:
        raise AuthError(f"Use a password of at least {MIN_PASSWORD} characters.")
    if pw.lower() == (username or "").lower():
        raise AuthError("The password cannot be the user name.")


# -- authenticator codes (TOTP) ---------------------------------------------------------

def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def totp(secret: str, step: int) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    mac = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    o = mac[-1] & 0x0F
    return f"{(struct.unpack('>I', mac[o:o + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


def totp_match(secret: str, code: str, last_step: int, at: float | None = None) -> int | None:
    """The time step the code is for (one step either side, for clock drift), or None.
    A step already used is refused, so a code works once."""
    code = "".join(ch for ch in str(code or "") if ch.isdigit())
    if len(code) != 6:
        return None
    now = int((at if at is not None else time.time()) // 30)
    for step in (now, now - 1, now + 1):
        if step > last_step and hmac.compare_digest(totp(secret, step), code):
            return step
    return None


def otpauth_uri(secret: str, username: str, company: str = "") -> str:
    label = urllib.parse.quote(f"{ISSUER}:{username}")
    issuer = urllib.parse.quote(f"{ISSUER}{' - ' + company if company else ''}")
    return f"otpauth://totp/{label}?secret={secret}&issuer={issuer}&algorithm=SHA1&digits=6&period=30"


def _recovery_hash(code: str) -> str:
    return hashlib.sha256(code.replace("-", "").strip().lower().encode()).hexdigest()


# -- the store ---------------------------------------------------------------------------

class Auth:
    def __init__(self, db: DB):
        self.db = db
        with db.tx() as c:
            c.executescript(SCHEMA)

    # users
    def has_users(self) -> bool:
        return bool(self.db.one("SELECT 1 AS x FROM users LIMIT 1"))

    def _log(self, username, event, ip=None):
        with self.db.tx() as c:
            c.execute("INSERT INTO auth_log VALUES(?,?,?,?)", (_now_iso(), username, event, ip))

    @staticmethod
    def public(u: dict | None) -> dict | None:
        if not u:
            return None
        return {k: u[k] for k in ("id", "username", "name", "role", "totp_on", "active", "must_change",
                                  "created", "last_login")} | {"locked": u["locked_until"] > time.time(),
                                                              "recovery_left": len(json.loads(u["recovery"] or "[]"))}

    def users(self) -> list[dict]:
        return [self.public(u) for u in self.db.rows("SELECT * FROM users ORDER BY username")]

    def user(self, uid: int) -> dict | None:
        return self.db.one("SELECT * FROM users WHERE id = ?", (uid,))

    def create(self, username: str, name: str, password: str, role: str = "user",
               must_change: bool = True) -> dict:
        username = (username or "").strip()
        if not username or len(username) > 64 or any(ch.isspace() for ch in username):
            raise AuthError("Enter a user name with no spaces.")
        if role not in ROLES:
            raise AuthError("A user is an admin or a user.")
        _good_password(password, username)
        if self.db.one("SELECT 1 AS x FROM users WHERE username = ?", (username,)):
            raise AuthError(f"There is already a user {username}.")
        with self.db.tx() as c:
            uid = c.execute("""INSERT INTO users(username, name, role, pw_hash, must_change, created)
                               VALUES(?,?,?,?,?,?)""",
                            (username, (name or "").strip() or username, role, hash_password(password),
                             int(must_change), _now_iso())).lastrowid
        self._log(username, f"user created ({role})")
        return self.public(self.user(uid))

    def first_admin(self, username: str, name: str, password: str) -> dict:
        if self.has_users():
            raise AuthError("This install already has users; sign in.")
        return self.create(username, name, password, "admin", must_change=False)

    def update(self, uid: int, f: dict, by: dict) -> dict:
        u = self.user(uid)
        if not u:
            raise AuthError("No such user.")
        sets, args = [], []
        if "name" in f:
            sets.append("name = ?")
            args.append((f["name"] or "").strip() or u["username"])
        if "role" in f:
            if f["role"] not in ROLES:
                raise AuthError("A user is an admin or a user.")
            if u["role"] == "admin" and f["role"] != "admin" and self._admins() == 1:
                raise AuthError("Keep at least one admin.")
            sets.append("role = ?")
            args.append(f["role"])
        if "active" in f:
            on = bool(f["active"])
            if not on and u["id"] == by["id"]:
                raise AuthError("You cannot turn off your own account.")
            if not on and u["role"] == "admin" and self._admins() == 1:
                raise AuthError("Keep at least one admin.")
            sets.append("active = ?")
            args.append(int(on))
        if f.get("password"):
            _good_password(f["password"], u["username"])
            sets += ["pw_hash = ?", "must_change = 1", "failed = 0", "locked_until = 0"]
            args.append(hash_password(f["password"]))
        if f.get("unlock"):
            sets += ["failed = 0", "locked_until = 0"]
        if f.get("reset_2fa"):
            sets += ["totp_on = 0", "totp_secret = NULL", "recovery = '[]'", "totp_last = 0"]
        if not sets:
            return self.public(u)
        with self.db.tx() as c:
            c.execute(f"UPDATE users SET {', '.join(sets)} WHERE id = ?", (*args, uid))
            if f.get("password") or f.get("reset_2fa") or ("active" in f and not f["active"]):
                c.execute("DELETE FROM sessions WHERE user_id = ?", (uid,))
        self._log(u["username"], "changed by " + by["username"] + ": " + ", ".join(
            k for k in ("name", "role", "active", "password", "unlock", "reset_2fa") if k in f))
        return self.public(self.user(uid))

    def _admins(self) -> int:
        return self.db.one("SELECT count(*) AS n FROM users WHERE role='admin' AND active=1")["n"]

    # sessions
    def _session(self, c, uid: int, stage: str, ip: str | None) -> str:
        token = secrets.token_urlsafe(32)
        life = SESSION_HOURS * 3600 if stage == "full" else PENDING_MINUTES * 60
        c.execute("INSERT INTO sessions VALUES(?,?,?,?,?,?)",
                  (hashlib.sha256(token.encode()).hexdigest(), uid, stage, time.time(), time.time() + life, ip))
        return token

    def session(self, token: str | None, stage: str = "full") -> dict | None:
        """The signed-in user for a cookie, sliding its expiry; None if it is not a live session."""
        if not token:
            return None
        h = hashlib.sha256(token.encode()).hexdigest()
        s = self.db.one("SELECT * FROM sessions WHERE token = ?", (h,))
        if not s or s["stage"] != stage or s["expires"] < time.time():
            return None
        u = self.user(s["user_id"])
        if not u or not u["active"]:
            return None
        if stage == "full":
            with self.db.tx() as c:
                c.execute("UPDATE sessions SET expires = ? WHERE token = ?", (time.time() + SESSION_HOURS * 3600, h))
        return u

    def sign_out(self, token: str | None) -> None:
        if token:
            with self.db.tx() as c:
                c.execute("DELETE FROM sessions WHERE token = ?", (hashlib.sha256(token.encode()).hexdigest(),))

    def _fail(self, u: dict, ip, what: str):
        n = u["failed"] + 1
        lock = time.time() + LOCK_MINUTES * 60 if n >= MAX_FAILED else u["locked_until"]
        with self.db.tx() as c:
            c.execute("UPDATE users SET failed = ?, locked_until = ? WHERE id = ?",
                      (0 if n >= MAX_FAILED else n, lock, u["id"]))
        self._log(u["username"], what + (" - locked" if n >= MAX_FAILED else ""), ip)

    def _locked(self, u: dict) -> None:
        if u["locked_until"] > time.time():
            mins = int((u["locked_until"] - time.time()) // 60) + 1
            raise AuthError(f"Too many wrong attempts. Try again in {mins} minute{'s' if mins > 1 else ''}, "
                            "or ask an admin to unlock the account.")

    def sign_in(self, username: str, password: str, ip: str | None, require_2fa: bool) -> dict:
        """Password step. Returns {token, stage}: 'full', or '2fa' when a code is still needed."""
        u = self.db.one("SELECT * FROM users WHERE username = ?", ((username or "").strip(),))
        if not u:
            hash_password("x" * MIN_PASSWORD)            # the same time either way
            self._log(username, "sign-in refused: no such user", ip)
            raise AuthError("The user name or password is wrong.")
        self._locked(u)
        if not check_password(password or "", u["pw_hash"]):
            self._fail(u, ip, "wrong password")
            raise AuthError("The user name or password is wrong.")
        if not u["active"]:
            self._log(u["username"], "sign-in refused: account off", ip)
            raise AuthError("This account is turned off. Ask an admin.")
        stage = "2fa" if u["totp_on"] else "full"
        with self.db.tx() as c:
            c.execute("UPDATE users SET failed = 0 WHERE id = ?", (u["id"],))
            if stage == "full":
                c.execute("UPDATE users SET last_login = ? WHERE id = ?", (_now_iso(), u["id"]))
            token = self._session(c, u["id"], stage, ip)
        self._log(u["username"], "password accepted" if stage == "2fa" else "signed in", ip)
        return {"token": token, "stage": stage,
                "setup_2fa": stage == "full" and require_2fa and not u["totp_on"]}

    def second_factor(self, pending: str | None, code: str, ip: str | None) -> dict:
        u = self.session(pending, stage="2fa")
        if not u:
            raise AuthError("That took too long; sign in again.")
        self._locked(u)
        step = totp_match(u["totp_secret"], code, u["totp_last"])
        used_recovery = False
        if step is None:
            codes = json.loads(u["recovery"] or "[]")
            h = _recovery_hash(code or "")
            if h in codes:
                codes.remove(h)
                used_recovery = True
                with self.db.tx() as c:
                    c.execute("UPDATE users SET recovery = ? WHERE id = ?", (json.dumps(codes), u["id"]))
            else:
                self._fail(u, ip, "wrong code")
                raise AuthError("That code is not right. Use the current code from your authenticator app, "
                                "or a recovery code.")
        with self.db.tx() as c:
            if step is not None:
                c.execute("UPDATE users SET totp_last = ? WHERE id = ?", (step, u["id"]))
            c.execute("UPDATE users SET failed = 0, last_login = ? WHERE id = ?", (_now_iso(), u["id"]))
            c.execute("DELETE FROM sessions WHERE token = ?", (hashlib.sha256(pending.encode()).hexdigest(),))
            token = self._session(c, u["id"], "full", ip)
        self._log(u["username"], "signed in" + (" with a recovery code" if used_recovery else ""), ip)
        left = len(json.loads(self.user(u["id"])["recovery"]))
        return {"token": token, "stage": "full", "recovery_left": left if used_recovery else None}

    # a user's own account
    def change_password(self, u: dict, old: str, new: str) -> dict:
        if not check_password(old or "", u["pw_hash"]):
            raise AuthError("The current password is wrong.")
        _good_password(new, u["username"])
        if old == new:
            raise AuthError("Choose a new password, not the current one.")
        with self.db.tx() as c:
            c.execute("UPDATE users SET pw_hash = ?, must_change = 0 WHERE id = ?", (hash_password(new), u["id"]))
        self._log(u["username"], "changed own password")
        return self.public(self.user(u["id"]))

    def begin_2fa(self, u: dict, company: str = "") -> dict:
        """A new secret, held until a code from it is confirmed."""
        s = new_secret()
        with self.db.tx() as c:
            c.execute("UPDATE users SET totp_secret = ?, totp_on = 0, totp_last = 0 WHERE id = ?", (s, u["id"]))
        return {"secret": " ".join(s[i:i + 4] for i in range(0, len(s), 4)),
                "uri": otpauth_uri(s, u["username"], company)}

    def confirm_2fa(self, u: dict, code: str) -> dict:
        u = self.user(u["id"])
        if not u["totp_secret"]:
            raise AuthError("Start setting up two-factor first.")
        step = totp_match(u["totp_secret"], code, 0)
        if step is None:
            raise AuthError("That code does not match. Check the phone's clock is set automatically, "
                            "and enter the code showing now.")
        codes = [f"{secrets.token_hex(3)}-{secrets.token_hex(3)}" for _ in range(10)]
        with self.db.tx() as c:
            c.execute("UPDATE users SET totp_on = 1, totp_last = ?, recovery = ? WHERE id = ?",
                      (step, json.dumps([_recovery_hash(x) for x in codes]), u["id"]))
        self._log(u["username"], "two-factor turned on")
        return {"recovery_codes": codes, "user": self.public(self.user(u["id"]))}

    def disable_2fa(self, u: dict, password: str, required: bool) -> dict:
        if required:
            raise AuthError("Two-factor is required for everyone here; an admin can reset it.")
        if not check_password(password or "", u["pw_hash"]):
            raise AuthError("The password is wrong.")
        with self.db.tx() as c:
            c.execute("UPDATE users SET totp_on = 0, totp_secret = NULL, recovery = '[]', totp_last = 0 "
                      "WHERE id = ?", (u["id"],))
        self._log(u["username"], "two-factor turned off")
        return self.public(self.user(u["id"]))

    def log(self, limit: int = 200) -> list[dict]:
        return self.db.rows("SELECT * FROM auth_log ORDER BY rowid DESC LIMIT ?", (limit,))

    def tidy(self) -> None:
        with self.db.tx() as c:
            c.execute("DELETE FROM sessions WHERE expires < ?", (time.time(),))


