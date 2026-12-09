"""Convert a folder of EPUBs to chaptered M4B audiobooks on Apple Silicon."""

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from itertools import islice
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from kokoro_test import epub_target, prepare_book

MODEL = "mlx-community/Kokoro-82M-bf16"
DEFAULT_VOICE = "am_michael"
PERFORMANCE_MODES = ("default", "accelerated", "maximum")
DC = "{http://purl.org/dc/elements/1.1/}"
OPF = "{http://www.idpf.org/2007/opf}"


def read_metadata(source, work, narrator):
    """Preserve the source OPF and add the actual narrator for Audiobookshelf."""
    with ZipFile(source) as book:
        container = ET.fromstring(book.read("META-INF/container.xml"))
        path = container.find(".//{*}rootfile").attrib["full-path"]
        package = ET.fromstring(book.read(path))
        metadata = package.find("./{*}metadata")
        if metadata is None:
            metadata = ET.Element(OPF + "metadata")

        def values(name):
            return ["".join(node.itertext()).strip() for node in metadata.findall(DC + name)]

        title = next(filter(None, values("title")), source.stem)
        if not any(values("title")):
            ET.SubElement(metadata, DC + "title").text = title
        # Keep the original OPF intact in the archive sidecar. The import
        # sidecar contains the narrator of this rendition.
        (work / "source.opf").write_bytes(book.read(path))
        roles = {
            node.get("refines"): (node.text or "").strip()
            for node in metadata.findall("./{*}meta") if node.get("property") == "role"
        }
        creators = metadata.findall(DC + "creator")
        authors = []
        for node in creators:
            role = node.get(OPF + "role") or roles.get("#" + node.get("id", ""))
            if role == "nrt":
                metadata.remove(node)
                continue
            node.set(OPF + "role", role or "aut")
            if role in {None, "aut"}:
                authors.append("".join(node.itertext()).strip())
        ET.SubElement(metadata, DC + "creator", {OPF + "role": "nrt"}).text = narrator
        # Map EPUB 3 series refinements to the Calibre fields ABS reads.
        extensions = {node.get("name") for node in metadata.findall("./{*}meta")}
        refined = {
            (node.get("refines"), node.get("property")): node.text
            for node in metadata.findall("./{*}meta")
        }
        for node in metadata.findall("./{*}meta"):
            ref = "#" + node.get("id", "")
            if node.get("property") == "belongs-to-collection" and refined.get((ref, "collection-type")) == "series":
                for name, value in (
                    ("calibre:series", node.text),
                    ("calibre:series_index", refined.get((ref, "group-position"))),
                ):
                    if value and name not in extensions:
                        ET.SubElement(metadata, OPF + "meta", {"name": name, "content": value})
                break

        ET.register_namespace("dc", DC[1:-1])
        import_package = ET.Element("package", {"xmlns": OPF[1:-1], "xmlns:opf": OPF[1:-1]})
        import_package.append(metadata)
        for node in metadata.iter():
            if node.tag.startswith(OPF):
                node.tag = node.tag.removeprefix(OPF)
            for key, value in list(node.attrib.items()):
                if key.startswith(OPF):
                    del node.attrib[key]
                    node.set("opf:" + key.removeprefix(OPF), value)
        ET.ElementTree(import_package).write(work / "metadata.opf", encoding="utf-8", xml_declaration=True)

        cover_id = next((node.get("content") for node in metadata.findall("./{*}meta")
                         if node.get("name") == "cover"), None)
        cover = None
        for item in package.findall("./{*}manifest/{*}item"):
            if "cover-image" in item.get("properties", "").split() or (
                cover_id and item.get("id") == cover_id
            ):
                suffix = {"image/jpeg": ".jpg", "image/png": ".png",
                          "image/webp": ".webp", "image/gif": ".gif"}.get(item.get("media-type"))
                if suffix:
                    cover = work / ("source-cover" + suffix)
                    image_path, _ = epub_target(path, item.attrib["href"])
                    cover.write_bytes(book.read(image_path))
                    break

        tags = {"title": title, "album": title, "artist": "; ".join(authors),
                "album_artist": "; ".join(authors), "composer": narrator, "track": "1"}
        for field, tag in (("description", "description"), ("subject", "genre"),
                           ("date", "date"), ("rights", "copyright")):
            tags[tag] = "; ".join(filter(None, values(field)))
        return tags, cover


def ffmetadata_escape(value):
    return re.sub(r"([\\=;#\n])", r"\\\1", value.replace("\r", ""))


def write_chapters(path, starts, frames, rate):
    lines = [";FFMETADATA1"]
    ends = [start for start, _ in starts[1:]] + [frames]
    for (start, title), end in zip(starts, ends):
        lines.extend(("[CHAPTER]", f"TIMEBASE=1/{rate}", f"START={start}",
                      f"END={end}", f"title={ffmetadata_escape(title)}"))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def map_ahead(executor, function, items, window):
    """Run a bounded number of tasks and yield results in source order."""
    items = iter(items)
    pending = deque(executor.submit(function, item) for item in islice(items, window))
    try:
        while pending:
            result = pending.popleft().result()
            for item in islice(items, 1):
                pending.append(executor.submit(function, item))
            yield result
    finally:
        for future in pending:
            future.cancel()


class KokoroGPU:
    def __init__(self):
        import mlx.core as mx
        from mlx_audio.tts.utils import load_model

        if not mx.metal.is_available():
            raise RuntimeError("MLX needs an available Apple Silicon Metal GPU.")
        mx.set_default_device(mx.gpu)
        self.model = load_model(MODEL)
        self.rate = self.model.sample_rate
        self.mx = mx
        print("Kokoro using Apple Metal GPU", flush=True)

    def chunks(self, passages, voice, performance):
        import numpy as np

        if performance == "default":
            for text in passages:
                yield [
                    np.asarray(result.audio, dtype="<f4")
                    for result in self.model.generate(text, voice=voice, lang_code=voice[0])
                ]
            return

        from mlx_audio.tts.models.kokoro import KokoroPipeline

        # The CPU pipeline uses eSpeak and stays on one worker. Metal workers
        # share a single evaluated model and voice pack.
        pipeline = KokoroPipeline(voice[0], False, MODEL, model_path=self.model.config.model_path)
        pack = pipeline.load_voice(voice)
        mx = self.mx
        mx.eval(self.model.parameters(), pack)

        def prepare(text):
            return [result.phonemes for result in pipeline(text, voice=voice)]

        def synthesize(phonemes):
            return [
                np.asarray(KokoroPipeline.infer(self.model, chunk, pack).audio[0], dtype="<f4")
                for chunk in phonemes
            ]

        with ThreadPoolExecutor(max_workers=1) as cpu:
            with closing(map_ahead(cpu, prepare, passages, 4)) as prepared:
                if performance == "accelerated":
                    yield from map(synthesize, prepared)
                else:
                    stream = mx.new_thread_local_stream(mx.gpu)

                    def on_metal(phonemes):
                        with mx.stream(stream):
                            return synthesize(phonemes)

                    with ThreadPoolExecutor(max_workers=2) as gpu:
                        yield from map_ahead(gpu, on_metal, prepared, 2)


def export_book(source, target, voice, engine, ffmpeg, on_progress=None,
                performance="default"):
    started = perf_counter()
    passages, chapters = prepare_book(source)
    narrator = voice.split("_", 1)[1].replace("_", " ").title() + " (Kokoro)"
    target.parent.mkdir(parents=True, exist_ok=True)
    # Keep incomplete audio outside the library. Only publish after encoding.
    with TemporaryDirectory(prefix=".epub-batch-", dir=target.parent) as folder:
        work = Path(folder)
        tags, cover = read_metadata(source, work, narrator)
        audio = work / "audio.m4a"
        command = [ffmpeg, "-nostdin", "-loglevel", "error"]
        encode = command + ["-f", "f32le", "-ar", str(engine.rate), "-ac", "1",
                            "-i", "pipe:0", "-c:a", "aac", "-b:a", "64k", str(audio)]
        chapter_names = {chapter["clip"]: chapter["title"] for chapter in chapters}
        starts, frames = [], 0
        with subprocess.Popen(encode, stdin=subprocess.PIPE) as encoder, closing(
            engine.chunks(passages, voice, performance)
        ) as audio_passages:
            try:
                for index, chunks in enumerate(audio_passages):
                    if index in chapter_names:
                        label = chapter_names[index]
                        print(f"  {label}", flush=True)
                        starts.append((frames, label))
                    previous_frames = frames
                    for pcm in chunks:
                        encoder.stdin.write(pcm.tobytes())
                        frames += pcm.size
                    if frames == previous_frames:
                        raise RuntimeError(f"Kokoro returned no audio for passage {index + 1}.")
                    if on_progress:
                        on_progress(index + 1, len(passages))
            finally:
                encoder.stdin.close()
            if encoder.wait():
                raise RuntimeError("FFmpeg could not encode the audio.")
        write_chapters(work / "chapters.txt", starts, frames, engine.rate)
        mux = command + ["-i", str(audio), "-f", "ffmetadata", "-i", str(work / "chapters.txt")]
        cover_args = []
        if cover:
            subprocess.run(command + ["-i", str(cover), "-frames:v", "1", "-update", "1",
                                      str(work / "cover.jpg")], check=True)
            mux += ["-i", str(work / "cover.jpg")]
            cover_args = ["-map", "2:v:0", "-c:v", "copy", "-disposition:v:0", "attached_pic"]
        mux += ["-map", "0:a:0", "-c:a", "copy", *cover_args,
                "-map_metadata:g", "-1", "-map_chapters", "1", "-metadata", "media_type=2"]
        for key, value in tags.items():
            if value:
                mux.extend(("-metadata", f"{key}={value}"))
        mux += ["-movflags", "+faststart", "-brand", "M4B ", "-f", "ipod"]
        subprocess.run(mux + [str(work / "book.m4b")], check=True)
        # A directory rename publishes audio and metadata together.
        work.joinpath("book.m4b").rename(work / (target.name + ".m4b"))
        audio.unlink()
        (work / "chapters.txt").unlink()
        if cover:
            cover.unlink()
        # ABS recognizes metadata.opf. Keep the exact original outside its OPF scanner.
        (work / "source.opf").rename(work / "source-opf.xml")
        work.rename(target)
    seconds = frames / engine.rate
    elapsed = perf_counter() - started
    print(f"  {seconds / 60:.1f} min of audio in {elapsed:.1f}s ({seconds / elapsed:.1f}×)", flush=True)


def find_jobs(sources, output):
    jobs = {}
    for item in sources:
        source = item.resolve()
        if not source.exists():
            raise ValueError(f"Input does not exist: {source}")
        candidates = sorted(source.rglob("*")) if source.is_dir() else [source]
        for path in candidates:
            if not path.is_file() or path.suffix.lower() != ".epub" or path.name.startswith("._"):
                continue
            relative = path.relative_to(source) if source.is_dir() else Path(path.name)
            jobs.setdefault(path.resolve(), output / relative.parent / relative.stem)
    if len(set(jobs.values())) != len(jobs):
        raise ValueError("Two EPUBs would write to the same output folder. Run their source folders separately.")
    return jobs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, nargs="+", help="EPUBs or folders to scan recursively")
    parser.add_argument("output", type=Path, help="Audiobook output folder")
    parser.add_argument("--settings", type=Path, help="Voice JSON exported from Reader Preferences")
    parser.add_argument("--voice", help="Override the voice, for example bm_george")
    parser.add_argument("--performance", choices=PERFORMANCE_MODES, default="default",
                        help="Default, overlap text preparation, or also run two Metal workers")
    parser.add_argument("--progress", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()

    if platform.system() != "Darwin" or platform.machine() != "arm64":
        parser.error("Use this exporter with native Python on Apple Silicon macOS.")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        parser.error("Install FFmpeg with brew install ffmpeg.")
    try:
        saved = json.loads(args.settings.read_text(encoding="utf-8")) if args.settings else {}
        voice = args.voice or saved.get("voice") or DEFAULT_VOICE
        if not isinstance(voice, str) or not re.fullmatch(r"[abefhijpz][fm]_[a-z0-9_]+", voice):
            raise ValueError("Invalid Kokoro voice ID.")
    except (OSError, ValueError, AttributeError) as error:
        parser.error(str(error))

    try:
        jobs = find_jobs(args.source, args.output.resolve())
    except (OSError, ValueError) as error:
        parser.error(str(error))
    if not jobs:
        parser.error("No EPUB files found.")

    def report(event, **fields):
        if args.progress:
            print("@progress " + json.dumps({"event": event, **fields}), flush=True)

    report("batch", total=len(jobs))
    engine = None
    failed = 0
    for index, (path, target) in enumerate(jobs.items()):
        report("book", title=path.stem, completed=index)
        if target.exists():
            if (target / (target.name + ".m4b")).is_file():
                print(f"Skipping completed audiobook: {target}", flush=True)
                continue
            print(f"Output folder already exists: {target}", file=sys.stderr)
            failed += 1
            continue
        print(f"{path.name} ({voice}, {args.performance})", flush=True)
        if engine is None:
            try:
                engine = KokoroGPU()
            except (ImportError, RuntimeError, OSError) as error:
                parser.exit(1, f"Could not start Kokoro on Metal: {error}\n")
        try:
            export_book(path, target, voice, engine, ffmpeg, on_progress=(
                lambda done, total: report("passage", completed=done, total=total)
            ) if args.progress else None, performance=args.performance)
        except Exception as error:
            print(f"{path.name}: {error}", file=sys.stderr, flush=True)
            failed += 1
        else:
            print(f"Saved {target}", flush=True)
    report("finish", completed=len(jobs), failed=failed)
    return bool(failed)


if __name__ == "__main__":
    sys.exit(main())
