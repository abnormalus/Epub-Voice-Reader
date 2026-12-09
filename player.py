"""Single-book Kokoro player with CPU-limited speech synthesis."""

import io
import os
from functools import lru_cache
from pathlib import Path
from threading import Lock

import onnxruntime
import soundfile
from flask import Flask, abort, jsonify, send_file
from kokoro_onnx import Kokoro

from kokoro_test import read_epub

app = Flask(__name__)
books = sorted(Path(os.environ.get("BOOK_DIR", "/input")).glob("*.epub"))
if len(books) != 1:
    raise ValueError("Mount a folder containing exactly one EPUB")
book = books[0]
sections, toc = read_epub(book)
if not sections:
    raise ValueError("No prose found in the EPUB")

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

voice_groups = {
    "a": "American English", "b": "British English", "e": "Spanish",
    "f": "French", "h": "Hindi", "i": "Italian", "j": "Japanese",
    "p": "Brazilian Portuguese", "z": "Mandarin Chinese",
}
models = Path(os.environ.get("MODEL_DIR", "/models"))
options = onnxruntime.SessionOptions()
options.intra_op_num_threads = 1
options.inter_op_num_threads = 1
options.add_session_config_entry("session.intra_op.allow_spinning", "0")
session = onnxruntime.InferenceSession(
    str(models / "kokoro-v1.0.onnx"), sess_options=options,
    providers=["CPUExecutionProvider"],
)
engine = Kokoro.from_session(session, str(models / "voices-v1.0.bin"))
voices = engine.get_voices()
lock = Lock()


@lru_cache(maxsize=32)
def render(index, voice):
    samples, rate = engine.create(passages[index], voice=voice, lang="en-gb" if voice.startswith("b") else "en-us")
    duration = len(samples) / rate
    audio = io.BytesIO()
    soundfile.write(audio, samples, rate, format="WAV")
    return audio.getvalue(), duration


@app.get("/")
def index():
    return send_file(Path(__file__).with_name("player.html"))


@app.get("/book")
def metadata():
    return jsonify(
        title=book.stem, clips=len(passages), chapters=chapters,
        voices=[
            {
                "id": voice,
                "label": f"{voice.partition('_')[2].title()} ({voice})",
                "group": voice_groups.get(voice[0], "Other"),
            }
            for voice in voices
        ],
        key=f"{book.name}:{book.stat().st_size}",
    )


@app.get("/audio/<voice>/<int:index>")
def clip(voice, index):
    if voice not in voices or index >= len(passages):
        abort(404)
    with lock:
        data, duration = render(index, voice)
    response = send_file(io.BytesIO(data), mimetype="audio/wav", max_age=0)
    response.headers["X-Audio-Duration"] = str(duration)
    return response


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "8080")))
