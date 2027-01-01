import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from culegere import ai, cli, core, enrichment, manual
from culegere.core import ADMIN, Actor, PermissionDenied
from culegere.db import SCHEMA_VERSION, Database
from culegere.webapp import create_app

SAMPLE = Path("samples/manuals/matematica-8-2025.pdf")
needs_sample = pytest.mark.skipif(not SAMPLE.is_file(), reason="manual sample is not present")
NOW = "2026-12-24T00:00:00+00:00"
SCALE = 0.3

V2_SCHEMA = """
CREATE TABLE sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    filename TEXT NOT NULL,
    sha256 TEXT NOT NULL UNIQUE,
    page_count INTEGER NOT NULL,
    format TEXT NOT NULL DEFAULT 'current'
        CHECK (format IN ('current', 'ai_pdf', 'typed')),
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
    transcription_latex TEXT,
    choices_json TEXT,
    answer_kind TEXT CHECK (answer_kind IN ('letter', 'image')),
    answer_letter TEXT,
    answer_image_file TEXT,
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
        CHECK (operation IN ('segment_page', 'enrich_exercise', 'classify_typed')),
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
"""


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0
        self.prompts = []
        self.images = []

    def complete(self, prompt, images=None):
        self.prompts.append(prompt)
        self.images.append(images)
        response = self.responses[self.calls]
        self.calls += 1
        if isinstance(response, Exception):
            raise response
        if isinstance(response, str):
            return ai.AIResult(response, 100, 50, 0.001)
        return ai.AIResult(json.dumps(response), 100, 50, 0.001)


def _import(bank, section="1.1", topic_ids=None):
    return core.import_manual(ADMIN, bank, SAMPLE, section, scale=SCALE, topic_ids=topic_ids)


def _expected_1_1():
    return [("1.1 Probleme propuse", str(n)) for n in range(1, 11)] + [
        ("1.1 Autoevaluare", str(n)) for n in range(1, 4)
    ]


# --- schema v3 and migration ------------------------------------------------


def test_schema_v3_accepts_manual_and_number_label(tmp_path):
    with Database(tmp_path / "bank") as db:
        assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        source_id = db.create_source(
            filename="manual.pdf",
            sha256="manual-sha",
            page_count=5,
            format="manual",
            original_path="originals/manual-sha.pdf",
            imported_at=NOW,
        )
        exercise_id = db.insert_exercise(
            source_id=source_id,
            position=1,
            section_label="1.1 Probleme propuse",
            number_label="4",
            created_at=NOW,
            updated_at=NOW,
        )
        exercise = db.get_exercise(exercise_id)
        assert exercise["number_label"] == "4"
        assert exercise["section_label"] == "1.1 Probleme propuse"
        assert exercise["subject"] is None
        assert exercise["exercise_number"] is None


def test_v2_bank_migrates_to_v7_preserving_data(tmp_path):
    bank = tmp_path / "bank"
    bank.mkdir()
    connection = sqlite3.connect(bank / "culegere.sqlite3")
    connection.executescript(V2_SCHEMA)
    connection.execute(
        """
        INSERT INTO sources (id, filename, sha256, page_count, format, original_path, imported_at)
        VALUES (1, 'examen.pdf', 'sha1', 2, 'typed', 'originals/sha1.pdf', ?)
        """,
        (NOW,),
    )
    connection.execute(
        """
        INSERT INTO exercises (
            id, source_id, position, section_label, transcription_latex, created_at, updated_at
        ) VALUES (1, 1, 1, 'Partea I', '1+1', ?, ?)
        """,
        (NOW, NOW),
    )
    connection.execute(
        """
        INSERT INTO exercise_images (
            exercise_id, part, filename, page, bbox_x, bbox_y, bbox_width, bbox_height
        ) VALUES (1, 1, 'images/1/ex-01-part-1.png', 1, 0, 0, 10, 10)
        """
    )
    connection.execute(
        "INSERT INTO units (id, grade, domain, name) VALUES (1, 8, 'Numere', 'Unit')"
    )
    connection.execute(
        "INSERT INTO topics (id, unit_id, grade, name, position) VALUES ('X01', 1, 8, 'T', 1)"
    )
    connection.execute("INSERT INTO exercise_topics (exercise_id, topic_id) VALUES (1, 'X01')")
    connection.execute(
        """
        INSERT INTO ai_calls (
            at, operation, model, source_id, exercise_id, prompt_tokens,
            completion_tokens, cost_usd, status
        ) VALUES (?, 'enrich_exercise', 'model', 1, 1, 10, 5, 0.001, 'ok')
        """,
        (NOW,),
    )
    connection.execute("PRAGMA user_version = 2")
    connection.commit()
    connection.close()

    with Database(bank) as db:
        assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        source = db.get_source(1)
        assert source is not None
        assert source["format"] == "typed"
        exercise = db.get_exercise(1)
        assert exercise is not None
        assert exercise["transcription_latex"] == "1+1"
        assert exercise["number_label"] is None
        assert exercise["images"][0]["filename"] == "images/1/ex-01-part-1.png"
        # Old T01-T74 links are invalid, so the rebuilt link table starts empty.
        assert exercise["topic_ids"] == []
        tables = {
            row[0] for row in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert "units" not in tables and "topics" not in tables
        assert [
            row["table"] for row in db.conn.execute("PRAGMA foreign_key_list(exercise_topics)")
        ] == ["exercises"]
        assert len(db.list_ai_calls()) == 1
        assert db.conn.execute("PRAGMA foreign_key_check").fetchall() == []
        new_source_id = db.create_source(
            filename="manual.pdf",
            sha256="sha-manual",
            page_count=1,
            format="manual",
            original_path="originals/sha-manual.pdf",
            imported_at=NOW,
        )
        db.insert_exercise(
            source_id=new_source_id,
            position=1,
            section_label="1.1 Probleme propuse",
            number_label="1",
            created_at=NOW,
            updated_at=NOW,
        )


def test_import_manual_requires_admin(tmp_path):
    with pytest.raises(PermissionDenied):
        core.import_manual(Actor("teacher"), tmp_path / "bank", SAMPLE, "1.1")


# --- imports, re-imports and merging ---------------------------------------


@needs_sample
def test_cli_import_manual_section_1_1(tmp_path, capsys):
    bank = tmp_path / "bank"
    code = cli.main(
        [
            "import-manual",
            str(SAMPLE),
            "--section",
            "1.1",
            "--bank",
            str(bank),
            "--scale",
            str(SCALE),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "Importat: matematica-8-2025.pdf" in out
    assert "Exerciții: 13" in out

    sources = core.list_sources(ADMIN, bank)
    assert len(sources) == 1
    source = sources[0]
    assert source["format"] == "manual"
    assert source["filename"] == "matematica-8-2025.pdf"
    assert source["exercise_count"] == 13
    original = bank / "originals" / f"{source['sha256']}.pdf"
    assert original.is_file()

    exercises = core.list_exercises(ADMIN, bank)
    assert len(exercises) == 13
    assert [(e["section_label"], e["number_label"]) for e in exercises] == _expected_1_1()
    assert [e["position"] for e in exercises] == list(range(1, 14))
    for exercise in exercises:
        assert exercise["subject"] is None
        assert exercise["exercise_number"] is None
        assert exercise["answer_kind"] is None
        assert exercise["images"]
        for image in exercise["images"]:
            assert (bank / image["filename"]).is_file()


@needs_sample
def test_reimport_keeps_edited_and_orphans(tmp_path):
    bank = tmp_path / "bank"
    first = _import(bank)
    assert not first.already_imported
    assert first.exercises_created == 13
    exercises = core.list_exercises(ADMIN, bank)
    source_id = first.source_id
    edited_id = exercises[3]["id"]
    edited = core.edit_exercise(
        ADMIN, bank, edited_id, {"transcription_latex": "Text editat manual"}
    )
    assert edited["edited_by_user"] == 1
    with Database(bank) as db:
        orphan_id = db.insert_exercise(
            source_id=source_id,
            position=99,
            section_label="1.9 Probleme propuse",
            number_label="1",
            created_at=NOW,
            updated_at=NOW,
        )

    again = _import(bank)
    assert again.already_imported
    assert again.exercises_created == 0
    assert again.exercises_updated == 12
    assert again.exercises_kept_edited == 1
    assert again.exercises_kept_orphaned == 1
    assert again.exercise_count == 14
    assert core.read_exercise(ADMIN, bank, edited_id)["transcription_latex"] == "Text editat manual"
    assert core.read_exercise(ADMIN, bank, orphan_id)["section_label"] == "1.9 Probleme propuse"
    after = core.list_exercises(ADMIN, bank, source_id=source_id)
    assert len(after) == 14


@needs_sample
def test_import_second_section_appends_to_same_source(tmp_path):
    bank = tmp_path / "bank"
    first = _import(bank, "1.1")
    source_id = first.source_id
    before = core.list_exercises(ADMIN, bank, source_id=source_id)
    snapshot = [
        (
            e["id"],
            e["position"],
            e["section_label"],
            e["number_label"],
            [image["filename"] for image in e["images"]],
        )
        for e in before
    ]

    second = _import(bank, "1.2")
    assert second.source_id == source_id
    assert second.exercises_created == 17
    assert second.exercise_count == 30
    after = core.list_exercises(ADMIN, bank, source_id=source_id)
    first_section = [e for e in after if e["section_label"].startswith("1.1 ")]
    assert [
        (
            e["id"],
            e["position"],
            e["section_label"],
            e["number_label"],
            [image["filename"] for image in e["images"]],
        )
        for e in first_section
    ] == snapshot
    new_exercises = [e for e in after if e["section_label"].startswith("1.2 ")]
    assert len(new_exercises) == 17
    assert all(e["position"] > 13 for e in new_exercises)
    assert len({e["position"] for e in after}) == 30


# --- topics and enrichment --------------------------------------------------


@needs_sample
def test_topic_flag_and_enrichment_lesson_context_and_merge(tmp_path, monkeypatch, capsys):
    bank = tmp_path / "bank"
    summary = _import(bank, "1.1", topic_ids=["A3.1.a.1"])
    exercises = core.list_exercises(ADMIN, bank, source_id=summary.source_id)
    assert all(list(e["topic_ids"]) == ["A3.1.a.1"] for e in exercises)

    title = manual.lesson_title(SAMPLE, "1.1")
    assert title is not None
    assert "Lec" in title
    assert "Mulțimi definite" in title
    assert manual.lesson_title(SAMPLE, "9.9") is None

    responses = [
        {
            "transcription_latex": f"Exercițiul {e['number_label']} transcris",
            "choices": [],
        }
        for e in exercises
    ]
    batches = [
        {"results": [{"index": i, "topic_ids": ["A1.2.b.1.2"]} for i in range(size)]}
        for size in (5, 5, 3)
    ]
    fake = FakeClient(responses + batches)
    enriched = enrichment.enrich_exercises(ADMIN, bank, source_id=summary.source_id, client=fake)
    assert enriched.enriched == 13
    assert enriched.failed == 0
    assert enriched.cost_usd > 0
    assert fake.calls == 16
    transcribe_prompts = fake.prompts[:13]
    classify_prompts = fake.prompts[13:]
    assert all("secțiunea 1.1" in prompt for prompt in transcribe_prompts)
    assert all(title in prompt for prompt in transcribe_prompts)
    assert all("Context:" in prompt for prompt in transcribe_prompts)
    assert all("Context:" not in prompt for prompt in classify_prompts)
    assert all(len(images) == 1 for images in fake.images[:13])
    assert all(images is None for images in fake.images[13:])
    after = core.list_exercises(ADMIN, bank, source_id=summary.source_id)
    assert all(set(e["topic_ids"]) == {"A3.1.a.1", "A1.2.b.1.2"} for e in after)
    assert all(e["transcription_latex"].endswith("transcris") for e in after)

    force_fake = FakeClient(
        [
            {"results": [{"index": i, "topic_ids": ["A1.2.b.1.4"]} for i in range(size)]}
            for size in (5, 5, 3)
        ]
    )
    forced = enrichment.enrich_exercises(
        ADMIN, bank, source_id=summary.source_id, client=force_fake, force=True
    )
    assert forced.enriched == 13
    assert force_fake.calls == 3
    assert all(images is None for images in force_fake.images)
    after_force = core.list_exercises(ADMIN, bank, source_id=summary.source_id)
    assert all(set(e["topic_ids"]) == {"A3.1.a.1", "A1.2.b.1.2", "A1.2.b.1.4"} for e in after_force)
    assert all(e["transcription_latex"].endswith("transcris") for e in after_force)

    capped = enrichment.enrich_exercises(
        ADMIN,
        bank,
        source_id=summary.source_id,
        client=FakeClient([]),
        force=True,
        max_cost=0.0,
    )
    assert capped.stopped_at_cost_limit
    assert capped.enriched == 0

    assert (
        cli.main(
            [
                "import-manual",
                str(SAMPLE),
                "--section",
                "1.1",
                "--bank",
                str(bank),
                "--topic",
                "Z99",
            ]
        )
        == 1
    )
    assert "Eroare:" in capsys.readouterr().out

    missing_bank = tmp_path / "missing-bank"
    monkeypatch.setattr(ai, "get_api_key", lambda: None)
    code = cli.main(
        [
            "import-manual",
            str(SAMPLE),
            "--section",
            "1.1",
            "--bank",
            str(missing_bank),
            "--enrich",
        ]
    )
    assert code == 1
    assert "Eroare:" in capsys.readouterr().out
    assert not missing_bank.exists()


@needs_sample
def test_topic_flag_at_cli_and_invalid_topic_no_write(tmp_path, capsys):
    bank = tmp_path / "bank"
    code = cli.main(
        [
            "import-manual",
            str(SAMPLE),
            "--section",
            "1.1",
            "--bank",
            str(bank),
            "--topic",
            "A3.1.a.1",
            "--scale",
            str(SCALE),
        ]
    )
    assert code == 0
    exercises = core.list_exercises(ADMIN, bank)
    assert len(exercises) == 13
    assert all(list(e["topic_ids"]) == ["A3.1.a.1"] for e in exercises)

    fresh = tmp_path / "fresh-bank"
    with pytest.raises(ValueError):
        _import(fresh, "1.1", topic_ids=["Z99"])
    assert core.list_sources(ADMIN, fresh) == []
    assert core.list_exercises(ADMIN, fresh) == []


# --- search and web ---------------------------------------------------------


@needs_sample
def test_search_list_and_web_for_manual_source(tmp_path, capsys, login):
    bank = tmp_path / "bank"
    summary = _import(bank, "1.1", topic_ids=["A3.1.a.1"])
    found = core.search_exercises(ADMIN, bank, topic_id="A3.1.a.1", source_format="manual")
    assert len(found) == 13
    assert all(e["source_format"] == "manual" for e in found)
    assert len(core.search_exercises(ADMIN, bank, grade=8)) == 13
    hidden_id = found[0]["id"]
    core.hide_exercise(ADMIN, bank, hidden_id, True)
    assert (
        len(core.search_exercises(ADMIN, bank, topic_id="A3.1.a.1", source_format="manual")) == 12
    )
    assert (
        len(
            core.search_exercises(
                ADMIN,
                bank,
                topic_id="A3.1.a.1",
                source_format="manual",
                include_hidden=True,
            )
        )
        == 13
    )
    core.hide_exercise(ADMIN, bank, hidden_id, False)

    assert (
        cli.main(["search", "--bank", str(bank), "--format", "manual", "--topic", "A3.1.a.1"]) == 0
    )
    search_out = capsys.readouterr().out
    assert "[matematica-8-2025.pdf]" in search_out
    assert "1.1 Probleme propuse, Exercițiul 4" in search_out
    assert cli.main(["list", "--bank", str(bank), "--source", str(summary.source_id)]) == 0
    list_out = capsys.readouterr().out
    assert "1.1 Probleme propuse — 4." in list_out

    exercises = core.list_exercises(ADMIN, bank, source_id=summary.source_id)
    enriched_exercise = next(
        e
        for e in exercises
        if e["section_label"] == "1.1 Probleme propuse" and e["number_label"] == "4"
    )
    core.save_enrichment(
        ADMIN,
        bank,
        enriched_exercise["id"],
        "Text transcris $x^2$",
        [],
        ["A3.1.a.1", "A1.2.b.1.2"],
    )
    core.create_admin("admin", "password", bank)
    client = TestClient(create_app(bank))
    login(client)
    sources_page = client.get("/sources")
    assert sources_page.status_code == 200
    assert "matematica-8-2025.pdf" in sources_page.text
    source_page = client.get(f"/sources/{summary.source_id}")
    assert source_page.status_code == 200
    assert "1.1 Probleme propuse" in source_page.text
    assert "Exercițiul 4" in source_page.text
    assert "Exercițiul 12" not in source_page.text
    assert "Subiectul" not in source_page.text
    exercise_page = client.get(f"/sources/{summary.source_id}/exercises/{enriched_exercise['id']}")
    assert exercise_page.status_code == 200
    assert "1.1 Probleme propuse, Exercițiul 4" in exercise_page.text
    assert "Text transcris $x^2$" in exercise_page.text
    assert "Adunarea, scăderea și desfacerea parantezelor" in exercise_page.text
    assert enriched_exercise["images"][0]["filename"] in exercise_page.text
