# Developer guide

## Code map

| Path | Responsibility |
| --- | --- |
| `reader_server.py`, `host_settings.py` | Standalone and Docker server, first-run model setup, and certificate-backed hosting settings |
| `auth.py` | Public mode, owner login, CSRF, and optional Google OpenID Connect |
| `player.py` | Flask routes, EPUB passage construction, Kokoro inference, and request validation |
| `library.py` | Opens Calibre's SQLite database read-only, builds catalogue queries, and resolves files inside the library root |
| `reader_state.py` | Stores bookmarks and progress in the app's SQLite database |
| `kokoro_test.py` | Parses EPUB package metadata, follows the spine, reads EPUB 2 and 3 navigation, and includes a standalone narration benchmark |
| `templates/`, `static/reader.css` | Server-rendered pages and responsive system light/dark styles |
| `static/player.js`, `static/navigation.js` | Audio fetching, buffering, jumps, bookmarks, and browser-side progress |
| `static/preferences.js`, `static/device.js` | Device-local cookies for default voice, accent, and recent listening positions |
| `Dockerfile`, `compose.yaml` | Runtime image and a three-mount local deployment |

## How playback works

The catalogue uses Calibre book IDs to look up files and Calibre UUIDs to
associate saved progress and bookmarks with a book. The EPUB's spine determines
reading order. Navigation entries are mapped to passage starts. The server
splits prose into short clips, using nearby sentence endings when possible.
In-book search stitches the text back together so a phrase can cross a clip
boundary. A match starts playback at the beginning of the matching clip.

The browser requests WAV clips from the book's audio endpoint. The server
serializes ONNX inference and caches a limited number of generated clips by
text and voice. The browser retains whole clips in a rolling window around
the current position and revokes blob URLs as clips fall out of view. When
the connection is lost, buffered audio remains playable until it runs out.

A saved position includes a clip index, an offset in seconds, and the voice
used for that clip. Changing voice starts the current clip again because
its duration can vary across voices. Progress is copied to browser storage
during playback. The server rejects older timestamps so a delayed request
does not overwrite a newer save. Bookmarks are stored separately from
progress and can be modified while connected.

## Local checks

Use a disposable `READER_DATA_DIR` and a readable test Calibre library. The app
does not create a Calibre library. You can point it at an existing one for
a read-only smoke test.

```sh
sh scripts/download-models.sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
CALIBRE_DIR=/path/to/library MODEL_DIR="$PWD/models" READER_DATA_DIR="$(mktemp -d)" \
  .venv/bin/python -c 'from player import app; app.run(host="127.0.0.1", port=8080)'
```

Open `http://127.0.0.1:8080`, filter the catalogue, and open a book. Confirm
that narration plays, the chapter jump and forward search work, a saved
bookmark can be reopened, and a page reload resumes playback at the saved
position. Try both a phone-width viewport and the browser's light/dark setting.

The standalone benchmark takes an EPUB path and produces one WAV, without
starting the app:

```sh
.venv/bin/python kokoro_test.py /path/to/sample.epub --voice am_michael
```

Run the authentication regression tests with
`.venv/bin/python -m unittest discover -s tests`. They use a temporary database
and mock Google network calls. Follow the [public hosting guide](public-access.md)
to test a live proxy and Google OAuth client.

Before releasing an image, build and start it using the three documented
mounts. Check that the catalogue and playback work while the library and
models are mounted read-only.
