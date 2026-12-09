# Epub Voice Reader

Browse your Calibre library and listen to EPUBs with local Kokoro narration.
The browser player supports chapter navigation, search within a book,
bookmarks, and automatic resume.

## Windows and Mac

The [standalone installers](https://github.com/abnormalus/Epub-Voice-Reader/releases)
run without Docker or Unraid. The Windows setup prompts for the Calibre folder
and offers startup at sign-in. The Mac DMG asks for the library on first launch.
See [Standalone installation and services](docs/desktop.md) for setup and
background operation on either platform.

## Mac batch export for Audiobookshelf

Use the **EPUB Audiobook Exporter** window on an Apple Silicon Mac to convert
folders of EPUBs into chaptered M4B audiobooks with Kokoro. The
[Mac batch export guide](docs/mac-batch.md) covers the folder picker, voice
preferences, Terminal usage, and importing into Audiobookshelf for Plappa.

## Docker prerequisites

- **Docker Engine and Docker Compose v2** on the machine that will host the
  reader. The plain Docker commands below also work on an Unraid host without
  the Compose plugin. The Docker image supplies Python and the app dependencies.
- **A Calibre library directory reachable from the Docker host.** Choose the
  folder that directly contains `metadata.db` and Calibre's author folders.
  If the library is on another server, mount that share on the Docker host
  first and use the resulting local path. The app reads files and metadata,
  so the Calibre desktop app and Content Server can be closed. A Calibre
  Content Server URL alone cannot be used as the library mount.
- **At least one DRM-free EPUB** managed by Calibre. The catalogue lists
  titles with EPUB files.
- **Internet access for setup** to download the image dependencies and Kokoro
  assets. The model installer uses `curl` and `sha256sum` (or `shasum`).
  The model and voice pack together use about 340 MiB of disk space.
  Narration runs locally once setup is complete.

The default private mode has no app sign-in. Everyone who can reach it can
browse the mounted library and use the shared reading state. For internet
access, configure [public HTTPS access and sign-in](docs/public-access.md).

## Build and run with Compose

Get the source from GitHub and open the checkout on the Docker host. From that
directory, run:

```sh
sh scripts/download-models.sh
cp .env.example .env
```

Edit `.env` and set `CALIBRE_LIBRARY` to the host path containing
`metadata.db`. On Unraid, a path might be `/mnt/user/Books`. Keep the model
and voice pack in `models/`. The download script verifies SHA-256 checksums
and reuses matching files on subsequent runs.

```sh
docker compose up -d --build
```

Open `http://<docker-host>:8085`. To rebuild after a source update, run
`docker compose up -d --build` again. To inspect startup, run
`docker compose logs reader`.

## Run with plain Docker

From the source directory, change the example library path to the one on
your host and run:

```sh
sh scripts/download-models.sh
mkdir -p reader-data
docker build -t kokoro-reader .
docker run -d --name kokoro-reader --restart unless-stopped \
  --cpus=0.75 -p 8085:8080 \
  -v "$PWD/models:/models:ro" \
  -v "/mnt/user/Books:/library:ro" \
  -v "$PWD/reader-data:/data" \
  kokoro-reader
```

To replace an existing plain Docker instance, build the new image first,
then run `docker rm -f kokoro-reader` before repeating the run command.
Keep the same `reader-data/` directory to retain bookmarks and progress.
Use `docker logs kokoro-reader` to inspect startup.

## Unraid template

The [Unraid template](unraid/epub-voice-reader.xml) supplies the port mapping,
CPU quota, and library, model, and reader-data paths for a Docker Hub install.

Before starting the template container, run this from the source checkout
on Unraid to prepare its default model directory:

```sh
sh scripts/download-models.sh /mnt/user/appdata/epub-voice-reader/models
```

Set **Calibre library** to the host folder containing `metadata.db` and the
Calibre author folders. The default Web UI port is **8085**. If you are
replacing an existing instance, point **Reader data** to the same directory
as its `/data` mount to keep your bookmarks and progress.

The template becomes searchable in the Apps tab after Community Applications
accepts the listing.

If an existing reader appears as **3rd party** in Unraid, it was started
outside Unraid's Docker Manager. Stop it, install **Epub Voice Reader** from
**Apps**, and reuse the existing library, model, and reader-data host paths
and Web UI port. Keep the old container stopped until you verify the new
instance. Future edits are available from the container menu on the Docker tab.

## Use the reader

- Search by title, author, tag, or a Calibre text or enumeration column named
  Genre or Genres. The author and genre filters can be combined with search.
- Open a book and press **Play**. Reopened books load their saved positions.
  Use the chapter menu, restart buttons, or 30-second jumps to navigate.
  **Find ahead in book** searches upcoming chapter titles and book text.
- Save a bookmark to return to the current passage later. The browser keeps
  roughly two minutes of audio behind and five minutes ahead while the
  page is open. It can continue playback through a brief connection loss.
  Bookmarks require a connection to save or delete.
- Open the gear in the library header to set the default narrator and accent.
  Michael is the initial default. The accent follows the system light or
  dark mode, and preferences are saved in a device-local browser cookie. Resumed books use
  their saved voice to preserve timing.

## Add to your home screen

Open the library in your phone's browser and choose **Add to Home Screen**.
The shortcut is named **Epub Reader**. If you already saved an older shortcut,
remove it and add the updated library again to refresh its name and icon.
The shortcut opens the library. After you listen to a book, its cover appears
under **Recent books** above search. Select a cover to resume at the position
saved for that book on this device.

## Storage and settings

| Container path | Host source | Purpose |
| --- | --- | --- |
| `/library` | `CALIBRE_LIBRARY` in Compose | Read-only Calibre metadata, covers, and EPUBs |
| `/models` | `./models` | Read-only Kokoro model and voice pack |
| `/data` | `./reader-data` | Writable SQLite database for bookmarks and progress |

The app listens on container port `8080`. Compose defaults to host port `8085` and a CPU quota of `0.75` logical CPUs.
You can change these with `READER_PORT` and `READER_CPUS` in `.env`.
Increase the CPU quota if narration consistently generates slower than
playback. Kokoro uses a single ONNX CPU thread and English pronunciation in
this build.

If the library is empty or unavailable, verify that the host path contains
`metadata.db` and that Docker can read both it and the book folders. A library
being moved or edited on a network share can temporarily be unavailable.
If startup reports missing models, rerun the download script and check the
`/models` mount.

## Development and publishing

See [Developer guide](docs/development.md) for code structure, playback state,
and local checks.

The **Publish to Docker Hub** GitHub Actions workflow builds a Linux x86-64
image from the same Dockerfile used for local installs. It is triggered
manually and defaults to build-only. Configure the GitHub Actions environment
named `Dockerhub` with the environment variable `DOCKERHUB_USERNAME` and
environment secret `DOCKERHUB_TOKEN`. The token needs write access to the public
Docker Hub repository `epub-voice-reader`. Run the workflow on `main` with the
publish option enabled to push the `latest` and commit-specific tags.

To install a published image with plain Docker, substitute
`<dockerhub-username>/epub-voice-reader:latest` for `kokoro-reader` in
the run command. Keep the model, library, and reader-state mounts.

## License

The application source is released under the [MIT License](LICENSE).

## Support

Tipping is completely optional and never expected. If you enjoy the app and want to support further development, you can leave a tip on Ko-fi.

[![ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/L8T22C48S7)
