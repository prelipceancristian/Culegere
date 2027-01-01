"""SQLite bank: schema, migrations and all SQL access.

Every query in the project lives in this module. Core and CLI call these
methods and never issue SQL themselves.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

DB_FILENAME = "culegere.sqlite3"
ORIGINALS_DIR = "originals"
IMAGES_DIR = "images"
SCHEMA_VERSION = 6
TAXONOMY_PATH = Path(__file__).resolve().parents[2] / "specs" / "taxonomy.json"

SCHEMA = """
CREATE TABLE sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    filename TEXT NOT NULL,
    sha256 TEXT NOT NULL UNIQUE,
    page_count INTEGER NOT NULL,
    format TEXT NOT NULL DEFAULT 'current'
        CHECK (format IN ('current', 'ai_pdf', 'typed', 'manual')),
    original_path TEXT NOT NULL,
    imported_at TEXT NOT NULL
);

CREATE TABLE exercises (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    subject INTEGER CHECK (subject IS NULL OR subject BETWEEN 1 AND 3),
    exercise_number INTEGER CHECK (exercise_number IS NULL OR exercise_number BETWEEN 1 AND 6),
    position INTEGER,
    section_label TEXT,
    number_label TEXT,
    transcription_latex TEXT,
    choices_json TEXT,
    answer_kind TEXT CHECK (answer_kind IN ('letter', 'image')),
    answer_letter TEXT,
    answer_image_file TEXT,
    item_type TEXT,
    answer_json TEXT,
    edited_by_user INTEGER NOT NULL DEFAULT 0 CHECK (edited_by_user IN (0, 1)),
    hidden INTEGER NOT NULL DEFAULT 0 CHECK (hidden IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE UNIQUE INDEX exercises_source_subject_number
    ON exercises(source_id, subject, exercise_number)
    WHERE subject IS NOT NULL AND exercise_number IS NOT NULL;
CREATE INDEX exercises_source_position ON exercises(source_id, position);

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

CREATE TABLE units (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    grade INTEGER NOT NULL CHECK (grade BETWEEN 5 AND 8),
    domain TEXT NOT NULL,
    name TEXT NOT NULL,
    UNIQUE (grade, name)
);

CREATE TABLE topics (
    id TEXT PRIMARY KEY,
    unit_id INTEGER NOT NULL REFERENCES units(id) ON DELETE CASCADE,
    grade INTEGER NOT NULL CHECK (grade BETWEEN 5 AND 8),
    name TEXT NOT NULL,
    position INTEGER NOT NULL,
    UNIQUE (unit_id, name)
);

CREATE TABLE exercise_topics (
    exercise_id INTEGER NOT NULL REFERENCES exercises(id) ON DELETE CASCADE,
    topic_id TEXT NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
    PRIMARY KEY (exercise_id, topic_id)
);

CREATE TABLE ai_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    operation TEXT NOT NULL
        CHECK (
            operation IN (
                'segment_page', 'enrich_exercise', 'classify_typed', 'transcribe', 'classify'
            )
        ),
    model TEXT NOT NULL,
    source_id INTEGER REFERENCES sources(id) ON DELETE SET NULL,
    exercise_id INTEGER REFERENCES exercises(id) ON DELETE SET NULL,
    page INTEGER,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0,
    status TEXT NOT NULL CHECK (status IN ('ok', 'error')),
    error TEXT
);

CREATE TABLE users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'admin' CHECK (role IN ('admin', 'teacher')),
    created_at TEXT NOT NULL
);
"""

EXERCISE_FIELDS = {
    "transcription_latex",
    "choices_json",
    "answer_kind",
    "answer_letter",
    "answer_image_file",
    "item_type",
    "answer_json",
    "section_label",
    "position",
    "edited_by_user",
    "hidden",
    "updated_at",
}

IMAGE_FIELDS = ("part", "filename", "page", "bbox_x", "bbox_y", "bbox_width", "bbox_height")


class UnsupportedSchema(Exception):
    """The database schema version cannot be opened by this version."""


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
        if version == 0:
            self.conn.executescript(SCHEMA)
            self.conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            self._seed_taxonomy()
        elif version == 1:
            self.close()
            raise UnsupportedSchema(
                "Banca are schema versiunea 1, care nu mai este suportată. "
                "Șterge directorul băncii și reimportă fișierele."
            )
        elif version == 2:
            self._migrate_v2_to_v3()
            self._migrate_v3_to_v4()
            self._migrate_v4_to_v5()
            self._migrate_v5_to_v6()
        elif version == 3:
            self._migrate_v3_to_v4()
            self._migrate_v4_to_v5()
            self._migrate_v5_to_v6()
        elif version == 4:
            self._migrate_v4_to_v5()
            self._migrate_v5_to_v6()
        elif version == 5:
            self._migrate_v5_to_v6()
        elif version > SCHEMA_VERSION:
            self.close()
            raise UnsupportedSchema(f"database schema version {version} is newer than supported")

    def _migrate_v2_to_v3(self) -> None:
        self.conn.execute("PRAGMA foreign_keys = OFF")
        try:
            with self.transaction():
                self.conn.execute(
                    """
                    CREATE TABLE sources_v3 (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        filename TEXT NOT NULL,
                        sha256 TEXT NOT NULL UNIQUE,
                        page_count INTEGER NOT NULL,
                        format TEXT NOT NULL DEFAULT 'current'
                            CHECK (format IN ('current', 'ai_pdf', 'typed', 'manual')),
                        original_path TEXT NOT NULL,
                        imported_at TEXT NOT NULL
                    )
                    """
                )
                self.conn.execute(
                    """
                    INSERT INTO sources_v3 (
                        id, filename, sha256, page_count, format, original_path, imported_at
                    )
                    SELECT id, filename, sha256, page_count, format, original_path, imported_at
                    FROM sources
                    """
                )
                self.conn.execute("DROP TABLE sources")
                self.conn.execute("ALTER TABLE sources_v3 RENAME TO sources")
                self.conn.execute("ALTER TABLE exercises ADD COLUMN number_label TEXT")
                self.conn.execute("PRAGMA user_version = 3")
        finally:
            self.conn.execute("PRAGMA foreign_keys = ON")

    def _migrate_v3_to_v4(self) -> None:
        with self.transaction():
            self.conn.execute("ALTER TABLE exercises ADD COLUMN item_type TEXT")
            self.conn.execute("ALTER TABLE exercises ADD COLUMN answer_json TEXT")
            self.conn.execute("PRAGMA user_version = 4")

    def _migrate_v4_to_v5(self) -> None:
        with self.transaction():
            self.conn.execute(
                """
                CREATE TABLE users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'admin' CHECK (role IN ('admin', 'teacher')),
                    created_at TEXT NOT NULL
                )
                """
            )
            self.conn.execute("PRAGMA user_version = 5")

    def _migrate_v5_to_v6(self) -> None:
        self.conn.execute("PRAGMA foreign_keys = OFF")
        try:
            with self.transaction():
                self.conn.execute(
                    """
                    CREATE TABLE ai_calls_v6 (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        at TEXT NOT NULL,
                        operation TEXT NOT NULL
                            CHECK (
                                operation IN (
                                    'segment_page', 'enrich_exercise', 'classify_typed',
                                    'transcribe', 'classify'
                                )
                            ),
                        model TEXT NOT NULL,
                        source_id INTEGER REFERENCES sources(id) ON DELETE SET NULL,
                        exercise_id INTEGER REFERENCES exercises(id) ON DELETE SET NULL,
                        page INTEGER,
                        prompt_tokens INTEGER NOT NULL DEFAULT 0,
                        completion_tokens INTEGER NOT NULL DEFAULT 0,
                        cost_usd REAL NOT NULL DEFAULT 0,
                        status TEXT NOT NULL CHECK (status IN ('ok', 'error')),
                        error TEXT
                    )
                    """
                )
                self.conn.execute(
                    """
                    INSERT INTO ai_calls_v6 (
                        id, at, operation, model, source_id, exercise_id, page,
                        prompt_tokens, completion_tokens, cost_usd, status, error
                    )
                    SELECT id, at, operation, model, source_id, exercise_id, page,
                           prompt_tokens, completion_tokens, cost_usd, status, error
                    FROM ai_calls
                    """
                )
                self.conn.execute("DROP TABLE ai_calls")
                self.conn.execute("ALTER TABLE ai_calls_v6 RENAME TO ai_calls")
                self.conn.execute("PRAGMA user_version = 6")
        finally:
            self.conn.execute("PRAGMA foreign_keys = ON")

    def _seed_taxonomy(self) -> None:
        path = TAXONOMY_PATH
        if not path.is_file():
            return
        data = json.loads(path.read_text(encoding="utf-8"))
        with self.transaction():
            for grade in ("5", "6", "7", "8"):
                for unit in data["grades"].get(grade, []):
                    row = self.conn.execute(
                        "SELECT id FROM units WHERE grade = ? AND name = ?",
                        (int(grade), unit["unit"]),
                    ).fetchone()
                    if row is None:
                        cur = self.conn.execute(
                            "INSERT INTO units (grade, domain, name) VALUES (?, ?, ?)",
                            (int(grade), unit["domain"], unit["unit"]),
                        )
                        unit_id = int(cur.lastrowid)
                    else:
                        unit_id = int(row["id"])
                    for position, topic in enumerate(unit["topics"], start=1):
                        if isinstance(topic, str):
                            topic_id = f"T{position:02d}"
                            name = topic
                        else:
                            topic_id = topic["id"]
                            name = topic["name"]
                        self.conn.execute(
                            """
                            INSERT OR IGNORE INTO topics (id, unit_id, grade, name, position)
                            VALUES (?, ?, ?, ?, ?)
                            """,
                            (topic_id, unit_id, int(grade), name, position),
                        )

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
        exercise["topics"] = self.get_exercise_topics(exercise_id)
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
            clauses.append("e.source_id = ?")
            params.append(source_id)
        if not include_hidden:
            clauses.append("e.hidden = 0")
        if subject is not None:
            clauses.append("e.subject = ?")
            params.append(subject)
        if exercise_number is not None:
            clauses.append("e.exercise_number = ?")
            params.append(exercise_number)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self.conn.execute(
            f"""
            SELECT e.*, s.format AS source_format, s.filename AS source_filename,
                   s.original_path AS source_original_path
            FROM exercises e
            JOIN sources s ON s.id = e.source_id
            {where}
            ORDER BY e.source_id, COALESCE(e.position, 0), e.subject, e.exercise_number, e.id
            """,
            params,
        ).fetchall()
        exercises = []
        for row in rows:
            exercise = dict(row)
            exercise["images"] = self.list_exercise_images(exercise["id"])
            exercise["topics"] = self.get_exercise_topics(exercise["id"])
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
        subject: int | None = None,
        exercise_number: int | None = None,
        answer_kind: str | None = None,
        answer_letter: str | None = None,
        answer_image_file: str | None = None,
        created_at: str = "",
        updated_at: str = "",
        position: int | None = None,
        section_label: str | None = None,
        number_label: str | None = None,
        transcription_latex: str | None = None,
        choices_json: str | None = None,
        item_type: str | None = None,
        answer_json: str | None = None,
    ) -> int:
        if position is None and subject is not None and exercise_number is not None:
            position = (subject - 1) * 6 + exercise_number
        cur = self.conn.execute(
            """
            INSERT INTO exercises (
                source_id, subject, exercise_number, position, section_label, number_label,
                transcription_latex, choices_json,
                answer_kind, answer_letter, answer_image_file,
                item_type, answer_json,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                source_id,
                subject,
                exercise_number,
                position,
                section_label,
                number_label,
                transcription_latex,
                choices_json,
                answer_kind,
                answer_letter,
                answer_image_file,
                item_type,
                answer_json,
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

    # --- taxonomy ------------------------------------------------------------

    def list_taxonomy(self) -> list[dict]:
        rows = self.conn.execute(
            """
            SELECT t.id, t.name, t.grade, t.unit_id, u.name AS unit_name, u.domain,
                   t.position
            FROM topics t
            JOIN units u ON u.id = t.unit_id
            ORDER BY t.grade, u.id, t.position, t.id
            """
        ).fetchall()
        return [dict(r) for r in rows]

    def get_topic(self, topic_id: str) -> dict | None:
        row = self.conn.execute(
            """
            SELECT t.id, t.name, t.grade, t.unit_id, u.name AS unit_name
            FROM topics t JOIN units u ON u.id = t.unit_id
            WHERE t.id = ?
            """,
            (topic_id,),
        ).fetchone()
        return dict(row) if row else None

    def get_exercise_topics(self, exercise_id: int) -> list[dict]:
        rows = self.conn.execute(
            """
            SELECT t.id, t.name, t.grade, t.unit_id
            FROM exercise_topics et
            JOIN topics t ON t.id = et.topic_id
            WHERE et.exercise_id = ?
            ORDER BY t.grade, t.id
            """,
            (exercise_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def replace_exercise_topics(self, exercise_id: int, topic_ids: list[str]) -> None:
        self.conn.execute("DELETE FROM exercise_topics WHERE exercise_id = ?", (exercise_id,))
        for topic_id in topic_ids:
            self.conn.execute(
                "INSERT INTO exercise_topics (exercise_id, topic_id) VALUES (?, ?)",
                (exercise_id, topic_id),
            )

    # --- AI calls ------------------------------------------------------------

    def insert_ai_call(
        self,
        *,
        at: str,
        operation: str,
        model: str,
        source_id: int | None,
        exercise_id: int | None,
        page: int | None,
        prompt_tokens: int,
        completion_tokens: int,
        cost_usd: float,
        status: str,
        error: str | None,
    ) -> int:
        cur = self.conn.execute(
            """
            INSERT INTO ai_calls (
                at, operation, model, source_id, exercise_id, page,
                prompt_tokens, completion_tokens, cost_usd, status, error
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                at,
                operation,
                model,
                source_id,
                exercise_id,
                page,
                prompt_tokens,
                completion_tokens,
                cost_usd,
                status,
                error,
            ),
        )
        return int(cur.lastrowid)

    def list_ai_calls(self) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM ai_calls ORDER BY id").fetchall()
        return [dict(r) for r in rows]

    def sum_ai_calls_cost(self) -> float:
        row = self.conn.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM ai_calls").fetchone()
        return float(row[0])

    # --- users ---------------------------------------------------------------

    def create_user(self, username: str, password_hash: str, role: str, created_at: str) -> int:
        cur = self.conn.execute(
            """
            INSERT INTO users (username, password_hash, role, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (username, password_hash, role, created_at),
        )
        return int(cur.lastrowid)

    def get_user(self, username: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        return dict(row) if row else None

    def admin_exists(self) -> bool:
        row = self.conn.execute("SELECT 1 FROM users WHERE role = 'admin' LIMIT 1").fetchone()
        return row is not None

    # --- search --------------------------------------------------------------

    def list_exercises_by_topics(
        self,
        topic_ids: list[str],
        include_hidden: bool = False,
    ) -> list[dict]:
        if not topic_ids:
            return []
        placeholders = ", ".join("?" for _ in topic_ids)
        clauses = [f"et.topic_id IN ({placeholders})"]
        params: list[object] = list(topic_ids)
        if not include_hidden:
            clauses.append("e.hidden = 0")
        rows = self.conn.execute(
            f"""
            SELECT DISTINCT e.*, s.format AS source_format, s.filename AS source_filename,
                   s.original_path AS source_original_path
            FROM exercises e
            JOIN sources s ON s.id = e.source_id
            JOIN exercise_topics et ON et.exercise_id = e.id
            WHERE {" AND ".join(clauses)}
            ORDER BY e.source_id, COALESCE(e.position, 0), e.id
            """,
            params,
        ).fetchall()
        exercises = []
        for row in rows:
            exercise = dict(row)
            exercise["images"] = self.list_exercise_images(exercise["id"])
            exercise["topics"] = self.get_exercise_topics(exercise["id"])
            exercises.append(exercise)
        return exercises

    def search_sheet_exercises(
        self,
        *,
        topic_ids: list[str] | None = None,
        grade: int | None = None,
        source_format: str | None = None,
        include_hidden: bool = False,
    ) -> list[dict]:
        clauses = []
        params: list[object] = []
        if not include_hidden:
            clauses.append("e.hidden = 0")
        if source_format is not None:
            clauses.append("s.format = ?")
            params.append(source_format)
        if topic_ids:
            placeholders = ", ".join("?" for _ in topic_ids)
            clauses.append(
                f"""
                EXISTS (
                    SELECT 1 FROM exercise_topics et
                    WHERE et.exercise_id = e.id AND et.topic_id IN ({placeholders})
                )
                """
            )
            params.extend(topic_ids)
        if grade is not None:
            clauses.append(
                """
                EXISTS (
                    SELECT 1 FROM exercise_topics et
                    JOIN topics t ON t.id = et.topic_id
                    WHERE et.exercise_id = e.id AND t.grade = ?
                )
                """
            )
            params.append(grade)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self.conn.execute(
            f"""
            SELECT e.*, s.format AS source_format, s.filename AS source_filename,
                   s.original_path AS source_original_path
            FROM exercises e
            JOIN sources s ON s.id = e.source_id
            {where}
            ORDER BY e.source_id, COALESCE(e.position, 0), e.id
            """,
            params,
        ).fetchall()
        exercises = []
        for row in rows:
            exercise = dict(row)
            exercise["images"] = self.list_exercise_images(exercise["id"])
            exercise["topics"] = self.get_exercise_topics(exercise["id"])
            exercises.append(exercise)
        return exercises

    def search_exercises(
        self,
        *,
        topic_id: str | None = None,
        grade: int | None = None,
        source_format: str | None = None,
        include_hidden: bool = False,
    ) -> list[dict]:
        clauses = []
        params: list[object] = []
        if not include_hidden:
            clauses.append("e.hidden = 0")
        if source_format is not None:
            clauses.append("s.format = ?")
            params.append(source_format)
        if topic_id is not None:
            clauses.append(
                """
                EXISTS (
                    SELECT 1 FROM exercise_topics et
                    WHERE et.exercise_id = e.id AND et.topic_id = ?
                )
                """
            )
            params.append(topic_id)
        if grade is not None:
            clauses.append(
                """
                EXISTS (
                    SELECT 1 FROM exercise_topics et
                    JOIN topics t ON t.id = et.topic_id
                    WHERE et.exercise_id = e.id AND t.grade = ?
                )
                """
            )
            params.append(grade)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self.conn.execute(
            f"""
            SELECT e.*, s.format AS source_format, s.filename AS source_filename,
                   s.original_path AS source_original_path
            FROM exercises e
            JOIN sources s ON s.id = e.source_id
            {where}
            ORDER BY e.source_id, COALESCE(e.position, 0), e.subject, e.exercise_number, e.id
            """,
            params,
        ).fetchall()
        exercises = []
        for row in rows:
            exercise = dict(row)
            exercise["images"] = self.list_exercise_images(exercise["id"])
            exercise["topics"] = self.get_exercise_topics(exercise["id"])
            exercises.append(exercise)
        return exercises
