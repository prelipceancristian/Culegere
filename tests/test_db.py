import sqlite3

import pytest

from culegere.db import SCHEMA_VERSION, Database

NOW = "2026-12-24T00:00:00+00:00"


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "bank")
    yield database
    database.close()


def make_source(db, sha="abc"):
    return db.create_source(
        filename="examen.pdf",
        sha256=sha,
        page_count=3,
        format="current",
        original_path=f"originals/{sha}.pdf",
        imported_at=NOW,
    )


def make_exercise(db, source_id, subject=1, number=1, **overrides):
    fields = {
        "answer_kind": "letter",
        "answer_letter": "a",
        "answer_image_file": None,
    }
    fields.update(overrides)
    return db.insert_exercise(
        source_id=source_id,
        subject=subject,
        exercise_number=number,
        created_at=NOW,
        updated_at=NOW,
        **fields,
    )


def test_schema_created_and_migrated(tmp_path):
    bank_dir = tmp_path / "bank"
    with Database(bank_dir) as db:
        tables = {
            row[0] for row in db.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        assert {"sources", "exercises", "exercise_images"} <= tables
        assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert db.conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    # Reopening an existing bank is safe and keeps data.
    with Database(bank_dir) as db:
        assert db.list_sources() == []


def test_source_roundtrip_and_unique_sha(db):
    source_id = make_source(db)
    source = db.get_source(source_id)
    assert source["filename"] == "examen.pdf"
    assert source["format"] == "current"
    assert db.find_source_by_sha256("abc")["id"] == source_id
    assert db.find_source_by_sha256("other") is None
    with pytest.raises(sqlite3.IntegrityError):
        make_source(db, sha="abc")
    assert len(db.list_sources()) == 1


def test_exercise_roundtrip_and_unique_key(db):
    source_id = make_source(db)
    exercise_id = make_exercise(db, source_id)
    exercise = db.get_exercise(exercise_id)
    assert exercise["subject"] == 1
    assert exercise["exercise_number"] == 1
    assert exercise["answer_kind"] == "letter"
    assert exercise["answer_letter"] == "a"
    assert exercise["edited_by_user"] == 0
    assert exercise["hidden"] == 0
    assert exercise["images"] == []
    with pytest.raises(sqlite3.IntegrityError):
        make_exercise(db, source_id)


def test_update_exercise_split_respects_edited_flag(db):
    source_id = make_source(db)
    exercise_id = make_exercise(db, source_id)
    assert db.update_exercise_split(exercise_id, "letter", "b", None, NOW)
    assert db.get_exercise(exercise_id)["answer_letter"] == "b"

    db.update_exercise_fields(exercise_id, {"edited_by_user": 1, "answer_letter": "d"})
    assert not db.update_exercise_split(exercise_id, "letter", "c", None, NOW)
    assert db.get_exercise(exercise_id)["answer_letter"] == "d"


def test_update_exercise_fields_rejects_unknown_names(db):
    source_id = make_source(db)
    exercise_id = make_exercise(db, source_id)
    with pytest.raises(ValueError):
        db.update_exercise_fields(exercise_id, {"source_id": 99})
    with pytest.raises(ValueError):
        db.update_exercise_fields(exercise_id, {"nope": 1})


def test_replace_images_and_cascade_delete(db):
    source_id = make_source(db)
    exercise_id = make_exercise(db, source_id)
    rows = [
        {
            "part": part,
            "filename": f"images/{source_id}/s1-ex-01-part{part}.png",
            "page": part,
            "bbox_x": 1,
            "bbox_y": 2,
            "bbox_width": 3,
            "bbox_height": 4,
        }
        for part in (2, 1)
    ]
    assert db.replace_exercise_images(exercise_id, rows) == []
    images = db.list_exercise_images(exercise_id)
    assert [image["part"] for image in images] == [1, 2]
    assert [image["filename"] for image in images] == [rows[1]["filename"], rows[0]["filename"]]

    old = db.replace_exercise_images(exercise_id, [])
    assert len(old) == 2
    assert db.list_exercise_images(exercise_id) == []

    db.replace_exercise_images(exercise_id, rows[:1])
    db.delete_exercise(exercise_id)
    assert db.get_exercise(exercise_id) is None
    assert db.list_exercise_images(exercise_id) == []


def test_list_exercises_filters_and_orders(db):
    source_id = make_source(db)
    make_exercise(db, source_id, subject=2, number=1)
    make_exercise(db, source_id, subject=1, number=2)
    hidden_id = make_exercise(db, source_id, subject=1, number=1)
    db.update_exercise_fields(hidden_id, {"hidden": 1})
    keys = [(e["subject"], e["exercise_number"]) for e in db.list_exercises(source_id)]
    assert keys == [(1, 1), (1, 2), (2, 1)]
    visible = [
        (e["subject"], e["exercise_number"])
        for e in db.list_exercises(source_id, include_hidden=False)
    ]
    assert visible == [(1, 2), (2, 1)]
    assert db.count_exercises(source_id) == 3
    assert db.count_exercises() == 3


def test_transaction_rolls_back(db):
    with pytest.raises(RuntimeError):
        with db.transaction():
            make_source(db)
            raise RuntimeError("boom")
    assert db.list_sources() == []
