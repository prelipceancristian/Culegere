import pytest
from fastapi.testclient import TestClient

from culegere import core
from culegere.db import Database
from culegere.webapp import create_app

NOW = "2026-12-24T00:00:00+00:00"


@pytest.fixture
def bank(tmp_path):
    bank_dir = tmp_path / "bank"
    images = bank_dir / "images" / "1"
    images.mkdir(parents=True)
    (images / "s1-ex-01.png").write_bytes(b"image one")
    (images / "s1-ex-02-part1.png").write_bytes(b"image two")
    (images / "s3-ex-01-answer.png").write_bytes(b"answer image")
    with Database(bank_dir) as db:
        source_id = db.create_source(
            filename="examen.pdf",
            sha256="abc",
            page_count=2,
            format="current",
            original_path="originals/abc.pdf",
            imported_at=NOW,
        )
        first_id = db.insert_exercise(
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
            first_id,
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
        second_id = db.insert_exercise(
            source_id=source_id,
            subject=3,
            exercise_number=1,
            answer_kind="image",
            answer_letter=None,
            answer_image_file="images/1/s3-ex-01-answer.png",
            created_at=NOW,
            updated_at=NOW,
        )
        db.replace_exercise_images(
            second_id,
            [
                {
                    "part": 1,
                    "filename": "images/1/s1-ex-02-part1.png",
                    "page": 2,
                    "bbox_x": 0,
                    "bbox_y": 0,
                    "bbox_width": 10,
                    "bbox_height": 10,
                }
            ],
        )
    core.create_admin("admin", "password", bank_dir)
    return bank_dir


def test_sources_lists_sources(bank, login):
    client = TestClient(create_app(bank))
    login(client)
    response = client.get("/sources")
    assert response.status_code == 200
    assert "examen.pdf" in response.text
    assert "2 exerciții" in response.text


def test_empty_bank_renders_message(tmp_path, login):
    bank_dir = tmp_path / "bank"
    core.create_admin("admin", "password", bank_dir)
    client = TestClient(create_app(bank_dir))
    login(client)
    response = client.get("/sources")
    assert response.status_code == 200
    assert "Nicio sursă importată." in response.text


def test_index_is_chat_home(bank, login):
    client = TestClient(create_app(bank))
    login(client)
    response = client.get("/")
    assert response.status_code == 200
    assert "Asistent Culegere" in response.text
    assert 'action="/chat"' in response.text


def test_source_page_groups_by_subject(bank, login):
    client = TestClient(create_app(bank))
    login(client)
    response = client.get("/sources/1")
    assert response.status_code == 200
    assert "Subiectul I" in response.text
    assert "Subiectul III" in response.text
    assert "litera a" in response.text
    assert "s3-ex-01-answer.png" in response.text


def test_exercise_page_shows_image_and_answer(bank, login):
    client = TestClient(create_app(bank))
    login(client)
    response = client.get("/sources/1/exercises/1")
    assert response.status_code == 200
    assert "Subiectul I, exercițiul 1" in response.text
    assert "/images/1/s1-ex-01.png" in response.text
    assert "Litera a" in response.text


def test_missing_source_and_exercise_return_404(bank, login):
    client = TestClient(create_app(bank))
    login(client)
    assert client.get("/sources/999").status_code == 404
    assert client.get("/sources/1/exercises/999").status_code == 404
    # Exercise belongs to source 1, not 999.
    assert client.get("/sources/999/exercises/1").status_code == 404


@pytest.fixture
def sheet_bank(tmp_path):
    bank_dir = tmp_path / "bank"
    images = bank_dir / "images"
    (images / "1").mkdir(parents=True)
    (images / "2").mkdir(parents=True)
    (images / "1" / "s1-ex-01.png").write_bytes(b"first")
    (images / "2" / "s1-ex-01.png").write_bytes(b"second")
    (images / "2" / "s3-ex-01.png").write_bytes(b"hidden")
    with Database(bank_dir) as db:
        source_ids = []
        for source_id, filename in enumerate(["prima.pdf", "a_doua.pdf"], start=1):
            source_ids.append(
                db.create_source(
                    filename=filename,
                    sha256=f"sha-{source_id}",
                    page_count=2,
                    format="current",
                    original_path=f"originals/sha-{source_id}.pdf",
                    imported_at=NOW,
                )
            )

        def add(source_id, subject, number, filename, hidden=0):
            exercise_id = db.insert_exercise(
                source_id=source_id,
                subject=subject,
                exercise_number=number,
                answer_kind=None,
                answer_letter=None,
                answer_image_file=None,
                created_at=NOW,
                updated_at=NOW,
            )
            db.replace_exercise_images(
                exercise_id,
                [
                    {
                        "part": 1,
                        "filename": filename,
                        "page": 1,
                        "bbox_x": 0,
                        "bbox_y": 0,
                        "bbox_width": 10,
                        "bbox_height": 10,
                    }
                ],
            )
            if hidden:
                db.update_exercise_fields(exercise_id, {"hidden": 1})

        add(source_ids[0], 1, 1, "images/1/s1-ex-01.png")
        add(source_ids[0], 1, 2, "images/1/s1-ex-01.png")
        add(source_ids[1], 1, 1, "images/2/s1-ex-01.png")
        add(source_ids[1], 3, 1, "images/2/s3-ex-01.png", hidden=1)
    core.create_admin("admin", "password", bank_dir)
    return bank_dir


def test_en_sheet_form_renders(sheet_bank, login):
    client = TestClient(create_app(sheet_bank))
    login(client)
    response = client.get("/sheets/en")
    assert response.status_code == 200
    assert "Evaluare Națională" in response.text
    assert "Fișă EN" not in response.text
    assert "Subiectul I" in response.text
    assert "Creează fișa" in response.text


def test_en_sheet_collects_across_sources_in_order(sheet_bank, login):
    client = TestClient(create_app(sheet_bank))
    login(client)
    response = client.get("/sheets/en", params={"subject": 1, "number": 1})
    assert response.status_code == 200
    text = response.text
    assert "Evaluare Națională — Subiectul I, exercițiul 1" in text
    assert "/images/1/s1-ex-01.png" in text
    assert "/images/2/s1-ex-01.png" in text
    assert text.index("prima.pdf") < text.index("a_doua.pdf")
    assert "Răspuns" not in text
    # Number 2 from source 1 must not leak into the number 1 sheet.
    assert text.count('class="sheet-exercise"') == 2


def test_en_sheet_skips_hidden_and_handles_no_match(sheet_bank, login):
    client = TestClient(create_app(sheet_bank))
    login(client)
    response = client.get("/sheets/en", params={"subject": 3, "number": 1})
    assert response.status_code == 200
    assert "Niciun exercițiu găsit" in response.text
    assert "/images/2/s3-ex-01.png" not in response.text


def test_en_sheet_rejects_invalid_choice(sheet_bank, login):
    client = TestClient(create_app(sheet_bank))
    login(client)
    assert client.get("/sheets/en", params={"subject": 4, "number": 1}).status_code == 400
    assert client.get("/sheets/en", params={"subject": 1, "number": 9}).status_code == 400
    assert client.get("/sheets/en", params={"subject": "abc", "number": 1}).status_code == 400


def test_images_served_and_traversal_blocked(bank, login):
    client = TestClient(create_app(bank))
    login(client)
    response = client.get("/images/1/s1-ex-01.png")
    assert response.status_code == 200
    assert response.content == b"image one"
    assert client.get("/images/1/missing.png").status_code == 404
    assert client.get("/images/../culegere.sqlite3").status_code == 404
    assert client.get("/images/%2e%2e/culegere.sqlite3").status_code == 404
