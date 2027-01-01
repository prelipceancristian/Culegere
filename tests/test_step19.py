import json
import sqlite3

import pytest
from PIL import Image

from culegere import ai, cli, core, enrichment
from culegere.core import ADMIN, ImportSummary
from culegere.db import SCHEMA_VERSION, Database

NOW = "2026-12-24T00:00:00+00:00"

OLD_AI_CALLS = """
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

V3_SCHEMA = (
    """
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
"""
    + OLD_AI_CALLS
)


class FakeClient:
    def __init__(self, responses, cost=0.001):
        self.responses = list(responses)
        self.cost = cost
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
            return ai.AIResult(response, 100, 50, self.cost)
        return ai.AIResult(json.dumps(response), 100, 50, self.cost)


def _source(db, sha, format="typed", filename="ex.json"):
    return db.create_source(
        filename=filename,
        sha256=sha,
        page_count=1,
        format=format,
        original_path=f"originals/{sha}.pdf",
        imported_at=NOW,
    )


def _exercise(
    db,
    bank,
    source_id,
    *,
    position,
    transcription=None,
    choices=None,
    topics=None,
    images=True,
    hidden=False,
    edited=False,
    section_label=None,
):
    exercise_id = db.insert_exercise(
        source_id=source_id,
        position=position,
        section_label=section_label,
        transcription_latex=transcription,
        choices_json=json.dumps(choices) if choices is not None else None,
        created_at=NOW,
        updated_at=NOW,
    )
    if images:
        image_dir = bank / "images" / str(source_id)
        image_dir.mkdir(parents=True, exist_ok=True)
        path = image_dir / f"ex-{exercise_id}.png"
        Image.new("RGB", (20, 10), "white").save(path)
        db.replace_exercise_images(
            exercise_id,
            [
                {
                    "part": 1,
                    "filename": f"images/{source_id}/ex-{exercise_id}.png",
                    "page": 1,
                    "bbox_x": 0,
                    "bbox_y": 0,
                    "bbox_width": 20,
                    "bbox_height": 10,
                }
            ],
        )
    if topics:
        db.replace_exercise_topics(exercise_id, topics)
    if hidden:
        db.update_exercise_fields(exercise_id, {"hidden": 1, "updated_at": NOW})
    if edited:
        db.update_exercise_fields(exercise_id, {"edited_by_user": 1, "updated_at": NOW})
    return exercise_id


def _catalog(bank):
    return ai.build_taxonomy_catalog(core.list_taxonomy(ADMIN, bank))


def _topics(bank, exercise_id):
    return core.read_exercise(ADMIN, bank, exercise_id)["topic_ids"]


# --- AC1: transcribe has no catalog and is skipped when text exists ---------


def test_transcribe_sends_image_without_catalog_and_manual_context(tmp_path):
    bank = tmp_path / "bank"
    with Database(bank) as db:
        typed_source = _source(db, "sha-typed", format="typed")
        manual_source = _source(db, "sha-manual", format="manual", filename="manual.pdf")
        typed_id = _exercise(db, bank, typed_source, position=1)
        manual_id = _exercise(
            db, bank, manual_source, position=1, section_label="1.1 Probleme propuse"
        )
    fake = FakeClient(
        [
            {"transcription_latex": "Transcriere A", "choices": ["a) 1"]},
            {"transcription_latex": "Transcriere B", "choices": []},
            {
                "results": [
                    {"index": 0, "topic_ids": ["A1.1.a.1"]},
                    {"index": 1, "topic_ids": ["A1.1.a.2"]},
                ]
            },
        ]
    )
    summary = enrichment.enrich_exercises(ADMIN, bank, client=fake)
    assert summary.enriched == 2
    assert summary.failed == 0
    assert fake.calls == 3
    catalog = _catalog(bank)
    assert catalog not in fake.prompts[0]
    assert catalog not in fake.prompts[1]
    assert "topic_ids" not in fake.prompts[0]
    assert "Context:" not in fake.prompts[0]
    assert "Context: manual, secțiunea 1.1" in fake.prompts[1]
    assert len(fake.images[0]) == 1
    assert fake.images[0][0].startswith(b"\xff\xd8")
    assert fake.images[2] is None
    typed_after = core.read_exercise(ADMIN, bank, typed_id)
    assert typed_after["transcription_latex"] == "Transcriere A"
    assert json.loads(typed_after["choices_json"]) == ["a) 1"]
    manual_after = core.read_exercise(ADMIN, bank, manual_id)
    assert manual_after["transcription_latex"] == "Transcriere B"
    assert json.loads(manual_after["choices_json"]) == []
    assert _topics(bank, typed_id) == ["A1.1.a.1"]
    assert _topics(bank, manual_id) == ["A1.1.a.2"]


def test_existing_transcription_is_not_retranscribed_unless_asked(tmp_path):
    bank = tmp_path / "bank"
    with Database(bank) as db:
        source = _source(db, "sha-a")
        exercise_id = _exercise(db, bank, source, position=1, transcription="Text existent")
    fake = FakeClient([{"results": [{"index": 0, "topic_ids": ["A1.1.a.1"]}]}])
    summary = enrichment.enrich_exercises(ADMIN, bank, client=fake)
    assert summary.enriched == 1
    assert fake.calls == 1
    assert fake.images[0] is None
    assert "Text existent" in fake.prompts[0]
    after = core.read_exercise(ADMIN, bank, exercise_id)
    assert after["transcription_latex"] == "Text existent"
    assert _topics(bank, exercise_id) == ["A1.1.a.1"]

    retranscribe_fake = FakeClient(
        [
            {"transcription_latex": "Text nou", "choices": []},
            {"results": [{"index": 0, "topic_ids": ["A1.1.a.2"]}]},
        ]
    )
    again = enrichment.enrich_exercises(ADMIN, bank, client=retranscribe_fake, retranscribe=True)
    assert again.enriched == 1
    assert retranscribe_fake.calls == 2
    assert len(retranscribe_fake.images[0]) == 1
    assert retranscribe_fake.images[1] is None
    after = core.read_exercise(ADMIN, bank, exercise_id)
    assert after["transcription_latex"] == "Text nou"
    assert _topics(bank, exercise_id) == ["A1.1.a.2"]


# --- AC2: classify is text-only and batched ---------------------------------


def test_classify_batches_and_maps_results_by_index(tmp_path):
    bank = tmp_path / "bank"
    with Database(bank) as db:
        source = _source(db, "sha-a")
        first = _exercise(db, bank, source, position=1, transcription="alfa")
        second = _exercise(db, bank, source, position=2, transcription="beta")
        third = _exercise(db, bank, source, position=3, transcription="gamma")
    fake = FakeClient(
        [
            {
                "results": [
                    {"index": 1, "topic_ids": ["A1.1.a.2"]},
                    {"index": 0, "topic_ids": ["A1.1.a.1"]},
                ]
            },
            {"results": [{"index": 0, "topic_ids": ["A1.1.b.1"]}]},
        ]
    )
    summary = enrichment.enrich_exercises(ADMIN, bank, client=fake, batch_size=2)
    assert summary.enriched == 3
    assert summary.failed == 0
    assert fake.calls == 2
    assert all(images is None for images in fake.images)
    catalog = _catalog(bank)
    assert fake.prompts[0].count(catalog) == 1
    assert fake.prompts[1].count(catalog) == 1
    assert "[0]" in fake.prompts[0] and "alfa" in fake.prompts[0]
    assert "[1]" in fake.prompts[0] and "beta" in fake.prompts[0]
    assert "gamma" not in fake.prompts[0]
    assert "gamma" in fake.prompts[1]
    assert _topics(bank, first) == ["A1.1.a.1"]
    assert _topics(bank, second) == ["A1.1.a.2"]
    assert _topics(bank, third) == ["A1.1.b.1"]
    logs = Database(bank).list_ai_calls()
    assert [log["operation"] for log in logs] == ["classify", "classify"]
    assert all(log["exercise_id"] is None for log in logs)
    assert all(log["status"] == "ok" for log in logs)


def test_invalid_result_fails_only_that_exercise(tmp_path):
    bank = tmp_path / "bank"
    with Database(bank) as db:
        source = _source(db, "sha-a")
        first = _exercise(db, bank, source, position=1, transcription="unu")
        second = _exercise(db, bank, source, position=2, transcription="doi")
        third = _exercise(db, bank, source, position=3, transcription="trei")
    fake = FakeClient(
        [
            {
                "results": [
                    {"index": 0, "topic_ids": ["A1.1.a.1"]},
                    {"index": 1, "topic_ids": ["Z99"]},
                    {"index": 2, "topic_ids": ["A1.1.b.1"]},
                ]
            }
        ]
    )
    summary = enrichment.enrich_exercises(ADMIN, bank, client=fake)
    assert summary.enriched == 2
    assert summary.failed == 1
    assert _topics(bank, first) == ["A1.1.a.1"]
    assert _topics(bank, second) == []
    assert _topics(bank, third) == ["A1.1.b.1"]
    logs = Database(bank).list_ai_calls()
    assert [log["status"] for log in logs] == ["ok", "error"]
    assert logs[0]["exercise_id"] is None
    assert logs[0]["prompt_tokens"] == 100
    assert logs[1]["exercise_id"] == second
    assert logs[1]["prompt_tokens"] == 0
    assert logs[1]["completion_tokens"] == 0
    assert logs[1]["cost_usd"] == 0.0
    assert "Z99" in logs[1]["error"]


def test_duplicate_and_missing_index_fail_that_exercise(tmp_path):
    bank = tmp_path / "bank"
    with Database(bank) as db:
        source = _source(db, "sha-a")
        first = _exercise(db, bank, source, position=1, transcription="unu")
        second = _exercise(db, bank, source, position=2, transcription="doi")
    fake = FakeClient(
        [
            {
                "results": [
                    {"index": 0, "topic_ids": ["A1.1.a.1"]},
                    {"index": 0, "topic_ids": ["A1.1.a.2"]},
                ]
            }
        ]
    )
    summary = enrichment.enrich_exercises(ADMIN, bank, client=fake)
    assert summary.enriched == 0
    assert summary.failed == 2
    assert _topics(bank, first) == []
    assert _topics(bank, second) == []

    missing_fake = FakeClient([{"results": [{"index": 0, "topic_ids": ["A1.1.a.1"]}]}])
    again = enrichment.enrich_exercises(ADMIN, bank, client=missing_fake)
    assert again.enriched == 1
    assert again.failed == 1
    assert _topics(bank, first) == ["A1.1.a.1"]
    assert _topics(bank, second) == []


def test_malformed_batch_fails_every_exercise(tmp_path):
    bank = tmp_path / "bank"
    with Database(bank) as db:
        source = _source(db, "sha-a")
        first = _exercise(db, bank, source, position=1, transcription="unu")
        second = _exercise(db, bank, source, position=2, transcription="doi")
    for response in ("not json", {"results": "nope"}):
        fake = FakeClient([response])
        summary = enrichment.enrich_exercises(ADMIN, bank, client=fake)
        assert summary.enriched == 0
        assert summary.failed == 2
        logs = Database(bank).list_ai_calls()
        assert logs[-1]["operation"] == "classify"
        assert logs[-1]["status"] == "error"
        assert logs[-1]["exercise_id"] is None
        assert logs[-1]["prompt_tokens"] == 100
        assert logs[-1]["cost_usd"] == pytest.approx(0.001)
    assert _topics(bank, first) == []
    assert _topics(bank, second) == []


# --- AC3: force / retranscribe / skip semantics and budget ------------------


def test_skip_force_retranscribe_and_budget(tmp_path):
    bank = tmp_path / "bank"
    with Database(bank) as db:
        source = _source(db, "sha-a")
        completed = _exercise(
            db, bank, source, position=1, transcription="complet", topics=["A1.1.a.1"]
        )
        _exercise(db, bank, source, position=2, transcription="editat", edited=True)
        _exercise(db, bank, source, position=3, transcription="ascuns", hidden=True)
        _exercise(db, bank, source, position=4, images=False)
        pending = _exercise(db, bank, source, position=5, transcription="nou")
    fake = FakeClient([{"results": [{"index": 0, "topic_ids": ["A1.1.a.2"]}]}])
    summary = enrichment.enrich_exercises(ADMIN, bank, client=fake)
    assert summary.examined == 4
    assert summary.enriched == 1
    assert summary.skipped_completed == 1
    assert summary.skipped_edited == 1
    assert summary.skipped_empty == 1
    assert fake.calls == 1
    assert _topics(bank, pending) == ["A1.1.a.2"]
    assert _topics(bank, completed) == ["A1.1.a.1"]

    force_fake = FakeClient(
        [
            {
                "results": [
                    {"index": 0, "topic_ids": ["A1.2.b.1.2"]},
                    {"index": 1, "topic_ids": ["A1.2.b.1.3"]},
                ]
            }
        ]
    )
    forced = enrichment.enrich_exercises(ADMIN, bank, client=force_fake, force=True)
    assert forced.enriched == 2
    assert force_fake.calls == 1
    assert all(images is None for images in force_fake.images)
    assert _topics(bank, completed) == ["A1.2.b.1.2"]
    assert core.read_exercise(ADMIN, bank, completed)["transcription_latex"] == "complet"

    retranscribe_fake = FakeClient(
        [
            {"transcription_latex": "complet nou", "choices": []},
            {"transcription_latex": "nou nou", "choices": []},
            {
                "results": [
                    {"index": 0, "topic_ids": ["A1.3.a.1.1"]},
                    {"index": 1, "topic_ids": ["A1.3.a.1.2"]},
                ]
            },
        ]
    )
    retranscribed = enrichment.enrich_exercises(
        ADMIN, bank, client=retranscribe_fake, retranscribe=True
    )
    assert retranscribed.enriched == 2
    assert retranscribe_fake.calls == 3
    assert len(retranscribe_fake.images[0]) == 1
    assert len(retranscribe_fake.images[1]) == 1
    assert retranscribe_fake.images[2] is None
    after = core.read_exercise(ADMIN, bank, completed)
    assert after["transcription_latex"] == "complet nou"
    assert _topics(bank, completed) == ["A1.3.a.1.1"]


def test_budget_stops_before_the_next_call(tmp_path):
    bank = tmp_path / "bank"
    with Database(bank) as db:
        source = _source(db, "sha-a")
        first = _exercise(db, bank, source, position=1)
        second = _exercise(db, bank, source, position=2)
    fake = FakeClient(
        [
            {"transcription_latex": "unu", "choices": []},
            {"transcription_latex": "doi", "choices": []},
            {"results": [{"index": 0, "topic_ids": ["A1.1.a.1"]}]},
        ]
    )
    summary = enrichment.enrich_exercises(ADMIN, bank, client=fake, max_cost=0.001)
    assert summary.stopped_at_cost_limit
    assert fake.calls == 1
    assert summary.cost_usd == pytest.approx(0.001)
    assert core.read_exercise(ADMIN, bank, first)["transcription_latex"] == "unu"
    assert core.read_exercise(ADMIN, bank, second)["transcription_latex"] is None
    assert _topics(bank, first) == []


# --- AC4: manual union rule preserved ---------------------------------------


def test_manual_union_keeps_transcription_and_choices(tmp_path):
    bank = tmp_path / "bank"
    with Database(bank) as db:
        source = _source(db, "sha-manual", format="manual", filename="manual.pdf")
        first = _exercise(
            db,
            bank,
            source,
            position=1,
            section_label="1.1 Probleme propuse",
            transcription="Text manual",
            choices=["a) 1", "b) 2"],
            topics=["A3.1.a.1"],
        )
        second = _exercise(
            db,
            bank,
            source,
            position=2,
            section_label="1.1 Probleme propuse",
            transcription="Alt text",
            topics=["A3.1.a.1"],
        )
    fake = FakeClient(
        [
            {
                "results": [
                    {"index": 0, "topic_ids": ["A3.1.a.1", "A1.2.b.1.2"]},
                    {"index": 1, "topic_ids": ["A1.2.b.1.2"]},
                ]
            }
        ]
    )
    summary = enrichment.enrich_exercises(ADMIN, bank, client=fake, force=True)
    assert summary.enriched == 2
    assert fake.calls == 1
    assert fake.images[0] is None
    after_first = core.read_exercise(ADMIN, bank, first)
    assert sorted(_topics(bank, first)) == ["A1.2.b.1.2", "A3.1.a.1"]
    assert after_first["transcription_latex"] == "Text manual"
    assert json.loads(after_first["choices_json"]) == ["a) 1", "b) 2"]
    after_second = core.read_exercise(ADMIN, bank, second)
    assert sorted(_topics(bank, second)) == ["A1.2.b.1.2", "A3.1.a.1"]
    assert after_second["transcription_latex"] == "Alt text"
    assert after_second["choices_json"] is None


# --- AC5: ai_calls recording and migration ----------------------------------


def test_fresh_bank_is_v7_and_accepts_new_operations(tmp_path):
    bank = tmp_path / "bank"
    with Database(bank) as db:
        assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 7
        for operation in ("transcribe", "classify", "enrich_exercise", "classify_typed"):
            db.insert_ai_call(
                at=NOW,
                operation=operation,
                model="model",
                source_id=None,
                exercise_id=None,
                page=None,
                prompt_tokens=0,
                completion_tokens=0,
                cost_usd=0.0,
                status="ok",
                error=None,
            )
        with pytest.raises(sqlite3.IntegrityError):
            db.insert_ai_call(
                at=NOW,
                operation="bogus",
                model="model",
                source_id=None,
                exercise_id=None,
                page=None,
                prompt_tokens=0,
                completion_tokens=0,
                cost_usd=0.0,
                status="ok",
                error=None,
            )
        assert len(db.list_ai_calls()) == 4


def _downgrade_ai_calls(db, version):
    db.conn.execute("DROP TABLE ai_calls")
    db.conn.executescript(OLD_AI_CALLS)
    db.conn.execute(
        """
        INSERT INTO ai_calls (
            at, operation, model, source_id, exercise_id, prompt_tokens,
            completion_tokens, cost_usd, status
        ) VALUES (?, 'enrich_exercise', 'model', NULL, NULL, 10, 5, 0.001, 'ok')
        """,
        (NOW,),
    )
    db.conn.execute(f"PRAGMA user_version = {version}")


def test_v5_bank_migrates_to_v7_preserving_ai_calls(tmp_path):
    bank = tmp_path / "bank"
    with Database(bank) as db:
        db.create_user("admin", "hash", "admin", NOW)
        _downgrade_ai_calls(db, 5)
    with Database(bank) as db:
        assert db.conn.execute("PRAGMA user_version").fetchone()[0] == 7
        calls = db.list_ai_calls()
        assert len(calls) == 1
        assert calls[0]["operation"] == "enrich_exercise"
        assert calls[0]["prompt_tokens"] == 10
        assert db.get_user("admin")["password_hash"] == "hash"
        db.insert_ai_call(
            at=NOW,
            operation="classify",
            model="model",
            source_id=None,
            exercise_id=None,
            page=None,
            prompt_tokens=1,
            completion_tokens=1,
            cost_usd=0.0,
            status="ok",
            error=None,
        )
        assert len(db.list_ai_calls()) == 2
        assert db.conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_v4_bank_migrates_to_v7(tmp_path):
    bank = tmp_path / "bank"
    with Database(bank) as db:
        db.conn.execute("DROP TABLE users")
        _downgrade_ai_calls(db, 4)
    with Database(bank) as db:
        assert db.conn.execute("PRAGMA user_version").fetchone()[0] == 7
        assert db.get_user("nobody") is None
        assert len(db.list_ai_calls()) == 1


def test_v3_bank_migrates_to_v7(tmp_path):
    bank = tmp_path / "bank"
    bank.mkdir()
    connection = sqlite3.connect(bank / "culegere.sqlite3")
    connection.executescript(V3_SCHEMA)
    connection.execute(
        """
        INSERT INTO sources (id, filename, sha256, page_count, format, original_path, imported_at)
        VALUES (1, 'manual.pdf', 'sha', 1, 'manual', 'originals/sha.pdf', ?)
        """,
        (NOW,),
    )
    connection.execute(
        """
        INSERT INTO exercises (
            id, source_id, position, section_label, number_label, created_at, updated_at
        ) VALUES (1, 1, 1, '1.1 Probleme propuse', '1', ?, ?)
        """,
        (NOW, NOW),
    )
    connection.execute(
        """
        INSERT INTO ai_calls (
            at, operation, model, source_id, exercise_id, prompt_tokens,
            completion_tokens, cost_usd, status
        ) VALUES (?, 'classify_typed', 'model', 1, 1, 10, 5, 0.001, 'ok')
        """,
        (NOW,),
    )
    connection.execute("PRAGMA user_version = 3")
    connection.commit()
    connection.close()
    with Database(bank) as db:
        assert db.conn.execute("PRAGMA user_version").fetchone()[0] == 7
        calls = db.list_ai_calls()
        assert [call["operation"] for call in calls] == ["classify_typed"]
        exercise = db.get_exercise(1)
        assert exercise["number_label"] == "1"
        assert exercise["item_type"] is None
        assert db.conn.execute("PRAGMA foreign_key_check").fetchall() == []


# --- AC6: CLI surface -------------------------------------------------------


def test_enrich_help_and_invalid_batch_size(capsys):
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["enrich", "--help"])
    assert excinfo.value.code == 0
    out = capsys.readouterr().out
    assert "--batch-size" in out
    assert "--retranscribe" in out
    assert "exercițiile" in out
    assert "retranscrie" in out

    with pytest.raises(SystemExit) as bad:
        cli.main(["enrich", "--bank", "unused", "--batch-size", "0"])
    assert bad.value.code == 2
    assert "cel puțin 1" in capsys.readouterr().err


def _fake_cli_client(monkeypatch, responses):
    fake = FakeClient(responses)

    class _CliClient:
        def __init__(self, *args, **kwargs):
            pass

        def verify(self):
            return None

        def complete(self, prompt, images=None):
            return fake.complete(prompt, images=images)

    monkeypatch.setattr(ai, "OpenRouterClient", _CliClient)
    return fake


def test_enrich_cli_passes_batch_size_and_retranscribe(tmp_path, monkeypatch, capsys):
    bank = tmp_path / "bank"
    with Database(bank) as db:
        source = _source(db, "sha-a")
        for position in (1, 2, 3):
            _exercise(db, bank, source, position=position, transcription=f"text {position}")
    fake = _fake_cli_client(
        monkeypatch,
        [
            {
                "results": [
                    {"index": 0, "topic_ids": ["A1.1.a.1"]},
                    {"index": 1, "topic_ids": ["A1.1.a.2"]},
                ]
            },
            {"results": [{"index": 0, "topic_ids": ["A1.1.b.1"]}]},
        ],
    )
    code = cli.main(["enrich", "--bank", str(bank), "--batch-size", "2"])
    assert code == 0
    assert fake.calls == 2
    assert "Îmbogățire: 3/3 exerciții" in capsys.readouterr().out

    retranscribe_fake = _fake_cli_client(
        monkeypatch,
        [{"transcription_latex": f"nou {position}", "choices": []} for position in (1, 2, 3)]
        + [{"results": [{"index": 0, "topic_ids": ["A1.1.a.1"]}]} for _ in range(3)],
    )
    code = cli.main(
        ["enrich", "--bank", str(bank), "--retranscribe", "--batch-size", "1", "--force"]
    )
    assert code == 0
    assert retranscribe_fake.calls == 6
    assert all(len(images) == 1 for images in retranscribe_fake.images[:3])


def test_import_typed_and_manual_enrich_use_default_batch(tmp_path, monkeypatch, capsys):
    bank = tmp_path / "bank"
    path = tmp_path / "ex.json"
    path.write_text(json.dumps([{"text_latex": "1+1"}, {"text_latex": "2+2"}]), encoding="utf-8")
    fake = _fake_cli_client(
        monkeypatch,
        [
            {
                "results": [
                    {"index": 0, "topic_ids": ["A1.1.a.1"]},
                    {"index": 1, "topic_ids": ["A1.1.a.2"]},
                ]
            }
        ],
    )
    code = cli.main(["import-typed", str(path), "--bank", str(bank), "--enrich"])
    assert code == 0
    assert fake.calls == 1
    assert "Îmbogățire: 2/2 exerciții" in capsys.readouterr().out

    calls = []

    def fake_enrich(actor, bank_dir, **kwargs):
        calls.append(kwargs)
        return enrichment.EnrichmentSummary()

    monkeypatch.setattr(enrichment, "enrich_exercises", fake_enrich)
    monkeypatch.setattr(
        core,
        "import_manual",
        lambda *args, **kwargs: ImportSummary(
            source_id=1,
            filename="manual.pdf",
            sha256="sha",
            already_imported=False,
            exercise_count=1,
            letter_answers=0,
            image_answers=0,
            no_answer=1,
        ),
    )
    monkeypatch.setattr(
        cli,
        "_require_key_for_enrichment",
        lambda: True,
    )
    code = cli.main(
        [
            "import-manual",
            str(tmp_path / "manual.pdf"),
            "--section",
            "1.1",
            "--bank",
            str(tmp_path / "other-bank"),
            "--enrich",
        ]
    )
    assert code == 0
    assert calls and "batch_size" not in calls[-1]
    assert "retranscribe" not in calls[-1]
