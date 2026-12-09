"""Owner authentication for the optional public-facing reader."""

import hashlib
import hmac
import os
import re
import secrets
import time
from datetime import timedelta
from urllib.parse import urlsplit

from authlib.integrations.base_client import OAuthError
from authlib.integrations.flask_client import OAuth
from joserfc.errors import JoseError
from flask import Blueprint, abort, g, jsonify, redirect, render_template, request, session, url_for
from requests import RequestException
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

from host_settings import (PEM_LIMIT, HostSettings, https_origin, read_host_settings,
                           validate_certificate, validate_library, write_host_settings)
from reader_state import connect

SESSION_SECONDS = 14 * 24 * 60 * 60
ATTEMPT_WINDOW = 15 * 60
ATTEMPT_LIMIT = 8


def equal(left, right):
    """Compare form secrets without leaking differences in their contents."""
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def password_form(form):
    password = form.get("password", "")
    if not 12 <= len(password) <= 256:
        return None, "Use a password of 12–256 characters."
    if password != form.get("confirm_password"):
        return None, "The passwords do not match."
    return password, None


def install_auth(app, state_path):
    """Register access routes and enforce authentication before private data is served."""
    managed = os.environ.get("READER_MANAGED_HOST") == "1"
    desktop = app.config.get("DESKTOP_READER", False)
    stored = read_host_settings(state_path) if managed else HostSettings()
    if stored.library:
        app.config["CALIBRE_ROOT"] = stored.library
    proxy_url = os.environ.get("READER_PUBLIC_URL", "").strip().rstrip("/")
    public_url = proxy_url or stored.origin
    public = bool(public_url)
    if desktop and not public:
        # The standalone private listener is loopback-only. Reject DNS rebinding hosts.
        app.config["TRUSTED_HOSTS"] = ["127.0.0.1", "localhost"]
    if public:
        origin = urlsplit(public_url)
        if (
            origin.scheme != "https" or not origin.hostname or origin.username
            or origin.password or origin.path or origin.query or origin.fragment
        ):
            raise ValueError("READER_PUBLIC_URL must be an HTTPS origin, such as https://reader.example.com")
        app.config["TRUSTED_HOSTS"] = [origin.hostname]
        if os.environ.get("READER_TRUST_PROXY") == "1":
            # Only enable this when the app port is reachable from the trusted proxy alone.
            app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)

    setup_token = os.environ.get("READER_SETUP_TOKEN", "")
    if setup_token and len(setup_token) < 24:
        raise ValueError("READER_SETUP_TOKEN must be at least 24 characters")
    state_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.close(os.open(state_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except FileExistsError:
        pass
    with connect(state_path) as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS auth_settings (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                session_key TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS auth_owner (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                username TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                google_subject TEXT UNIQUE
            );
            CREATE TABLE IF NOT EXISTS auth_sessions (
                id TEXT PRIMARY KEY,
                expires INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS auth_attempts (
                client TEXT NOT NULL,
                attempted INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS auth_attempts_client ON auth_attempts(client, attempted);
        """)
        db.execute("INSERT OR IGNORE INTO auth_settings VALUES (1, ?)", (secrets.token_hex(32),))
        app.secret_key = db.execute("SELECT session_key FROM auth_settings WHERE id = 1").fetchone()[0]
    app.config.update(
        SESSION_COOKIE_NAME="epub_reader_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=public,
        PERMANENT_SESSION_LIFETIME=timedelta(seconds=SESSION_SECONDS),
        SESSION_REFRESH_EACH_REQUEST=False,
        MAX_CONTENT_LENGTH=2 * PEM_LIMIT + 16384 if managed else 8192,
        MAX_FORM_MEMORY_SIZE=65536,
        MAX_FORM_PARTS=20,
    )

    google_id = os.environ.get("READER_GOOGLE_CLIENT_ID", "")
    google_secret = os.environ.get("READER_GOOGLE_CLIENT_SECRET", "")
    if bool(google_id) != bool(google_secret) or (google_id and not public):
        raise ValueError("Google sign-in requires both Google client variables and READER_PUBLIC_URL")
    google = None
    if google_id:
        oauth = OAuth(app)
        google = oauth.register(
            name="google",
            client_id=google_id,
            client_secret=google_secret,
            server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
            client_kwargs={"scope": "openid email", "code_challenge_method": "S256", "default_timeout": 15},
        )

    auth = Blueprint("auth", __name__, url_prefix="/auth")

    def csrf_token():
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(32)
        return session["csrf"]

    def can_manage():
        return g.signed_in or (managed and not public and desktop and request.remote_addr in {"127.0.0.1", "::1"})

    def check_csrf():
        token = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token", "")
        if not token or not equal(token, session.get("csrf", "")):
            if request.path.startswith("/api/"):
                return jsonify(error="Session changed. Reload the page and try again."), 403
            abort(403)
        return None

    def signed_in():
        session_id = session.get("auth_id")
        if not session_id:
            return False
        with connect(state_path) as db:
            return db.execute(
                "SELECT 1 FROM auth_sessions WHERE id = ? AND expires > ?",
                (session_id, int(time.time())),
            ).fetchone() is not None

    def start_session(*, password_hash=None, google_subject=None):
        destination = session.pop("return_to", None)
        current = session.get("auth_id", "")
        session.clear()
        session.permanent = True
        session_id = secrets.token_urlsafe(32)
        now = int(time.time())
        with connect(state_path) as db:
            db.execute("DELETE FROM auth_sessions WHERE expires <= ? OR id = ?", (now, current))
            # A concurrent password change or unlink must not allow a stale login.
            owner = db.execute("SELECT password_hash, google_subject FROM auth_owner WHERE id = 1").fetchone()
            if (
                owner is None
                or (password_hash is not None and owner["password_hash"] != password_hash)
                or (google_subject is not None and owner["google_subject"] != google_subject)
            ):
                return url_for("auth.login")
            db.execute("INSERT INTO auth_sessions VALUES (?, ?)", (session_id, now + SESSION_SECONDS))
        session["auth_id"] = session_id
        return destination or url_for("index")

    def claim_attempt():
        """Reserve an attempt before hashing so simultaneous requests share a limit."""
        now = int(time.time())
        key = hashlib.sha256((request.remote_addr or "unknown").encode()).hexdigest()
        with connect(state_path) as db:
            db.execute("DELETE FROM auth_attempts WHERE attempted <= ?", (now - ATTEMPT_WINDOW,))
            attempts = db.execute(
                "SELECT count(*) FROM auth_attempts WHERE client = ?", (key,)
            ).fetchone()[0]
            if attempts >= ATTEMPT_LIMIT:
                return None
            db.execute("INSERT INTO auth_attempts VALUES (?, ?)", (key, now))
        return key

    @app.context_processor
    def auth_context():
        return {"reader_csrf": csrf_token, "reader_signed_in": getattr(g, "signed_in", False)}

    @app.before_request
    def gate():
        if public and not request.is_secure:
            abort(400, "Open the reader through its HTTPS reverse proxy.")
        if request.endpoint == "static":
            return None
        with connect(state_path) as db:
            g.owner = db.execute("SELECT * FROM auth_owner WHERE id = 1").fetchone()
        if g.owner is not None and not public and not desktop:
            abort(503, "Public access is configured. Restore the READER_PUBLIC_URL setting.")
        g.signed_in = public and g.owner is not None and signed_in()
        g.protected = public or (not desktop and g.owner is not None)
        public_endpoints = {
            "auth.login", "auth.setup", "auth.google_login", "auth.google_callback",
        }
        if g.protected and not g.signed_in and request.endpoint not in public_endpoints:
            if request.path.startswith("/api/"):
                return jsonify(error="Sign-in required."), 401
            if request.endpoint in {"index", "reader"}:
                args = dict(request.view_args or {})
                if request.endpoint == "reader" and request.args.get("resume") == "device":
                    args["resume"] = "device"
                session["return_to"] = url_for(request.endpoint, **args)
            return redirect(url_for("auth.login"))
        if request.method == "POST" and request.blueprint == "auth":
            return check_csrf()
        if g.protected and request.method in {"POST", "DELETE"} and request.path.startswith("/api/"):
            return check_csrf()
        return None

    @app.after_request
    def protect_response(response):
        if public and request.is_secure:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        if (getattr(g, "protected", False) or request.blueprint == "auth") and request.endpoint != "static":
            response.headers["Cache-Control"] = "private, no-store"
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
        return response

    def access_page(error=None, status=200, setup=False, notice=None):
        saved = read_host_settings(state_path) if managed else stored
        return render_template(
            "access.html", public=public, owner=g.owner if public else None, setup=setup,
            can_setup=bool(setup_token), google_ready=google is not None, error=error,
            owner_exists=g.owner is not None,
            managed=managed, desktop=desktop, proxy_url=proxy_url, stored=saved,
            require_setup_token=managed and not can_manage(), notice=notice,
            library=app.config.get("CALIBRE_ROOT", ""),
            model_status=app.extensions.get("model_status", lambda: "")(),
            restart_pending=managed and not proxy_url and saved.origin != public_url,
        ), status

    def login_page(error=None, status=200):
        return render_template(
            "login.html", error=error, google_linked=bool(google and g.owner["google_subject"])
        ), status

    @auth.get("/settings")
    def settings():
        if public and not g.owner:
            return redirect(url_for("auth.setup"))
        return access_page()

    @auth.post("/configuration")
    def configuration():
        if not managed:
            abort(404)
        if not can_manage():
            if not setup_token or claim_attempt() is None or not equal(request.form.get("setup_token", ""), setup_token):
                return access_page("Enter the setup token to change the server configuration.", 403)
        old = read_host_settings(state_path)
        owner_credentials = None
        try:
            library = validate_library(request.form.get("library", ""))
            if proxy_url:
                new = HostSettings(library, old.origin, old.certificate, old.private_key)
            elif request.form.get("mode") == "private":
                if public and not desktop:
                    raise ValueError("Remove public routing before switching a Docker install back to private mode.")
                new = HostSettings(library)
            elif request.form.get("mode") == "public":
                origin = https_origin(request.form.get("origin", ""))
                cert = request.files.get("certificate")
                key = request.files.get("private_key")
                certificate = cert.stream.read(PEM_LIMIT + 1) if cert and cert.filename else old.certificate
                private_key = key.stream.read(PEM_LIMIT + 1) if key and key.filename else old.private_key
                if bool(cert and cert.filename) != bool(key and key.filename):
                    raise ValueError("Upload both the PEM certificate chain and matching private key together.")
                validate_certificate(origin, certificate, private_key)
                if not g.owner:
                    username = request.form.get("username", "").strip()
                    password, error = password_form(request.form)
                    if error:
                        raise ValueError(error)
                    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", username):
                        raise ValueError("Enter a username with letters, numbers, dots, underscores, or hyphens.")
                    owner_credentials = (username, generate_password_hash(password))
                new = HostSettings(library, origin, certificate, private_key)
            else:
                raise ValueError("Select private network or public HTTPS mode.")
        except (ValueError, OSError) as error:
            return access_page(str(error), 400)

        with connect(state_path) as db:
            if owner_credentials:
                db.execute(
                    "INSERT OR IGNORE INTO auth_owner(id, username, password_hash) VALUES (1, ?, ?)",
                    owner_credentials,
                )
            write_host_settings(db, new)
        app.config["CALIBRE_ROOT"] = new.library
        if (old.origin, old.certificate, old.private_key) != (new.origin, new.certificate, new.private_key):
            if "restart_reader" in app.extensions:
                app.extensions["restart_reader"]()
                return render_template("restart.html", destination=app.extensions["restart_destination"]())
            return access_page(notice="Settings saved. Restart the reader to apply the network and certificate changes.")
        return redirect(url_for("index"))

    @auth.post("/restart")
    def restart():
        if not can_manage() or "restart_reader" not in app.extensions:
            abort(403)
        app.extensions["restart_reader"]()
        return render_template("restart.html", destination=app.extensions["restart_destination"]())

    @auth.post("/stop")
    def stop():
        if not desktop or not can_manage() or "stop_reader" not in app.extensions:
            abort(403)
        app.extensions["stop_reader"]()
        return render_template("error.html", message="Reader stopped. Open Epub Reader to start it again.")

    @auth.route("/setup", methods=["GET", "POST"])
    def setup():
        if not public and desktop:
            return redirect(url_for("auth.settings"))
        if g.owner:
            return redirect(url_for("auth.settings"))
        if not public:
            return redirect(url_for("auth.settings"))
        if request.method == "GET":
            return access_page(setup=True)
        if not setup_token:
            abort(403)
        attempt = claim_attempt()
        if attempt is None:
            return access_page("Too many attempts. Try again in 15 minutes.", 429, setup=True)
        if not equal(request.form.get("setup_token", ""), setup_token):
            return access_page("The setup token is incorrect.", 403, setup=True)
        username = request.form.get("username", "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", username):
            return access_page("Use letters, numbers, dots, underscores, or hyphens for the username.", 400, setup=True)
        password, error = password_form(request.form)
        if error:
            return access_page(error, 400, setup=True)
        password_hash = generate_password_hash(password)
        with connect(state_path) as db:
            created = db.execute(
                "INSERT OR IGNORE INTO auth_owner(id, username, password_hash) VALUES (1, ?, ?)",
                (username, password_hash),
            ).rowcount
            if created:
                db.execute("DELETE FROM auth_attempts WHERE client = ?", (attempt,))
        if not created:
            return redirect(url_for("auth.login"))
        start_session(password_hash=password_hash)
        return redirect(url_for("auth.settings"))

    @auth.route("/login", methods=["GET", "POST"])
    def login():
        if not public and desktop:
            return redirect(url_for("index"))
        if g.signed_in:
            return redirect(url_for("index"))
        if not g.owner:
            return redirect(url_for("auth.setup") if public else url_for("index"))
        if request.method == "GET":
            return login_page()
        attempt = claim_attempt()
        if attempt is None:
            return login_page("Too many attempts. Try again in 15 minutes.", 429)
        username = request.form.get("username", "")
        password = request.form.get("password", "")
        valid_password = len(password) <= 256 and check_password_hash(g.owner["password_hash"], password)
        if not (valid_password and equal(username, g.owner["username"])):
            return login_page("Username or password is incorrect.", 401)
        with connect(state_path) as db:
            db.execute("DELETE FROM auth_attempts WHERE client = ?", (attempt,))
        return redirect(start_session(password_hash=g.owner["password_hash"]))

    @auth.post("/logout")
    def logout():
        with connect(state_path) as db:
            db.execute("DELETE FROM auth_sessions WHERE id = ?", (session.get("auth_id", ""),))
        session.clear()
        return redirect(url_for("auth.login"))

    @auth.post("/password")
    def change_password():
        if not g.signed_in:
            abort(403)
        attempt = claim_attempt()
        if attempt is None:
            return access_page("Too many attempts. Try again in 15 minutes.", 429)
        current = request.form.get("current_password", "")
        if len(current) > 256 or not check_password_hash(g.owner["password_hash"], current):
            return access_page("The current password is incorrect.", 400)
        password, error = password_form(request.form)
        if error:
            return access_page(error, 400)
        password_hash = generate_password_hash(password)
        with connect(state_path) as db:
            updated = db.execute(
                "UPDATE auth_owner SET password_hash = ? WHERE id = 1 AND password_hash = ?",
                (password_hash, g.owner["password_hash"]),
            ).rowcount
            if updated:
                db.execute("DELETE FROM auth_sessions")
                db.execute("DELETE FROM auth_attempts WHERE client = ?", (attempt,))
        if not updated:
            return redirect(url_for("auth.login"))
        start_session(password_hash=password_hash)
        return redirect(url_for("auth.settings"))

    def google_start(intent):
        if google is None:
            abort(404)
        session["google_intent"] = intent
        try:
            return google.authorize_redirect(public_url + url_for("auth.google_callback"))
        except (OAuthError, RequestException, ValueError):
            session.pop("google_intent", None)
            message = "Google sign-in is temporarily unavailable. You can use your password."
            return access_page(message, 502) if intent == "link" else login_page(message, 502)

    @auth.post("/google/login")
    def google_login():
        if not g.owner or not g.owner["google_subject"]:
            abort(404)
        return google_start("login")

    @auth.post("/google/link")
    def google_link():
        if not g.signed_in:
            abort(403)
        current = request.form.get("current_password", "")
        attempt = claim_attempt()
        if attempt is None:
            return access_page("Too many attempts. Try again in 15 minutes.", 429)
        if len(current) > 256 or not check_password_hash(g.owner["password_hash"], current):
            return access_page("The current password is incorrect.", 400)
        with connect(state_path) as db:
            db.execute("DELETE FROM auth_attempts WHERE client = ?", (attempt,))
        return google_start("link")

    @auth.post("/google/unlink")
    def google_unlink():
        if not g.signed_in:
            abort(403)
        with connect(state_path) as db:
            db.execute("UPDATE auth_owner SET google_subject = NULL WHERE id = 1")
            db.execute("DELETE FROM auth_sessions")
        start_session()
        return redirect(url_for("auth.settings"))

    @auth.get("/google/callback")
    def google_callback():
        intent = session.pop("google_intent", None)
        if google is None or g.owner is None or intent not in {"login", "link"}:
            abort(403)
        if intent == "link" and not g.signed_in:
            abort(403)
        try:
            # Authlib checks the state, nonce, issuer, audience, and ID token signature.
            user = google.authorize_access_token().get("userinfo") or {}
        except (OAuthError, JoseError, RequestException, ValueError):
            user = {}
        subject = user.get("sub")
        valid = isinstance(subject, str) and 1 <= len(subject) <= 255 and user.get("email_verified") is True
        if intent == "link":
            if not valid:
                return access_page("Google could not verify that account. Try again.", 403)
            with connect(state_path) as db:
                updated = db.execute("""
                    UPDATE auth_owner SET google_subject = ? WHERE id = 1 AND EXISTS (
                        SELECT 1 FROM auth_sessions WHERE id = ? AND expires > ?
                    )
                """, (subject, session.get("auth_id"), int(time.time()))).rowcount
            if not updated:
                return redirect(url_for("auth.login"))
            return redirect(url_for("auth.settings"))
        if not valid or not equal(subject, g.owner["google_subject"] or ""):
            return login_page("This Google account isn’t linked to the reader.", 403)
        return redirect(start_session(google_subject=subject))

    app.register_blueprint(auth)
