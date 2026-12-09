"""Launch the reader in Docker or as a standalone desktop/background service."""

import argparse
import hashlib
import importlib
import logging
import os
import shutil
import signal
import ssl
import sys
import tempfile
import threading
import webbrowser
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen

import certifi
from cheroot.ssl.builtin import BuiltinSSLAdapter
from cheroot.wsgi import Server

from host_settings import HostSettings, read_host_settings, validate_library, write_host_settings
from reader_state import connect

MODEL_RELEASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/"
MODEL_FILES = {
    "kokoro-v1.0.onnx": "beb0d1848dee9a49da392cc3df26958d46cfa35d321edf434f52949153f0df3a",
    "voices-v1.0.bin": "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
}
logger = logging.getLogger("reader")


def data_directory(container):
    if "READER_DATA_DIR" in os.environ:
        return Path(os.environ["READER_DATA_DIR"]).expanduser().resolve()
    if container:
        return Path("/data")
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Epub Reader"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Epub Reader"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "epub-reader"


def model_status(models):
    if all((models / name).is_file() for name in MODEL_FILES):
        return ""
    return "Narration files are being prepared. If they stay unavailable, check the reader log."


def install_models(models):
    """Download missing files once, verifying each SHA-256 before making it available."""
    try:
        models.mkdir(parents=True, exist_ok=True)
        for name, expected in MODEL_FILES.items():
            destination = models / name
            if destination.is_file():
                continue
            with tempfile.TemporaryDirectory(prefix=".download-", dir=models) as folder:
                temporary = Path(folder) / name
                with (urlopen(MODEL_RELEASE + name, timeout=60,
                              context=ssl.create_default_context(cafile=certifi.where())) as source,
                      temporary.open("wb") as output):
                    shutil.copyfileobj(source, output)
                with temporary.open("rb") as downloaded:
                    if hashlib.file_digest(downloaded, "sha256").hexdigest() != expected:
                        raise ValueError(f"Checksum mismatch for {name}")
                temporary.replace(destination)
            logger.info("Downloaded and verified %s", name)
    except (OSError, ValueError) as error:
        logger.error("Could not prepare narration files: %s", error)


@contextmanager
def embedded_tls(settings):
    if not settings.origin:
        yield None
        return
    with tempfile.TemporaryDirectory(prefix="epub-reader-tls-") as folder:
        certificate = Path(folder) / "certificate.pem"
        key = Path(folder) / "private-key.pem"
        certificate.write_bytes(settings.certificate)
        with os.fdopen(os.open(key, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as output:
            output.write(settings.private_key)
        adapter = BuiltinSSLAdapter(str(certificate), str(key), private_key_password="")
        adapter.context.minimum_version = ssl.TLSVersion.TLSv1_2
        yield adapter


def listen_address(settings, args):
    origin = urlsplit(settings.origin) if settings.origin else None
    if args.container:
        return ("0.0.0.0", args.port or 8080)
    if origin:
        return ("0.0.0.0", origin.port or 443)
    return ("127.0.0.1", args.port or 8085)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--container", action="store_true")
    parser.add_argument("--no-browser", action="store_true", help="Run as a background service")
    parser.add_argument("--port", type=int, choices=range(1, 65536), metavar="PORT")
    parser.add_argument("--configure-library", metavar="PATH", help="Set the library path and exit")
    parser.add_argument("--check", action="store_true", help="Verify packaged runtime and templates, then exit")
    args = parser.parse_args()
    data = data_directory(args.container)
    data.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.environ["READER_DATA_DIR"] = str(data)
    os.environ["READER_MANAGED_HOST"] = "1"
    if not args.container:
        os.environ["READER_DESKTOP"] = "1"
    models = Path(os.environ.setdefault("MODEL_DIR", str(data / "models") if not args.container else "/models"))
    handler = logging.StreamHandler() if args.container else logging.FileHandler(data / "reader.log")
    logging.basicConfig(level=logging.INFO, handlers=[handler], format="%(asctime)s %(levelname)s %(message)s")

    import player

    auth_path = data / "auth.sqlite3"
    if args.check:
        player.app.jinja_env.get_template("access.html")
        player.app.jinja_env.get_template("player.html")
        if not (Path(player.app.static_folder) / "manifest.webmanifest").is_file():
            raise RuntimeError("Packaged static files were not found.")
        if all((models / name).is_file() for name in MODEL_FILES):
            samples, _ = player.speech_engine().create("Epub Reader is ready.", voice="am_michael", lang="en-us")
            if not len(samples):
                raise RuntimeError("Packaged Kokoro produced no audio.")
        return 0

    if args.configure_library:
        library = validate_library(args.configure_library)
        settings = read_host_settings(auth_path)
        with connect(auth_path) as db:
            write_host_settings(db, HostSettings(library, settings.origin, settings.certificate, settings.private_key))
        return 0

    if not args.container and model_status(models):
        threading.Thread(target=install_models, args=(models,), daemon=True).start()

    while True:
        settings = read_host_settings(auth_path)
        # An explicitly configured TLS reverse proxy owns TLS termination.
        if os.environ.get("READER_PUBLIC_URL"):
            settings = HostSettings(settings.library)
        bind = listen_address(settings, args)
        local_url = settings.origin or f"http://127.0.0.1:{bind[1]}"
        app = player.app
        restart = threading.Event()

        def destination():
            next_settings = read_host_settings(auth_path)
            return (os.environ.get("READER_PUBLIC_URL") or next_settings.origin
                    or f"http://127.0.0.1:{args.port or (8080 if args.container else 8085)}")

        with embedded_tls(settings) as tls:
            server = Server(bind, app, numthreads=4, timeout=30, shutdown_timeout=8)
            if tls is not None:
                server.ssl_adapter = tls

            def restart_reader():
                if not restart.is_set():
                    restart.set()
                    threading.Timer(0.5, server.stop).start()

            app.extensions["restart_reader"] = restart_reader
            app.extensions["stop_reader"] = lambda: threading.Timer(0.5, server.stop).start()
            app.extensions["restart_destination"] = destination
            app.extensions["model_status"] = lambda: model_status(models)
            signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.stop).start())
            server.prepare()
            logger.info("Reader listening on %s:%s", *bind)
            if not (args.no_browser or args.container):
                threading.Timer(0.2, webbrowser.open, args=(local_url,)).start()
            try:
                server.serve()
            except KeyboardInterrupt:
                pass
            finally:
                server.stop()
        if not restart.is_set():
            return 0
        player = importlib.reload(player)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        logger.exception("Reader failed to start")
        raise
