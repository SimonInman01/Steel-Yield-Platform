"""HTTPS for Steel Yield: a certificate made once per install.

The app serves this PC only (127.0.0.1), over HTTPS so passwords and codes
never travel in clear text. On first start it makes its own certificate for
localhost and 127.0.0.1 - a new key on every install, never shipped in the
build - and keeps it beside the quotes in ``tls/``. The key stays on this PC.

The certificate is made with the ``cryptography`` package where it is
installed (it is, in the Windows build), else with the ``openssl`` command
(macOS and Linux have it). It is a leaf certificate, not an authority: it
cannot vouch for any other site.

On Windows the certificate can be added to the user's own trusted store
(``certutil -user``: no admin rights, and Windows asks first), so Edge and
Chrome open the app without a warning. Elsewhere, or if that is declined,
the browser warns once that it does not know who signed the certificate.
"""

from __future__ import annotations

import datetime as dt
import ipaddress
import shutil
import ssl
import subprocess
import sys
from pathlib import Path

DAYS = 825


def paths(home: Path) -> tuple[Path, Path]:
    d = home / "tls"
    return d / "cert.pem", d / "key.pem"


def ensure(home: Path) -> tuple[Path, Path]:
    """The install's certificate and key, made if missing or about to expire."""
    cert, key = paths(home)
    if cert.is_file() and key.is_file() and not _expiring(cert) and _named_curve(key):
        return cert, key
    cert.parent.mkdir(parents=True, exist_ok=True)
    try:
        _make_with_cryptography(cert, key)
    except ImportError:
        _make_with_openssl(cert, key)
    try:
        key.chmod(0o600)
    except OSError:
        pass
    (cert.parent / "trusted").unlink(missing_ok=True)
    return cert, key


P256_OID = bytes.fromhex("06082a8648ce3d030107")                  # prime256v1, as DER


def _named_curve(key: Path) -> bool:
    """Whether the key names its curve. Browsers refuse a key that spells the curve out
    (as LibreSSL's openssl did for the first certificates made on a Mac)."""
    import base64
    try:
        body = "".join(ln for ln in key.read_text().splitlines() if ln and not ln.startswith("-----"))
        return P256_OID in base64.b64decode(body)
    except Exception:                                              # noqa: BLE001
        return False


def _expiring(cert: Path) -> bool:
    try:
        info = ssl._ssl._test_decode_cert(str(cert))               # noqa: SLF001 - stdlib reader
        end = dt.datetime.strptime(info["notAfter"], "%b %d %H:%M:%S %Y %Z")
        return end - dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) < dt.timedelta(days=30)
    except Exception:                                              # noqa: BLE001
        return True


def _make_with_cryptography(cert: Path, key: Path) -> None:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    k = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost"),
                      x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Steel Yield (this PC)")])
    now = dt.datetime.now(dt.timezone.utc)
    c = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(k.public_key())
         .serial_number(x509.random_serial_number())
         .not_valid_before(now - dt.timedelta(minutes=5)).not_valid_after(now + dt.timedelta(days=DAYS))
         .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost"),
                                                     x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
         .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
         .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
         .sign(k, hashes.SHA256()))
    key.write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()))
    cert.write_bytes(c.public_bytes(serialization.Encoding.PEM))


def _make_with_openssl(cert: Path, key: Path) -> None:
    exe = shutil.which("openssl")
    if not exe:
        raise RuntimeError("HTTPS needs the 'cryptography' package or the openssl command to make a certificate.")
    cfg = cert.parent / "openssl.cnf"
    cfg.write_text("[req]\ndistinguished_name=dn\nprompt=no\nx509_extensions=ext\n"
                   "[dn]\nCN=localhost\nO=Steel Yield (this PC)\n"
                   "[ext]\nsubjectAltName=DNS:localhost,IP:127.0.0.1\nbasicConstraints=critical,CA:FALSE\n"
                   "extendedKeyUsage=serverAuth\n", encoding="utf-8")
    try:
        subprocess.run([exe, "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                        "-pkeyopt", "ec_param_enc:named_curve",
                        "-nodes", "-keyout", str(key), "-out", str(cert), "-days", str(DAYS),
                        "-config", str(cfg)], check=True, capture_output=True)
    finally:
        cfg.unlink(missing_ok=True)


def context(cert: Path, key: Path) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(str(cert), str(key))
    return ctx


def trust_on_windows(cert: Path) -> str | None:
    """Offer the certificate to the Windows user's trusted store, once. Returns what happened."""
    if sys.platform != "win32":
        return None
    mark = cert.parent / "trusted"
    if mark.exists():
        return None
    try:
        r = subprocess.run(["certutil", "-user", "-addstore", "Root", str(cert)], capture_output=True, text=True)
    except OSError as e:
        return f"could not add the certificate to Windows: {e}"
    mark.write_text("asked\n", encoding="utf-8")
    return "certificate trusted by Windows" if r.returncode == 0 else "certificate not trusted (declined)"
