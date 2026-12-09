"""Reader-managed library location and certificate settings."""

import os
import sqlite3
import ssl
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from cryptography import x509

from library import catalogue
from reader_state import connect

PEM_LIMIT = 128 * 1024


@dataclass(frozen=True)
class HostSettings:
    library: str = ""
    origin: str = ""
    certificate: bytes = b""
    private_key: bytes = b""


def read_host_settings(path):
    if not path.exists():
        return HostSettings()
    with connect(path) as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS reader_host (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                library TEXT NOT NULL,
                origin TEXT NOT NULL,
                certificate BLOB NOT NULL,
                private_key BLOB NOT NULL
            )
        """)
        record = db.execute("SELECT library, origin, certificate, private_key FROM reader_host").fetchone()
    return HostSettings(*record) if record else HostSettings()


def write_host_settings(db, settings):
    db.execute("""
        INSERT INTO reader_host VALUES (1, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET library=excluded.library, origin=excluded.origin,
            certificate=excluded.certificate, private_key=excluded.private_key
    """, (settings.library, settings.origin, settings.certificate, settings.private_key))


def validate_library(value):
    path = Path(value).expanduser()
    if not value or not path.is_absolute() or not (path / "metadata.db").is_file():
        raise ValueError("Choose the full Calibre folder path that contains metadata.db.")
    path = path.resolve()
    try:
        with catalogue(path) as db:
            db.execute("SELECT title FROM books LIMIT 1").fetchone()
    except (OSError, ValueError, sqlite3.Error) as error:
        raise ValueError("The reader could not open metadata.db as a Calibre library.") from error
    return str(path)


def https_origin(value):
    origin = value.strip().rstrip("/")
    parsed = urlsplit(origin)
    try:
        port = parsed.port
    except ValueError as error:
        raise ValueError("Enter a valid HTTPS address and port.") from error
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or parsed.path or parsed.query or parsed.fragment or port == 0
            or any(character.isspace() for character in origin)):
        raise ValueError("Use an HTTPS address such as https://reader.example.com:8443.")
    return origin


def ssl_context(certificate, private_key):
    """Load PEM data without retaining separate files or prompting for a passphrase."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    with tempfile.TemporaryDirectory(prefix="epub-reader-tls-") as folder:
        paths = [Path(folder) / name for name in ("certificate.pem", "private-key.pem")]
        for path, data in zip(paths, (certificate, private_key)):
            with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as handle:
                handle.write(data)
        context.load_cert_chain(*paths, password="")
    return context


def validate_certificate(origin, certificate, private_key):
    if not (0 < len(certificate) <= PEM_LIMIT and 0 < len(private_key) <= PEM_LIMIT):
        raise ValueError("Upload a PEM certificate chain and private key, each no larger than 128 KiB.")
    try:
        leaf = x509.load_pem_x509_certificates(certificate)[0]
        ssl_context(certificate, private_key)
    except (ValueError, OSError, IndexError) as error:
        raise ValueError("Use a valid PEM certificate chain and its matching, unencrypted PEM key.") from error
    now = datetime.now(timezone.utc)
    if not leaf.not_valid_before_utc <= now < leaf.not_valid_after_utc:
        raise ValueError("The certificate is expired or not yet valid.")
    hostname = urlsplit(origin).hostname
    try:
        san = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound as error:
        raise ValueError("The certificate needs a subject alternative name matching your HTTPS address.") from error
    names = san.get_values_for_type(x509.DNSName)
    ips = san.get_values_for_type(x509.IPAddress)
    if hostname not in {str(ip) for ip in ips} and not any(
        name.lower() == hostname
        or (name.startswith("*.") and hostname.count(".") == name.count(".")
            and hostname.endswith(name[1:].lower()))
        for name in names
    ):
        raise ValueError("The certificate does not cover the hostname you entered.")
