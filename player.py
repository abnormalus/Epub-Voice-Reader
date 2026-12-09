"""Calibre library and CPU-limited Kokoro reader."""

import io
import json
import math
import os
import re
import sqlite3
from bisect import bisect_right
from functools import lru_cache
from pathlib import Path
from threading import Lock
from urllib.parse import unquote
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

import numpy as np
import onnxruntime
import soundfile
from flask import Flask, abort, jsonify, redirect, render_template, request, send_file, url_for
from kokoro_onnx import Kokoro

from auth import install_auth
from kokoro_test import read_epub
from library import book_file, book_record, catalogue, listing
import reader_state

app = Flask(__name__)
app.config["DESKTOP_READER"] = os.environ.get("READER_DESKTOP") == "1"
app.config["CALIBRE_ROOT"] = os.environ.get("CALIBRE_DIR", "" if app.config["DESKTOP_READER"] else "/library")
state_path = Path(os.environ.get("READER_DATA_DIR", "/data")) / "reader.sqlite3"
reader_state.initialize(state_path)
install_auth(app, state_path.with_name("auth.sqlite3"))
DEFAULT_VOICE = "am_michael"


@lru_cache(maxsize=8)
def prepare_book(book, revision):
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


voice_groups = {
    "a": "American", "b": "British", "e": "Spanish",
    "f": "French", "h": "Hindi", "i": "Italian", "j": "Japanese",
    "p": "Brazilian Portuguese", "z": "Mandarin Chinese",
}
models = Path(os.environ.get("MODEL_DIR", "/models"))
lock = Lock()


def library_root():
    return Path(app.config["CALIBRE_ROOT"]).resolve()


def available_voices():
    pack = models / "voices-v1.0.bin"
    try:
        return list_voices(pack, pack.stat().st_mtime_ns)
    except (OSError, BadZipFile, ValueError):
        return [DEFAULT_VOICE]


@lru_cache(maxsize=2)
def list_voices(pack, _revision):
    with np.load(pack) as data:
        return sorted(data.files)


@lru_cache(maxsize=1)
def speech_engine():
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = 1
    options.inter_op_num_threads = 1
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    session = onnxruntime.InferenceSession(
        str(models / "kokoro-v1.0.onnx"), sess_options=options,
        providers=["CPUExecutionProvider"],
    )
    return Kokoro.from_session(session, str(models / "voices-v1.0.bin"))


def voice_option(voice):
    prefix, _, name = voice.partition("_")
    group = voice_groups.get(prefix[:1], "Other")
    gender = {"f": "Female", "m": "Male"}.get(prefix[1:2], "")
    label = f"{name.title()} - {group} {gender}".rstrip() if name else voice
    return {"id": voice, "label": label, "group": group}


@lru_cache(maxsize=32)
def render(text, voice):
    """Synthesize one WAV. Call under the inference lock to prevent parallel CPU spikes."""
    samples, rate = speech_engine().create(text, voice=voice, lang="en-gb" if voice.startswith("b") else "en-us")
    duration = len(samples) / rate
    audio = io.BytesIO()
    soundfile.write(audio, samples, rate, format="WAV")
    return audio.getvalue(), duration


def find_book(book_id):
    with catalogue(library_root()) as db:
        record = book_record(db, book_id)
    if record is None:
        abort(404, "Book or EPUB format not found.")
    return record


def open_book(book_id):
    """Resolve a Calibre record and cache its parsed EPUB until the file changes."""
    record = find_book(book_id)
    path = book_file(library_root(), record, record["name"] + ".epub")
    if path is None:
        abort(404, "The EPUB file is missing from the mounted library.")
    try:
        passages, chapters = prepare_book(path, path.stat().st_mtime_ns)
    except (OSError, ValueError, ParseError, BadZipFile, KeyError):
        abort(422, "This EPUB could not be opened for narration.")
    return record, passages, chapters


@app.errorhandler(404)
@app.errorhandler(422)
@app.errorhandler(503)
def reader_error(error):
    if request.path.startswith("/api/"):
        return jsonify(error=error.description), error.code
    return render_template("error.html", message=error.description), error.code


def recent_books(db):
    """Resolve this device's recent book IDs against the mounted Calibre library."""
    try:
        saved = json.loads(unquote(request.cookies.get("epub_reader_recent", "")))
    except (TypeError, ValueError):
        return []
    if not isinstance(saved, list):
        return []

    recent, seen = [], set()
    for item in saved[:6]:
        book_id = item.get("bookId") if isinstance(item, dict) else None
        if type(book_id) is not int or not 0 < book_id < 2**63 or book_id in seen:
            continue
        record = book_record(db, book_id)
        if record is None or item.get("bookKey") != record["uuid"]:
            continue
        if book_file(library_root(), record, record["name"] + ".epub") is None:
            continue
        seen.add(book_id)
        recent.append({"id": book_id, "title": record["title"], "has_cover": record["has_cover"]})
    return recent


@app.get("/")
def index():
    if app.config.get("DESKTOP_READER") and not app.config["CALIBRE_ROOT"]:
        return redirect(url_for("auth.settings"))
    query = request.args.get("q", "").strip()[:200]
    author = request.args.get("author", "").strip()
    genre = request.args.get("genre", "").strip()
    page = max(1, request.args.get("page", 1, type=int))
    try:
        with catalogue(library_root()) as db:
            books, authors, genres, total, page = listing(db, query, author, genre, page)
            recent = recent_books(db)
    except (OSError, sqlite3.Error):
        return render_template("error.html", message="Could not read Calibre. Mount the library folder containing metadata.db at /library."), 503
    return render_template(
        "library.html", books=books, authors=authors, genres=genres, total=total,
        page=page, pages=max(1, (total + 29) // 30), query=query, author=author, genre=genre,
        voice_options=[voice_option(voice) for voice in available_voices()], default_voice=DEFAULT_VOICE, recent=recent,
    )


@app.get("/cover/<int:book_id>")
def cover(book_id):
    record = find_book(book_id)
    path = book_file(library_root(), record, "cover.jpg")
    if path is None:
        abort(404)
    return send_file(path, max_age=3600)


@app.get("/read/<int:book_id>")
def reader(book_id):
    record, _, _ = open_book(book_id)
    cover = record["has_cover"] and book_file(library_root(), record, "cover.jpg")
    return render_template("player.html", book_id=book_id, title=record["title"], has_cover=bool(cover))


@app.get("/api/books/<int:book_id>")
def metadata(book_id):
    record, passages, chapters = open_book(book_id)
    progress, bookmarks = reader_state.read(state_path, record["uuid"])
    return jsonify(
        title=record["title"], key=record["uuid"], clips=len(passages), chapters=chapters,
        defaultVoice=DEFAULT_VOICE, progress=progress, bookmarks=bookmarks,
        voices=[voice_option(voice) for voice in available_voices()],
    )


def find_ahead(passages, chapters, query, start, limit=12):
    """Return the earliest chapter and text hits at or after the requested clip."""
    terms = re.findall(r"\w+", query)
    if not terms:
        return []
    pattern = re.compile(r"(?<!\w)" + r"[^\w]+".join(map(re.escape, terms)) + r"(?!\w)", re.IGNORECASE)
    matches = {}
    for chapter in chapters:
        if chapter["clip"] >= start and pattern.search(chapter["title"]):
            matches[chapter["clip"]] = {"clip": chapter["clip"], "title": chapter["title"]}

    # Search the stitched text so a phrase can span two audio passages.
    offsets = [0]
    for passage in passages[start:]:
        offsets.append(offsets[-1] + len(passage) + 1)
    text = " ".join(passages[start:])
    chapter_starts = [chapter["clip"] for chapter in chapters]
    for match in pattern.finditer(text):
        index = start + bisect_right(offsets, match.start()) - 1
        if index in matches:
            continue
        chapter = chapters[max(0, bisect_right(chapter_starts, index) - 1)]
        left = max(0, match.start() - 60)
        right = min(len(text), match.end() + 75)
        matches[index] = {
            "clip": index,
            "title": chapter["title"],
            "excerpt": ("…" if left else "") + text[left:right].strip()
                       + ("…" if right < len(text) else ""),
        }
        if sum("excerpt" in item for item in matches.values()) >= limit:
            break
    return [matches[index] for index in sorted(matches)[:limit]]


@app.get("/api/books/<int:book_id>/find")
def search_book(book_id):
    _, passages, chapters = open_book(book_id)
    query = request.args.get("q", "").strip()
    start = request.args.get("from", 0, type=int)
    if not 1 <= len(query) <= 100 or not 0 <= start <= len(passages):
        abort(422, "Enter a word or phrase up to 100 characters.")
    return jsonify(results=find_ahead(passages, chapters, query, start))


@app.get("/api/books/<int:book_id>/audio/<voice>/<int:index>")
def clip(book_id, voice, index):
    _, passages, _ = open_book(book_id)
    if voice not in available_voices() or index >= len(passages):
        abort(404)
    if not all((models / filename).is_file() for filename in ("kokoro-v1.0.onnx", "voices-v1.0.bin")):
        abort(503, "Narration files are not ready. Check Preferences → Access and sign-in.")
    with lock:
        data, duration = render(passages[index], voice)
    response = send_file(io.BytesIO(data), mimetype="audio/wav", max_age=0)
    response.headers["X-Audio-Duration"] = str(duration)
    return response


def position(body, count):
    """Validate a browser position against this book and the loaded voice pack."""
    if not isinstance(body, dict):
        abort(422, "A position is required.")
    clip, second, voice = body.get("clip"), body.get("second"), body.get("voice")
    if (
        type(clip) is not int or not 0 <= clip < count
        or type(second) not in (int, float) or not 0 <= second <= 600
        or not math.isfinite(second) or voice not in available_voices()
    ):
        abort(422, "Invalid reading position.")
    return clip, second, voice


@app.post("/api/books/<int:book_id>/progress")
def progress(book_id):
    record, passages, _ = open_book(book_id)
    body = request.get_json(silent=True)
    clip, second, voice = position(body, len(passages))
    updated = body.get("updated")
    if type(updated) is not int or not 0 < updated < 10**14:
        abort(422, "Invalid timestamp.")
    reader_state.save_progress(state_path, record["uuid"], clip, second, voice, updated)
    return "", 204


@app.post("/api/books/<int:book_id>/bookmarks")
def bookmark(book_id):
    record, passages, _ = open_book(book_id)
    body = request.get_json(silent=True)
    clip, second, voice = position(body, len(passages))
    label = body.get("label")
    if not isinstance(label, str) or not label.strip() or len(label) > 120:
        abort(422, "Enter a bookmark name of 1–120 characters.")
    label = label.strip()
    bookmark_id = reader_state.add_bookmark(state_path, record["uuid"], clip, second, voice, label)
    return jsonify(id=bookmark_id, clip=clip, second=second, voice=voice, label=label), 201


@app.delete("/api/books/<int:book_id>/bookmarks/<int:bookmark_id>")
def delete_bookmark(book_id, bookmark_id):
    record = find_book(book_id)
    if not reader_state.remove_bookmark(state_path, record["uuid"], bookmark_id):
        abort(404)
    return "", 204


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "8080")))
