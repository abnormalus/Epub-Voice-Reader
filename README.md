# Epub Voice Reader

A self-hosted web app for browsing a Calibre library and listening to EPUBs
with Kokoro. Michael is the default voice. The Voice menu lists all voices
in the installed pack. Open **Preferences** on the library home page to
choose a default voice and an accent color. Preferences are saved per
browser. Books with saved progress resume using their saved voice.

## Unraid setup

Use the Calibre folder that directly contains `metadata.db` and the author's
book folders. The app reads this library through a read-only mount. Progress
and bookmarks are saved in a separate SQLite database under `/data`. Everyone
who uses this LAN instance shares that reading state.

Put the Kokoro assets in `models/`. On a fresh install, download them once
from the upstream release:

```sh
mkdir -p models reader-data
curl -fL https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/kokoro-v1.0.onnx -o models/kokoro-v1.0.onnx
curl -fL https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/voices-v1.0.bin -o models/voices-v1.0.bin
```

From the source folder, build the image and start the container. Change the
host library path if your Calibre folder is elsewhere.

```sh
mkdir -p reader-data
docker build -t kokoro-reader .
docker run -d --name kokoro-reader --restart unless-stopped \
  --cpus=0.75 -p 8085:8080 \
  -v "$PWD/models:/models:ro" \
  -v "/mnt/user/Books:/library:ro" \
  -v "$PWD/reader-data:/data" \
  kokoro-reader
```

Open `http://<Unraid-IP>:8085` on your LAN. This build exposes a shared
library and reading state without login, so keep it on a trusted network.

Search covers Calibre titles, authors, tags, and a text or enumeration custom
column named Genre or Genres, if present. The Author and Genre or tag filters
can be combined with search. The library lists books with an EPUB format.

In the reader, **Find ahead in book** searches chapter titles and the EPUB
text from your listening position. Open a match to jump to that passage.
Try a chapter title or words you expect near the start of the story to
skip front matter.

The player follows the EPUB table of contents, autosaves progress, and loads
the saved position when a book is reopened. If the browser blocks autoplay,
press Play. Use Restart book, Restart chapter, or the 30-second jump buttons
to navigate independently of clip boundaries. The player keeps recent audio
for backward jumps during connection interruptions. You can also save, open,
or delete named bookmarks. The browser keeps a rolling buffer around the playhead, targeting two minutes
behind and five minutes ahead. It drops clips outside that window and
refills when it can reach Unraid. A clip crossing an edge is kept whole.
Resume position is stored on the server, with a browser copy for connection
interruptions. Bookmarks require a connection to save or delete.

Kokoro runs with one ONNX CPU thread. Docker's `--cpus=0.75` caps the container
at 75% of one logical CPU. If synthesis falls behind playback, increase that
budget. This build uses English pronunciation, including for voice styles
trained in other languages.

After a rebuild, remove the previous container with `docker rm -f kokoro-reader`
before repeating the run command. Keep the `reader-data/` mount to retain
progress and bookmarks. Use `docker logs kokoro-reader` to inspect startup.

## Publishing on Docker Hub

Create a public Docker Hub repository named `epub-voice-reader`. In GitHub
Actions settings, set the repository variable `DOCKERHUB_USERNAME` and the
repository secret `DOCKERHUB_TOKEN` with Docker Hub write access. Run the
**Publish to Docker Hub** workflow from the Actions tab on `main`.

The workflow publishes a Linux x86-64 image. To install it, use
`<dockerhub-username>/epub-voice-reader:latest` in place of `kokoro-reader`
in the run command. The model, Calibre library, and reader data mounts are
still required.
