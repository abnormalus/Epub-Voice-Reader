"""Read Calibre metadata without modifying the library."""

import sqlite3
from contextlib import contextmanager

BOOKS = """
    FROM books b JOIN data d ON d.book = b.id AND d.format = 'EPUB'
"""
AUTHORS = """
    SELECT a.name FROM books_authors_link l JOIN authors a ON a.id = l.author
    WHERE l.book = b.id ORDER BY l.id
"""
TAGS = """
    SELECT t.name FROM books_tags_link l JOIN tags t ON t.id = l.tag
    WHERE l.book = b.id ORDER BY t.name
"""


@contextmanager
def catalogue(root):
    """Open the host's Calibre database read-only for the duration of a request."""
    path = root / "metadata.db"
    uri = path.as_uri() + "?mode=ro"
    db = None
    try:
        db = sqlite3.connect(uri, uri=True)
        db.execute("SELECT 1 FROM books LIMIT 1")
    except sqlite3.OperationalError as error:
        if db is not None:
            db.close()
        if (not path.is_file() or path.with_name("metadata.db-wal").exists()
                or error.sqlite_errorcode not in (sqlite3.SQLITE_PERM, sqlite3.SQLITE_CANTOPEN,
                                                  sqlite3.SQLITE_READONLY)):
            raise
        # A read-only mount may prohibit SQLite's WAL setup for a closed library.
        db = sqlite3.connect(uri + "&immutable=1", uri=True)
    try:
        db.row_factory = sqlite3.Row
        db.create_function("casefold", 1, lambda value: (value or "").casefold())
        yield db
    finally:
        db.close()


def genre_values(db):
    """Find Calibre's optional Genre column and its book-specific value query."""
    column = db.execute("""
        SELECT id, normalized FROM custom_columns
        WHERE mark_for_delete = 0 AND datatype IN ('text', 'enumeration')
          AND (lower(label) IN ('genre', 'genres') OR lower(name) IN ('genre', 'genres'))
        ORDER BY id LIMIT 1
    """).fetchone()
    if column is None:
        return TAGS, None
    number = int(column["id"])
    if column["normalized"]:
        return f"""
            SELECT g.value AS name FROM books_custom_column_{number}_link l
            JOIN custom_column_{number} g ON g.id = l.value WHERE l.book = b.id
        """, number
    return f"SELECT g.value AS name FROM custom_column_{number} g WHERE g.book = b.id", number


def listing(db, query, author, genre, page, size=30):
    """Return an EPUB catalogue page and the available author and genre filters."""
    genres, genre_column = genre_values(db)
    conditions, parameters = [], []
    for word in query.casefold().split():
        fields = (
            "instr(casefold(b.title), ?) > 0",
            *(f"EXISTS (SELECT 1 FROM ({values}) WHERE instr(casefold(name), ?) > 0)"
              for values in dict.fromkeys((AUTHORS, TAGS, genres))),
        )
        conditions.append("(" + " OR ".join(fields) + ")")
        parameters.extend([word] * len(fields))
    if author:
        conditions.append(f"? IN ({AUTHORS})")
        parameters.append(author)
    if genre:
        conditions.append(f"? IN ({TAGS})" if genres == TAGS else
                          f"(? IN ({TAGS}) OR ? IN ({genres}))")
        parameters.extend([genre] if genres == TAGS else [genre, genre])
    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    total = db.execute("SELECT count(*) " + BOOKS + where, parameters).fetchone()[0]
    page = min(page, max(1, (total + size - 1) // size))
    rows = db.execute(
        "SELECT b.id, b.title, b.has_cover " + BOOKS + where
        + " ORDER BY b.sort COLLATE NOCASE, b.id LIMIT ? OFFSET ?",
        (*parameters, size, (page - 1) * size),
    ).fetchall()
    books = []
    for row in rows:
        item = dict(row)
        # Fetch all metadata values for the card, including co-authors.
        for key, values in (("authors", AUTHORS), ("tags", TAGS)):
            item[key] = [record[0] for record in db.execute(
                values.replace("l.book = b.id", "l.book = ?"), (row["id"],)
            )]
        if genres != TAGS:
            item["genres"] = [record[0] for record in db.execute(
                genres.replace("= b.id", "= ?"), (row["id"],)
            )]
        books.append(item)

    authors = [row[0] for row in db.execute("""
        SELECT DISTINCT a.name FROM authors a JOIN books_authors_link l ON a.id = l.author
        JOIN data d ON d.book = l.book AND d.format = 'EPUB' ORDER BY a.name COLLATE NOCASE
    """)]
    genre_names = {row[0] for row in db.execute("""
        SELECT DISTINCT t.name FROM tags t JOIN books_tags_link l ON t.id = l.tag
        JOIN data d ON d.book = l.book AND d.format = 'EPUB'
    """)}
    if genre_column is not None:
        genre_names.update(row[0] for row in db.execute(
            f"SELECT DISTINCT value FROM custom_column_{genre_column} WHERE value IS NOT NULL"
        ))
    genre_names = sorted(genre_names, key=str.casefold)
    return books, authors, genre_names, total, page


def book_record(db, book_id):
    return db.execute(
        "SELECT b.title, b.uuid, b.path, b.has_cover, d.name " + BOOKS + " WHERE b.id = ?",
        (book_id,),
    ).fetchone()


def book_file(root, book, filename):
    """Resolve the file only if it exists inside the mounted Calibre root."""
    path = (root / book["path"] / filename).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        return None
    return path
