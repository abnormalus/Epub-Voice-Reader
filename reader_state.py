"""Persistent reader state in a database independent from Calibre."""

import sqlite3
from contextlib import contextmanager


@contextmanager
def connect(path):
    """Run a transaction against the reader's database and close it on exit."""
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    try:
        with db:
            yield db
    finally:
        db.close()


def initialize(path):
    """Create state tables on the first run without replacing user data."""
    with connect(path) as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS progress (
                book TEXT PRIMARY KEY,
                clip INTEGER NOT NULL,
                second REAL NOT NULL,
                voice TEXT NOT NULL,
                updated INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS bookmarks (
                id INTEGER PRIMARY KEY,
                book TEXT NOT NULL,
                clip INTEGER NOT NULL,
                second REAL NOT NULL,
                voice TEXT NOT NULL,
                label TEXT NOT NULL,
                created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE INDEX IF NOT EXISTS bookmarks_by_book ON bookmarks(book, id);
        """)


def read(path, book):
    with connect(path) as db:
        progress = db.execute("SELECT clip, second, voice, updated FROM progress WHERE book = ?", (book,)).fetchone()
        bookmarks = db.execute("""
            SELECT id, clip, second, voice, label FROM bookmarks
            WHERE book = ? ORDER BY id DESC
        """, (book,)).fetchall()
    return dict(progress) if progress else None, [dict(row) for row in bookmarks]


def save_progress(path, book, clip, second, voice, updated):
    """Reject delayed updates older than the position already saved for this book."""
    with connect(path) as db:
        db.execute("""
            INSERT INTO progress VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(book) DO UPDATE SET clip=excluded.clip, second=excluded.second,
                voice=excluded.voice, updated=excluded.updated
            WHERE excluded.updated >= progress.updated
        """, (book, clip, second, voice, updated))


def add_bookmark(path, book, clip, second, voice, label):
    with connect(path) as db:
        return db.execute("""
            INSERT INTO bookmarks(book, clip, second, voice, label) VALUES (?, ?, ?, ?, ?)
        """, (book, clip, second, voice, label)).lastrowid


def remove_bookmark(path, book, bookmark):
    with connect(path) as db:
        result = db.execute("DELETE FROM bookmarks WHERE book = ? AND id = ?", (book, bookmark))
        return result.rowcount == 1
