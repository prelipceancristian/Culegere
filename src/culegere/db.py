"""SQLite bank: schema, migrations and all SQL access.

Every query in the project lives in this module. Core and CLI call these
methods and never issue SQL themselves.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

DB_FILENAME = "culegere.sqlite3"
ORIGINALS_DIR = "originals"
IMAGES_DIR = "images"
SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    filename TEXT NOT NULL,
    sha256 TEXT NOT NULL UNIQUE,
    page_count INTEGER NOT NULL,
    format TEXT NOT NULL DEFAULT 'current' CHECK (format IN ('current')),
    original_path TEXT NOT NULL,
    imported_at TEXT NOT NULL
);

CREATE TABLE exercises (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    subject INTEGER NOT NULL CHECK (subject BETWEEN 1 AND 3),
    exercise_number INTEGER NOT NULL CHECK (exercise_number BETWEEN 1 AND 6),
    transcription_latex TEXT,
    choices_json TEXT,
    answer_kind TEXT CHECK (answer_kind IN ('letter', 'image')),
    answer_letter TEXT,
    answer_image_file TEXT,
    edited_by_user INTEGER NOT NULL DEFAULT 0 CHECK (edited_by_user IN (0, 1)),
    hidden INTEGER NOT NULL DEFAULT 0 CHECK (hidden IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (source_id, subject, exercise_number)
);

CREATE TABLE exercise_images (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    exercise_id INTEGER NOT NULL REFERENCES exercises(id) ON DELETE CASCADE,
    part INTEGER NOT NULL,
    filename TEXT NOT NULL,
    page INTEGER NOT NULL,
    bbox_x INTEGER NOT NULL,
    bbox_y INTEGER NOT NULL,
    bbox_width INTEGER NOT NULL,
    bbox_height INTEGER NOT NULL,
    UNIQUE (exercise_id, part)
);
"""

EXERCISE_FIELDS = {
    "transcription_latex",
    "choices_json",
    "answer_kind",
    "answer_letter",
    "answer_image_file",
    "edited_by_user",
    "hidden",
    "updated_at",
}

IMAGE_FIELDS = ("part", "filename", "page", "bbox_x", "bbox_y", "bbox_width", "bbox_height")


class Database:
    """One SQLite database file inside a bank directory."""

    def __init__(self, bank_dir: Path):
        self.bank_dir = Path(bank_dir)
        self.bank_dir.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.bank_dir / DB_FILENAME, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self._migrate()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> Database:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _migrate(self) -> None:
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        if version < 1:
            self.conn.executescript(SCHEMA)
            self.conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        elif version > SCHEMA_VERSION:
            raise ValueError(f"database schema version {version} is newer than supported")

    @contextmanager
    def transaction(self) -> Iterator[Database]:
        self.conn.execute("BEGIN")
        try:
            yield self
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        else:
            self.conn.execute("COMMIT")

    # --- sources -------------------------------------------------------------

    def get_source(self, source_id: int) -> dict | None:
        row = self.conn.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
        return dict(row) if row else None

    def find_source_by_sha256(self, sha256: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM sources WHERE sha256 = ?", (sha256,)).fetchone()
        return dict(row) if row else None

    def list_sources(self) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM sources ORDER BY id").fetchall()
        return [dict(r) for r in rows]

    def create_source(
        self,
        filename: str,
        sha256: str,
        page_count: int,
        format: str,
        original_path: str,
        imported_at: str,
    ) -> int:
        cur = self.conn.execute(
            """
            INSERT INTO sources (filename, sha256, page_count, format, original_path, imported_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (filename, sha256, page_count, format, original_path, imported_at),
        )
        return int(cur.lastrowid)

    def update_source_metadata(self, source_id: int, page_count: int) -> None:
        self.conn.execute("UPDATE sources SET page_count = ? WHERE id = ?", (page_count, source_id))

    # --- exercises -----------------------------------------------------------

    def find_exercise(self, source_id: int, subject: int, exercise_number: int) -> dict | None:
        row = self.conn.execute(
            """
            SELECT * FROM exercises
            WHERE source_id = ? AND subject = ? AND exercise_number = ?
            """,
            (source_id, subject, exercise_number),
        ).fetchone()
        return dict(row) if row else None

    def get_exercise(self, exercise_id: int) -> dict | None:
        row = self.conn.execute("SELECT * FROM exercises WHERE id = ?", (exercise_id,)).fetchone()
        if row is None:
            return None
        exercise = dict(row)
        exercise["images"] = self.list_exercise_images(exercise_id)
        return exercise

    def list_exercises(
        self,
        source_id: int | None = None,
        include_hidden: bool = True,
        subject: int | None = None,
        exercise_number: int | None = None,
    ) -> list[dict]:
        clauses = []
        params: list[object] = []
        if source_id is not None:
            clauses.append("source_id = ?")
            params.append(source_id)
        if not include_hidden:
            clauses.append("hidden = 0")
        if subject is not None:
            clauses.append("subject = ?")
            params.append(subject)
        if exercise_number is not None:
            clauses.append("exercise_number = ?")
            params.append(exercise_number)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self.conn.execute(
            f"""
            SELECT * FROM exercises {where}
            ORDER BY source_id, subject, exercise_number
            """,
            params,
        ).fetchall()
        exercises = []
        for row in rows:
            exercise = dict(row)
            exercise["images"] = self.list_exercise_images(exercise["id"])
            exercises.append(exercise)
        return exercises

    def count_exercises(self, source_id: int | None = None) -> int:
        if source_id is None:
            row = self.conn.execute("SELECT COUNT(*) FROM exercises").fetchone()
        else:
            row = self.conn.execute(
                "SELECT COUNT(*) FROM exercises WHERE source_id = ?", (source_id,)
            ).fetchone()
        return int(row[0])

    def insert_exercise(
        self,
        source_id: int,
        subject: int,
        exercise_number: int,
        answer_kind: str | None,
        answer_letter: str | None,
        answer_image_file: str | None,
        created_at: str,
        updated_at: str,
    ) -> int:
        cur = self.conn.execute(
            """
            INSERT INTO exercises (
                source_id, subject, exercise_number,
                answer_kind, answer_letter, answer_image_file,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                source_id,
                subject,
                exercise_number,
                answer_kind,
                answer_letter,
                answer_image_file,
                created_at,
                updated_at,
            ),
        )
        return int(cur.lastrowid)

    def update_exercise_split(
        self,
        exercise_id: int,
        answer_kind: str | None,
        answer_letter: str | None,
        answer_image_file: str | None,
        updated_at: str,
    ) -> bool:
        """Refresh split-derived fields unless the exercise was edited by a user."""
        cur = self.conn.execute(
            """
            UPDATE exercises
            SET answer_kind = ?, answer_letter = ?, answer_image_file = ?, updated_at = ?
            WHERE id = ? AND edited_by_user = 0
            """,
            (answer_kind, answer_letter, answer_image_file, updated_at, exercise_id),
        )
        return cur.rowcount > 0

    def update_exercise_fields(self, exercise_id: int, fields: dict) -> None:
        """Update allowed exercise columns. Pass fields as a dict."""
        unknown = set(fields) - EXERCISE_FIELDS
        if unknown:
            raise ValueError(f"unknown exercise fields: {sorted(unknown)}")
        if not fields:
            return
        assignments = ", ".join(f"{name} = ?" for name in fields)
        values = [*fields.values(), exercise_id]
        self.conn.execute(f"UPDATE exercises SET {assignments} WHERE id = ?", values)

    def delete_exercise(self, exercise_id: int) -> None:
        self.conn.execute("DELETE FROM exercises WHERE id = ?", (exercise_id,))

    # --- exercise images -----------------------------------------------------

    def list_exercise_images(self, exercise_id: int) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM exercise_images WHERE exercise_id = ? ORDER BY part",
            (exercise_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def replace_exercise_images(self, exercise_id: int, images: list[dict]) -> list[str]:
        """Replace all images for an exercise. Returns the old filenames."""
        old = [
            row["filename"]
            for row in self.conn.execute(
                "SELECT filename FROM exercise_images WHERE exercise_id = ?", (exercise_id,)
            ).fetchall()
        ]
        self.conn.execute("DELETE FROM exercise_images WHERE exercise_id = ?", (exercise_id,))
        for image in images:
            values = [image[name] for name in IMAGE_FIELDS]
            self.conn.execute(
                """
                INSERT INTO exercise_images (
                    exercise_id, part, filename, page,
                    bbox_x, bbox_y, bbox_width, bbox_height
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (exercise_id, *values),
            )
        return old
