"""Regression tests for the public-mode access boundary."""

import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask

from auth import install_auth
from reader_state import connect

ORIGIN = "https://reader.example.test"
BOOTSTRAP = "a-separate-setup-token-for-tests"
PASSWORD = "owner-password-for-tests"


class ReaderAuthentication(unittest.TestCase):
    def make_app(self, *, public=True, proxy=False, google=False, setup=True):
        root = Path(__file__).resolve().parents[1]
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / "auth.sqlite3"
        app = Flask(__name__, template_folder=str(root / "templates"), static_folder=str(root / "static"))
        app.testing = True
        env = {
            "READER_PUBLIC_URL": ORIGIN if public else "",
            "READER_TRUST_PROXY": "1" if proxy else "",
            "READER_SETUP_TOKEN": BOOTSTRAP if setup else "",
            "READER_GOOGLE_CLIENT_ID": "fake-id" if google else "",
            "READER_GOOGLE_CLIENT_SECRET": "fake-secret" if google else "",
        }
        with patch.dict(os.environ, env):
            install_auth(app, self.db)

        @app.get("/")
        def index():
            return "library"

        @app.get("/read/<int:book_id>")
        def reader(book_id):
            return "book"

        @app.get("/cover/<int:book_id>")
        def cover(book_id):
            return "cover"

        @app.get("/api/books/<int:book_id>/audio")
        def audio(book_id):
            return "audio"

        @app.post("/api/books/<int:book_id>/progress")
        def progress(book_id):
            return "", 204

        self.app = app
        return app.test_client()

    def get(self, client, path):
        return client.get(path, base_url=ORIGIN)

    def post(self, client, path, **data):
        return client.post(path, base_url=ORIGIN, data=data)

    def form_token(self, client, path):
        page = self.get(client, path)
        self.assertEqual(page.status_code, 200)
        return re.search(rb'name="csrf_token" value="([^"]+)"', page.data)[1].decode()

    def setup_owner(self, client):
        csrf = self.form_token(client, "/auth/setup")
        created = self.post(client, "/auth/setup", csrf_token=csrf, setup_token=BOOTSTRAP,
                            username="owner", password=PASSWORD, confirm_password=PASSWORD)
        self.assertEqual(created.location, "/auth/settings")
        cookie = created.headers["Set-Cookie"]
        for attribute in ("Secure", "HttpOnly", "SameSite=Lax"):
            self.assertIn(attribute, cookie)
        return created

    def test_private_mode_remains_available_on_http(self):
        client = self.make_app(public=False)
        self.assertEqual(client.get("/").data, b"library")
        self.assertEqual(client.get("/api/books/1/audio").data, b"audio")
        self.assertIn(b"Private network", client.get("/auth/settings").data)

    def test_public_mode_blocks_private_content_before_account_exists(self):
        client = self.make_app()
        self.assertEqual(self.get(client, "/").location, "/auth/login")
        self.assertEqual(self.get(client, "/read/1").location, "/auth/login")
        self.assertEqual(self.get(client, "/cover/1").location, "/auth/login")
        self.assertEqual(self.get(client, "/api/books/1/audio").status_code, 401)
        self.assertEqual(client.get("/", base_url=ORIGIN.replace("https:", "http:")).status_code, 400)
        self.assertEqual(self.get(client, "/auth/login").location, "/auth/setup")
        with self.get(client, "/static/manifest.webmanifest") as manifest:
            self.assertEqual(manifest.status_code, 200)

    def test_proxy_is_only_used_when_enabled(self):
        client = self.make_app(proxy=True)
        response = client.get("/", base_url=ORIGIN.replace("https:", "http:"),
                              headers={"X-Forwarded-Proto": "https", "X-Forwarded-For": "192.0.2.10"})
        self.assertEqual(response.location, "/auth/login")
        self.assertIn("max-age=", response.headers["Strict-Transport-Security"])

    def test_setup_token_csrf_and_password_hash(self):
        client = self.make_app()
        self.assertEqual(self.post(client, "/auth/setup", setup_token=BOOTSTRAP).status_code, 403)
        csrf = self.form_token(client, "/auth/setup")
        wrong = self.post(client, "/auth/setup", csrf_token=csrf, setup_token="wrong",
                          username="owner", password=PASSWORD, confirm_password=PASSWORD)
        self.assertEqual(wrong.status_code, 403)
        self.setup_owner(client)
        with connect(self.db) as db:
            password_hash = db.execute("SELECT password_hash FROM auth_owner").fetchone()[0]
        self.assertTrue(password_hash.startswith("scrypt:"))
        self.assertNotIn(PASSWORD, password_hash)
        self.assertEqual(self.get(client, "/auth/setup").location, "/auth/settings")
        self.assertEqual(self.get(client, "/api/books/1/audio").data, b"audio")
        self.assertEqual(self.get(client, "/cover/1").headers["Cache-Control"], "private, no-store")

    def test_login_return_path_csrf_and_session_revocation(self):
        client = self.make_app()
        self.setup_owner(client)
        current = self.form_token(client, "/auth/settings")
        self.assertEqual(self.post(client, "/api/books/1/progress").status_code, 403)
        self.assertEqual(client.post("/api/books/1/progress", base_url=ORIGIN,
                                     headers={"X-CSRF-Token": current}).status_code, 204)
        copied = client.get_cookie("epub_reader_session", domain="reader.example.test")
        self.assertEqual(self.post(client, "/auth/logout", csrf_token=current).status_code, 302)
        replay = self.app.test_client()
        replay.set_cookie(copied.key, copied.value, domain="reader.example.test")
        self.assertEqual(self.get(replay, "/api/books/1/audio").status_code, 401)
        self.get(client, "/read/1?resume=device")
        csrf = self.form_token(client, "/auth/login")
        rejected = self.post(client, "/auth/login", csrf_token=csrf, username="owner", password="wrong")
        self.assertEqual(rejected.status_code, 401)
        logged_in = self.post(client, "/auth/login", csrf_token=csrf, username="owner", password=PASSWORD)
        self.assertEqual(logged_in.location, "/read/1?resume=device")

    def test_password_change_revokes_sessions_on_other_devices(self):
        client = self.make_app()
        self.setup_owner(client)
        other = self.app.test_client()
        self.post(other, "/auth/login", csrf_token=self.form_token(other, "/auth/login"),
                  username="owner", password=PASSWORD)
        new = "different-owner-password"
        updated = self.post(client, "/auth/password", csrf_token=self.form_token(client, "/auth/settings"),
                            current_password=PASSWORD, password=new, confirm_password=new)
        self.assertEqual(updated.location, "/auth/settings")
        self.assertEqual(self.get(other, "/api/books/1/audio").status_code, 401)
        self.assertEqual(self.get(client, "/api/books/1/audio").status_code, 200)

    def test_failed_login_is_rate_limited(self):
        client = self.make_app()
        self.setup_owner(client)
        other = self.app.test_client()
        csrf = self.form_token(other, "/auth/login")
        for _ in range(8):
            response = self.post(other, "/auth/login", csrf_token=csrf, username="owner", password="wrong")
            self.assertEqual(response.status_code, 401)
        self.assertEqual(self.post(other, "/auth/login", csrf_token=csrf, username="owner",
                                   password=PASSWORD).status_code, 429)

    def test_google_linking_and_sign_in_require_owner_and_exact_subject(self):
        client = self.make_app(google=True)
        self.setup_owner(client)
        google = self.app.extensions["authlib.integrations.flask_client"].create_client("google")
        # Provider networking is mocked. Authlib verifies the token in production.
        with patch.object(google, "authorize_redirect", return_value="provider redirect") as redirect:
            linked = self.post(client, "/auth/google/link", csrf_token=self.form_token(client, "/auth/settings"),
                               current_password=PASSWORD)
            self.assertEqual(linked.data, b"provider redirect")
            redirect.assert_called_once_with(ORIGIN + "/auth/google/callback")
        with patch.object(google, "authorize_access_token", return_value={
            "userinfo": {"sub": "owner-google-id", "email_verified": True},
        }):
            self.assertEqual(self.get(client, "/auth/google/callback").location, "/auth/settings")
        guest = self.app.test_client()
        self.assertEqual(self.get(guest, "/auth/google/callback").status_code, 403)
        csrf = self.form_token(guest, "/auth/login")
        for subject, expected in [("guest-google-id", 403), ("owner-google-id", 302)]:
            with patch.object(google, "authorize_redirect", return_value="provider redirect"):
                self.post(guest, "/auth/google/login", csrf_token=csrf)
            with patch.object(google, "authorize_access_token", return_value={
                "userinfo": {"sub": subject, "email_verified": True},
            }):
                self.assertEqual(self.get(guest, "/auth/google/callback").status_code, expected)
        self.assertEqual(self.get(guest, "/api/books/1/audio").status_code, 200)


if __name__ == "__main__":
    unittest.main()
