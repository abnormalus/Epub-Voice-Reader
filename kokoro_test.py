"""Render a short EPUB passage with Kokoro and measure synthesis speed."""

import argparse
import posixpath
from pathlib import Path
from time import perf_counter
from urllib.parse import unquote
from xml.etree import ElementTree as ET
from zipfile import ZipFile


def epub_target(base, href):
    path, _, fragment = href.partition("#")
    if not path:
        return base, unquote(fragment)
    return posixpath.normpath(posixpath.join(
        posixpath.dirname(base), unquote(path)
    )), unquote(fragment)


def read_epub(epub):
    """Read prose in spine order and return navigation labels and paragraph anchors."""
    sections, chapters = [], []
    with ZipFile(epub) as book:
        container = ET.fromstring(book.read("META-INF/container.xml"))
        package_path = container.find(".//{*}rootfile").attrib["full-path"]
        package = ET.fromstring(book.read(package_path))
        items = {item.attrib["id"]: item for item in package.findall("./{*}manifest/{*}item")}
        spine = package.find("./{*}spine")
        nav = next((item for item in items.values() if "nav" in item.get("properties", "").split()), None)
        if nav is not None:
            path, _ = epub_target(package_path, nav.attrib["href"])
            document = ET.fromstring(book.read(path))
            epub_type = "{http://www.idpf.org/2007/ops}type"
            for toc in document.iterfind(".//{*}nav"):
                if "toc" in toc.get(epub_type, "").split():
                    chapters.extend(
                        (*epub_target(path, link.attrib["href"]), "".join(link.itertext()).strip())
                        for link in toc.iterfind(".//{*}a") if link.get("href")
                    )
        elif (ncx := items.get(spine.get("toc"))) is not None:
            path, _ = epub_target(package_path, ncx.attrib["href"])
            document = ET.fromstring(book.read(path))
            for point in document.iterfind(".//{*}navMap//{*}navPoint"):
                content = point.find("./{*}content")
                label = point.findtext("./{*}navLabel/{*}text", "").strip()
                if content is not None and content.get("src"):
                    chapters.append((*epub_target(path, content.get("src")), label))

        for entry in spine.findall("./{*}itemref"):
            item = items.get(entry.get("idref"))
            if item is None or entry.get("linear") == "no":
                continue
            if item.get("media-type") != "application/xhtml+xml":
                continue
            path, _ = epub_target(package_path, item.attrib["href"])
            document = ET.fromstring(book.read(path))
            body = document.find(".//{*}body")
            if body is None:
                continue
            paragraphs, anchors = [], {}
            for node in body.iter():
                if node.get("id"):
                    anchors.setdefault(node.get("id"), len(paragraphs))
                if node.tag.rsplit("}", 1)[-1] == "p":
                    for child in node.iter():
                        if child.get("id"):
                            anchors[child.get("id")] = len(paragraphs)
                    line = " ".join("".join(node.itertext()).split())
                    if line:
                        paragraphs.append(line)
            if paragraphs:
                sections.append((path, paragraphs, anchors))
    return sections, chapters


def prepare_book(book):
    """Build reusable passages and chapter positions for one revision of an EPUB."""
    sections, toc = read_epub(book)
    if not sections:
        raise ValueError("No readable prose found in this EPUB.")

    passages, chapters = [], []
    for path, paragraphs, anchors in sections:
        chapter_starts = {}
        for href, fragment, label in toc:
            if href == path and label and (not fragment or fragment in anchors):
                offset = anchors[fragment] if fragment else 0
                if offset < len(paragraphs):
                    chapter_starts.setdefault(offset, label)
        if not toc:
            chapter_starts[0] = f"Section {len(chapters) + 1}"
        boundaries = sorted({0, len(paragraphs), *chapter_starts})
        for begin, finish in zip(boundaries, boundaries[1:]):
            if begin in chapter_starts:
                chapters.append({"clip": len(passages), "title": chapter_starts[begin]})
            words = " ".join(paragraphs[begin:finish]).split()
            offset = 0
            while offset < len(words):
                end = min(offset + 55, len(words))
                for candidate in range(end, offset + 30, -1):
                    if words[candidate - 1].rstrip('”’"').endswith((".", "!", "?")):
                        end = candidate
                        break
                passages.append(" ".join(words[offset:end]))
                offset = end
    if not chapters or chapters[0]["clip"] > 0:
        chapters.insert(0, {"clip": 0, "title": "Start of book"})
    return passages, chapters



def read_prose(epub):
    sections, _ = read_epub(epub)
    return [(path, paragraphs) for path, paragraphs, _ in sections]


def read_passage(epub, chapter, paragraphs):
    """Pick a prose sample for the standalone synthesis benchmark."""
    prose_documents = [
        (path, lines) for path, lines in read_prose(epub)
        if sum(len(line.split()) for line in lines) >= 100
    ]
    if chapter > len(prose_documents):
        raise ValueError(f"EPUB has {len(prose_documents)} prose sections")
    path, lines = prose_documents[chapter - 1]
    return path, "\n\n".join(lines[:paragraphs])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("epub", type=Path)
    parser.add_argument("--chapter", type=int, default=1, help="One-based prose section")
    parser.add_argument("--paragraphs", type=int, default=12)
    parser.add_argument("--voice", default="af_heart", help="Kokoro US English voice")
    parser.add_argument("--assets", type=Path, default=Path("models"))
    parser.add_argument("--output", type=Path, default=Path("kokoro-sample.wav"))
    parser.add_argument("--dry-run", action="store_true", help="Check EPUB extraction only")
    args = parser.parse_args()
    if min(args.chapter, args.paragraphs) < 1:
        parser.error("chapter and paragraph counts must be positive")

    try:
        chapter, passage = read_passage(args.epub, args.chapter, args.paragraphs)
    except (OSError, ValueError, KeyError, ET.ParseError) as error:
        parser.error(str(error))
    print(f"Section: {chapter} ({len(passage.split())} words)", flush=True)
    if args.dry_run:
        return

    model = args.assets / "kokoro-v1.0.onnx"
    voices = args.assets / "voices-v1.0.bin"
    if not model.is_file() or not voices.is_file():
        parser.error(f"download the Kokoro model and voice pack into {args.assets}")

    import soundfile
    from kokoro_onnx import Kokoro

    start = perf_counter()
    engine = Kokoro(str(model), str(voices))
    loaded = perf_counter()
    samples, sample_rate = engine.create(passage, voice=args.voice, lang="en-us")
    synthesis = perf_counter() - loaded
    soundfile.write(str(args.output), samples, sample_rate)
    duration = len(samples) / sample_rate
    print(f"Model load: {loaded - start:.2f}s")
    print(f"Synthesis: {synthesis:.2f}s for {duration:.2f}s of audio "
          f"({duration / synthesis:.2f}x playback speed)")
    print(f"Audio: {args.output.resolve()}")


if __name__ == "__main__":
    main()
