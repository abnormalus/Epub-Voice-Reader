# Convert EPUBs for Audiobookshelf and Plappa on Mac

The batch exporter runs on an Apple Silicon Mac. It requires native Python
3.12 and FFmpeg. Kokoro synthesizes speech locally
with MLX on the Metal GPU without the live reader's generation limit. Text
processing and AAC encoding still use the CPU. The model is downloaded on first
use and reused for the rest of the batch.

## Windowed app

From the project folder, build the app with the Xcode Command Line Tools installed:

```sh
brew install python@3.12 ffmpeg
sh scripts/build_mac_batch.sh
open "dist/EPUB Audiobook Exporter.app"
```

You can copy the built app to Applications for Finder or Spotlight access.
The build sets up its Python environment in `~/Library/Application Support/EPUB Audiobook Exporter/venv`.

Click **Add Folders** and hold Command to select several folders in the picker.
You can also open the picker again to add folders from other locations.
Open **Preferences** to choose the output folder, voice, and performance mode.
The app remembers those choices between launches. **Go** starts the queue and shows separate batch
and current book progress. **Save Log** exports the log shown in the window.

**Default** renders one passage at a time. **Accelerated** prepares upcoming text
on the CPU while the GPU narrates. **Maximum** also allows two Metal tasks in
flight with one shared model. It uses more memory and may run at a different
speed depending on the Mac and the book. All modes write chapters in EPUB order.
The log reports elapsed conversion time for each completed book.

## Terminal setup

From the Epub Voice Reader source folder:

```sh
brew install python@3.12 ffmpeg
python3.12 -m venv .venv-batch
.venv-batch/bin/python -m pip install -r requirements-batch-mac.txt
```

## Export from Terminal

In the Reader's Preferences, choose your default voice and click **Export voice
for Mac batch conversion**. Pass the downloaded settings file to the command:

```sh
.venv-batch/bin/python audiobook_batch.py \
  "/Volumes/Matt-Nas/Books" "$HOME/Music/EPUB Audiobooks" \
  --settings "$HOME/Downloads/epub-reader-batch.json"
```

You can use a single EPUB path to try one book first. Without a settings file
the default is Michael. Use `--voice bm_george` to override the JSON for a run.
Use `--performance accelerated` or `--performance maximum` to select a faster
processing mode from Terminal.
Kokoro's Japanese and Mandarin voices require the additional `misaki[ja]`
and `misaki[zh]` dependencies, respectively.

The exporter walks input folders recursively and preserves their relative
layout. It writes each book into its own folder, skips completed books on
reruns, and reports books that fail while proceeding with the batch. Each folder
contains one AAC M4B, the source cover when available, and OPF metadata. It
embeds EPUB table-of-contents chapters, or uses spine sections when the EPUB
has no table of contents. The M4B carries title, author, narrator, genre and
other common tags. Audiobookshelf can read the additional metadata in
`metadata.opf`. The original EPUB package metadata is retained verbatim in
`source-opf.xml`.

## Import into your Audiobookshelf container

1. Copy each finished book folder into the **host** directory mapped to your
   Audiobookshelf container's audiobook library. For example, if the host share
   `/mnt/user/Audiobooks` maps to `/audiobooks`, copy from your Mac to the
   corresponding SMB share. You can also set that mounted share as the export
   destination.
2. Scan your Audiobookshelf library and verify the book's cover, narrator, and
   chapters. In the library's scanner settings, enable audio tags and OPF
   metadata if you have customized the metadata sources.
3. Open the book in Plappa using your Audiobookshelf connection. The chapter
   markers are available from the start. Listening progress and personal
   bookmarks are managed during playback in Audiobookshelf and Plappa.

[Audiobookshelf Docker mounts](https://audiobookshelf.org/docs/documentation/install/docker/) ·
[Audiobookshelf metadata](https://github.com/audiobookshelf/audiobookshelf-docs/blob/master/docs/documentation/libraries/book-library/2.book-metadata.md) ·
[Plappa chapters and metadata](https://plappa.me/)
