import pytest

from culegere.core import (
    ADMIN,
    Actor,
    InvalidPDF,
    NotFound,
    PermissionDenied,
    delete_exercise,
    edit_exercise,
    hide_exercise,
    import_pdf,
    list_exercises,
    list_sources,
    read_exercise,
)
from culegere.db import Database

TEACHER = Actor("teacher")
NOW = "2026-12-24T00:00:00+00:00"


@pytest.fixture
def seeded_bank(tmp_path):
    bank_dir = tmp_path / "bank"
    images = bank_dir / "images" / "1"
    images.mkdir(parents=True)
    image_file = images / "s1-ex-01.png"
    image_file.write_bytes(b"fake image")
    with Database(bank_dir) as db:
        source_id = db.create_source(
            filename="examen.pdf",
            sha256="abc",
            page_count=2,
            format="current",
            original_path="originals/abc.pdf",
            imported_at=NOW,
        )
        exercise_id = db.insert_exercise(
            source_id=source_id,
            subject=1,
            exercise_number=1,
            answer_kind="letter",
            answer_letter="a",
            answer_image_file=None,
            created_at=NOW,
            updated_at=NOW,
        )
        db.replace_exercise_images(
            exercise_id,
            [
                {
                    "part": 1,
                    "filename": "images/1/s1-ex-01.png",
                    "page": 1,
                    "bbox_x": 0,
                    "bbox_y": 0,
                    "bbox_width": 10,
                    "bbox_height": 10,
                }
            ],
        )
    return bank_dir, exercise_id, image_file


def test_actor_rejects_unknown_role():
    with pytest.raises(ValueError):
        Actor("student")
    assert Actor("admin").role == "admin"


def test_non_admin_cannot_import(tmp_path):
    with pytest.raises(PermissionDenied):
        import_pdf(TEACHER, tmp_path / "bank", tmp_path / "missing.pdf")
    assert not (tmp_path / "bank").exists()


def test_non_admin_cannot_edit_hide_or_delete(seeded_bank):
    bank_dir, exercise_id, _ = seeded_bank
    with pytest.raises(PermissionDenied):
        edit_exercise(TEACHER, bank_dir, exercise_id, {"transcription_latex": "x"})
    with pytest.raises(PermissionDenied):
        hide_exercise(TEACHER, bank_dir, exercise_id)
    with pytest.raises(PermissionDenied):
        delete_exercise(TEACHER, bank_dir, exercise_id)
    # Nothing changed.
    exercise = read_exercise(TEACHER, bank_dir, exercise_id)
    assert exercise["transcription_latex"] is None
    assert exercise["hidden"] == 0


def test_non_admin_can_read_and_list(seeded_bank):
    bank_dir, exercise_id, _ = seeded_bank
    sources = list_sources(TEACHER, bank_dir)
    assert len(sources) == 1
    assert sources[0]["exercise_count"] == 1
    exercises = list_exercises(TEACHER, bank_dir)
    assert [e["id"] for e in exercises] == [exercise_id]
    assert exercises[0]["images"][0]["part"] == 1
    exercise = read_exercise(TEACHER, bank_dir, exercise_id)
    assert exercise["answer_letter"] == "a"
    assert exercise["images"][0]["filename"] == "images/1/s1-ex-01.png"


def test_edit_marks_edited_and_rejects_unknown_fields(seeded_bank):
    bank_dir, exercise_id, _ = seeded_bank
    updated = edit_exercise(ADMIN, bank_dir, exercise_id, {"transcription_latex": r"x^2"})
    assert updated["transcription_latex"] == r"x^2"
    assert updated["edited_by_user"] == 1
    with pytest.raises(ValueError):
        edit_exercise(ADMIN, bank_dir, exercise_id, {"source_id": 5})
    with pytest.raises(NotFound):
        edit_exercise(ADMIN, bank_dir, exercise_id + 100, {"transcription_latex": "x"})


def test_hide_and_unhide(seeded_bank):
    bank_dir, exercise_id, _ = seeded_bank
    assert hide_exercise(ADMIN, bank_dir, exercise_id)["hidden"] == 1
    assert list_exercises(ADMIN, bank_dir, include_hidden=False) == []
    assert hide_exercise(ADMIN, bank_dir, exercise_id, hidden=False)["hidden"] == 0
    assert len(list_exercises(ADMIN, bank_dir, include_hidden=False)) == 1
    with pytest.raises(NotFound):
        hide_exercise(ADMIN, bank_dir, exercise_id + 100)


def test_delete_removes_exercise_and_image_file(seeded_bank):
    bank_dir, exercise_id, image_file = seeded_bank
    delete_exercise(ADMIN, bank_dir, exercise_id)
    assert image_file.exists() is False
    with pytest.raises(NotFound):
        read_exercise(ADMIN, bank_dir, exercise_id)
    assert list_exercises(ADMIN, bank_dir) == []
    with pytest.raises(NotFound):
        delete_exercise(ADMIN, bank_dir, exercise_id)


def test_import_rejects_missing_and_corrupt_pdf(tmp_path):
    bank_dir = tmp_path / "bank"
    with pytest.raises(InvalidPDF):
        import_pdf(ADMIN, bank_dir, tmp_path / "missing.pdf")
    corrupt = tmp_path / "corrupt.pdf"
    corrupt.write_text("not a pdf", encoding="utf-8")
    with pytest.raises(InvalidPDF):
        import_pdf(ADMIN, bank_dir, corrupt)
    assert not bank_dir.exists()
