"""Regression tests for persisted library settings and native HTTPS setup."""

import io
import os
import re
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from flask import Flask

from auth import install_auth
from host_settings import HostSettings, read_host_settings, ssl_context, validate_certificate


def certificate_for(hostname):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hostname)])
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(hostname)]), critical=False)
        .sign(key, hashes.SHA256())
    )
    return cert.public_bytes(serialization.Encoding.PEM), key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )


class HostConfiguration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cert, cls.key = certificate_for("reader.example.test")

    def setUp(self):
        root = Path(__file__).resolve().parents[1]
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "auth.sqlite3"
        self.library = Path(folder.name) / "Calibre Library"
        self.library.mkdir()
        with closing(sqlite3.connect(self.library / "metadata.db")) as db, db:
            db.execute("CREATE TABLE books (title TEXT)")
        self.app = Flask(__name__, template_folder=str(root / "templates"))
        self.app.config["DESKTOP_READER"] = True
        self.app.config["CALIBRE_ROOT"] = ""
        self.restarted = []
        self.app.extensions["restart_reader"] = lambda: self.restarted.append(True)
        self.app.extensions["restart_destination"] = lambda: read_host_settings(self.path).origin

        @self.app.get("/")
        def index():
            return "library"

        with patch.dict(os.environ, {
            "READER_MANAGED_HOST": "1", "READER_PUBLIC_URL": "", "READER_GOOGLE_CLIENT_ID": "",
            "READER_GOOGLE_CLIENT_SECRET": "", "READER_SETUP_TOKEN": "",
        }):
            install_auth(self.app, self.path)
        self.client = self.app.test_client()
        page = self.client.get("/auth/settings")
        self.csrf = re.search(rb'name="csrf_token" value="([^"]+)"', page.data)[1].decode()

    def test_calibre_folder_saves_without_restart(self):
        response = self.client.post("/auth/configuration", data={
            "csrf_token": self.csrf, "mode": "private", "library": str(self.library),
        })
        self.assertEqual(response.location, "/")
        self.assertEqual(read_host_settings(self.path), HostSettings(library=str(self.library.resolve())))
        self.assertEqual(self.app.config["CALIBRE_ROOT"], str(self.library.resolve()))
        self.assertFalse(self.restarted)

    def public_form(self, origin):
        return {
            "csrf_token": self.csrf, "mode": "public", "origin": origin, "library": str(self.library),
            "certificate": (io.BytesIO(self.cert), "server.pem"),
            "private_key": (io.BytesIO(self.key), "key.pem"),
            "username": "owner", "password": "very-long-test-password", "confirm_password": "very-long-test-password",
        }

    def test_public_settings_validate_certificate_and_create_owner(self):
        bad = self.client.post("/auth/configuration", data=self.public_form("https://wrong.example.test:8443"))
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(read_host_settings(self.path), HostSettings())
        good = self.client.post("/auth/configuration", data=self.public_form("https://reader.example.test:8443"))
        self.assertEqual(good.status_code, 200)
        self.assertIn(b"Restarting the reader", good.data)
        config = read_host_settings(self.path)
        self.assertEqual(config.origin, "https://reader.example.test:8443")
        self.assertEqual(config.certificate, self.cert)
        self.assertEqual(config.private_key, self.key)
        self.assertEqual(self.restarted, [True])
        # Reload the app as the launcher would after switching protocols.
        secure_app = Flask(__name__, template_folder=self.app.template_folder)
        with patch.dict(os.environ, {"READER_MANAGED_HOST": "1", "READER_PUBLIC_URL": "",
                                     "READER_GOOGLE_CLIENT_ID": "", "READER_GOOGLE_CLIENT_SECRET": ""}):
            install_auth(secure_app, self.path)

        @secure_app.get("/")
        def index():
            return "library"

        secure = secure_app.test_client()
        self.assertEqual(secure.get("/", base_url=config.origin).location, "/auth/login")
        self.assertEqual(secure.get("/", base_url=config.origin.replace("https:", "http:")).status_code, 400)

    def test_rejects_mismatched_private_key(self):
        _, other_key = certificate_for("reader.example.test")
        with self.assertRaises(ValueError):
            validate_certificate("https://reader.example.test", self.cert, other_key)
        self.assertIsNotNone(ssl_context(self.cert, self.key))

    def test_nonlocal_private_client_cannot_change_server(self):
        response = self.client.post("/auth/configuration", data=self.public_form("https://reader.example.test"),
                                    environ_overrides={"REMOTE_ADDR": "192.0.2.5"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(read_host_settings(self.path), HostSettings())


if __name__ == "__main__":
    unittest.main()
