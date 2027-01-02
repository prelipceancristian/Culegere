import asyncio
import copy
import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from culegere import ai, chat, core, db, generation
from culegere.core import ADMIN
from culegere.db import SCHEMA_VERSION, Database
from culegere.mcp import build_server
from culegere.webapp import create_app

NOW = "2026-12-26T00:00:00+00:00"
BASE_URL = "http://127.0.0.1:8000"


def _make_bank(tmp_path: Path) -> Path:
    bank = tmp_path / "bank"
    with Database(bank) as database:
        source_id = database.create_source(
            filename="a.pdf",
            sha256="sha-a",
            page_count=1,
            format="typed",
            original_path="originals/sha-a.pdf",
            imported_at=NOW,
        )

        def add(
            position: int,
            transcription: str | None,
            choices: str | None = None,
            answer_kind: str | None = None,
            answer_letter: str | None = None,
        ) -> int:
            exercise_id = database.insert_exercise(
                source_id=source_id,
                position=position,
                transcription_latex=transcription,
                choices_json=choices,
                answer_kind=answer_kind,
                answer_letter=answer_letter,
                created_at=NOW,
                updated_at=NOW,
            )
            database.replace_exercise_images(
                exercise_id,
                [
                    {
                        "part": 1,
                        "filename": f"images/{source_id}/ex-{exercise_id}.png",
                        "page": 1,
                        "bbox_x": 0,
                        "bbox_y": 0,
                        "bbox_width": 10,
                        "bbox_height": 10,
                    }
                ],
            )
            database.replace_exercise_topics(exercise_id, ["A1.1.b.1"])
            return exercise_id

        add(1, "Alege răspunsul corect: $1+1$.", '["a) 1", "b) 2", "c) 3"]')
        add(2, "Rezolvă $x+2=5$.")
    image_dir = bank / "images" / str(source_id)
    image_dir.mkdir(parents=True, exist_ok=True)
    for exercise_id in (1, 2):
        (image_dir / f"ex-{exercise_id}.png").write_bytes(b"image")
    return bank


def _bank_snapshot(bank: Path) -> list[tuple]:
    return [
        (
            exercise["id"],
            exercise["source_id"],
            exercise["position"],
            exercise["transcription_latex"],
            exercise["choices_json"],
            exercise["item_type"],
            exercise["answer_json"],
        )
        for exercise in core.list_exercises(ADMIN, bank, include_hidden=True)
    ]


def _image_files(bank: Path) -> list[str]:
    return sorted(
        path.relative_to(bank).as_posix() for path in (bank / "images").rglob("*") if path.is_file()
    )


def _text_response(text: str) -> ai.AIResult:
    return ai.AIResult(content=text, prompt_tokens=0, completion_tokens=0, cost_usd=0.0)


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls: list[dict] = []

    def chat(self, messages, tools=None, model=None):
        self.calls.append(
            {
                "messages": copy.deepcopy(messages),
                "tools": copy.deepcopy(tools),
                "model": model,
            }
        )
        response = self.responses.pop(0)
        if isinstance(response, str):
            return _text_response(response)
        return response(messages, tools, model) if callable(response) else response


def _result_json(result) -> dict:
    return json.loads(result.content[0].text)


# --- schema v4 --------------------------------------------------------------


def test_fresh_bank_opens_at_schema_v4_with_new_nullable_columns(tmp_path):
    assert core.EXERCISE_TYPES == {
        "single_choice",
        "multiple_choice",
        "true_false",
        "written",
    }
    with Database(tmp_path / "bank") as database:
        assert database.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        columns = {
            row["name"]: row for row in database.conn.execute("PRAGMA table_info(exercises)")
        }
        assert "item_type" in columns
        assert "answer_json" in columns
        assert columns["item_type"]["notnull"] == 0
        assert columns["answer_json"]["notnull"] == 0
        assert columns["item_type"]["dflt_value"] is None
        assert columns["answer_json"]["dflt_value"] is None


def test_v3_bank_migrates_to_v4_preserving_rows_and_flags(tmp_path):
    bank = tmp_path / "bank"
    bank.mkdir()
    v3_schema = (
        db.SCHEMA.replace("    item_type TEXT,\n", "")
        .replace("    answer_json TEXT,\n", "")
        .replace(
            "\nCREATE TABLE users (\n"
            "    id INTEGER PRIMARY KEY AUTOINCREMENT,\n"
            "    username TEXT NOT NULL UNIQUE,\n"
            "    password_hash TEXT NOT NULL,\n"
            "    role TEXT NOT NULL DEFAULT 'admin' CHECK (role IN ('admin', 'teacher')),\n"
            "    created_at TEXT NOT NULL\n"
            ");\n",
            "",
        )
    )
    connection = sqlite3.connect(bank / "culegere.sqlite3")
    connection.executescript(v3_schema)
    connection.execute(
        """
        INSERT INTO sources (id, filename, sha256, page_count, format, original_path, imported_at)
        VALUES (1, 'examen.pdf', 'sha1', 2, 'current', 'originals/sha1.pdf', ?)
        """,
        (NOW,),
    )
    connection.execute(
        """
        INSERT INTO exercises (
            id, source_id, subject, exercise_number, position,
            answer_kind, answer_letter, edited_by_user, created_at, updated_at
        ) VALUES (1, 1, 1, 1, 1, 'letter', 'b', 1, ?, ?)
        """,
        (NOW, NOW),
    )
    connection.execute("PRAGMA user_version = 3")
    connection.commit()
    connection.close()

    with Database(bank) as database:
        assert database.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        exercise = database.get_exercise(1)
        assert exercise is not None
        assert exercise["answer_kind"] == "letter"
        assert exercise["answer_letter"] == "b"
        assert exercise["edited_by_user"] == 1
        assert exercise["item_type"] is None
        assert exercise["answer_json"] is None


# --- validation helpers -----------------------------------------------------


def test_validate_item_type_and_answer_shapes():
    for item_type in core.EXERCISE_TYPES:
        assert core.validate_item_type(item_type) == item_type
        assert core.validate_answer(item_type, None) is None
    assert core.validate_item_type(None) is None
    for bad in ["essay", "", 1, "SINGLE_CHOICE"]:
        with pytest.raises(ValueError):
            core.validate_item_type(bad)

    choices = '["a) 1", "b) 2", "c) 3"]'
    assert core.parse_choice_letters(choices) == ["a", "b", "c"]
    assert core.parse_choice_letters(["a) 1", "b) 2"]) == ["a", "b"]
    assert core.parse_choice_letters(None) == []
    assert core.parse_choice_letters("not json") == []

    assert core.validate_answer("single_choice", {"letter": "b"}, choices) == {"letter": "b"}
    assert core.validate_answer("multiple_choice", {"letters": ["c", "a", "c"]}, choices) == {
        "letters": ["c", "a"]
    }
    assert core.validate_answer("true_false", {"value": True}) == {"value": True}
    assert core.validate_answer("true_false", {"value": False}) == {"value": False}
    assert core.validate_answer("written", {"text": "  x=2  "}) == {"text": "x=2"}
    assert core.validate_answer("written", {"text": "   "}) is None
    assert core.validate_answer("written", None, choices) is None


def test_validate_answer_rejects_invalid_shapes_and_unknown_letters():
    choices = ["a) 1", "b) 2"]
    bad_cases = [
        ("single_choice", {"letter": "z"}, choices),
        ("single_choice", {"letter": "bb"}, choices),
        ("single_choice", {}, choices),
        ("multiple_choice", {"letters": []}, choices),
        ("multiple_choice", {"letters": "a"}, choices),
        ("multiple_choice", {"letters": ["a", 1]}, choices),
        ("multiple_choice", {"letters": ["a", "z"]}, choices),
        ("multiple_choice", {}, choices),
        ("true_false", {"value": 1}, choices),
        ("true_false", {"value": "true"}, choices),
        ("true_false", {}, choices),
        ("written", {"text": 3}, choices),
        ("written", {}, choices),
        ("single_choice", "b", choices),
        (None, {"letter": "a"}, choices),
        ("unknown", {"letter": "a"}, choices),
    ]
    for item_type, answer, choice_list in bad_cases:
        with pytest.raises(ValueError):
            core.validate_answer(item_type, answer, choice_list)


# --- typed import -----------------------------------------------------------


def test_typed_import_carries_item_type_and_answer(tmp_path):
    bank = tmp_path / "bank"
    path = tmp_path / "typed.json"
    path.write_text(
        json.dumps(
            [
                {
                    "text_latex": "Alege $2+2$.",
                    "choices": ["a) 3", "b) 4"],
                    "item_type": "single_choice",
                    "answer": {"letter": "b"},
                },
                {
                    "text_latex": "Alege numerele pare.",
                    "choices": ["a) 2", "b) 3", "c) 4"],
                    "item_type": "multiple_choice",
                    "answer": {"letters": ["a", "c"]},
                },
                {
                    "text_latex": "2+2=4.",
                    "item_type": "true_false",
                    "answer": {"value": True},
                },
                {
                    "text_latex": "Rezolvați $2x=4$.",
                    "item_type": "written",
                    "answer": {"text": "x=2"},
                },
                {"text_latex": "Exercițiu fără tip."},
            ]
        ),
        encoding="utf-8",
    )
    core.add_typed_source(ADMIN, bank, path)
    exercises = core.list_exercises(ADMIN, bank)
    assert len(exercises) == 5
    assert exercises[0]["item_type"] == "single_choice"
    assert json.loads(exercises[0]["answer_json"]) == {"letter": "b"}
    assert exercises[1]["item_type"] == "multiple_choice"
    assert json.loads(exercises[1]["answer_json"]) == {"letters": ["a", "c"]}
    assert exercises[2]["item_type"] == "true_false"
    assert json.loads(exercises[2]["answer_json"]) == {"value": True}
    assert exercises[3]["item_type"] == "written"
    assert json.loads(exercises[3]["answer_json"]) == {"text": "x=2"}
    assert exercises[4]["item_type"] is None
    assert exercises[4]["answer_json"] is None
    untyped = core.read_exercise(ADMIN, bank, exercises[4]["id"])
    assert untyped["item_type"] is None
    assert untyped["answer_json"] is None


def test_typed_import_rejects_bad_type_or_answer_before_writing(tmp_path):
    bank = tmp_path / "bank"
    bad_items = [
        [{"text_latex": "x", "item_type": "essay"}],
        [
            {
                "text_latex": "x",
                "choices": ["a) 1", "b) 2"],
                "item_type": "single_choice",
                "answer": {"letter": "z"},
            }
        ],
        [
            {
                "text_latex": "x",
                "item_type": "true_false",
                "answer": {"value": "yes"},
            }
        ],
        [{"text_latex": "x", "answer": {"text": "x=2"}}],
    ]
    for index, items in enumerate(bad_items):
        path = tmp_path / f"bad-{index}.json"
        path.write_text(json.dumps(items), encoding="utf-8")
        with pytest.raises(core.InvalidTypedFile):
            core.add_typed_source(ADMIN, bank, path)
        assert core.list_sources(ADMIN, bank) == []


# --- edit and read ----------------------------------------------------------


def test_edit_and_read_item_type_and_answer_json(tmp_path):
    bank = _make_bank(tmp_path)
    exercise = core.list_exercises(ADMIN, bank)[0]
    updated = core.edit_exercise(
        ADMIN,
        bank,
        exercise["id"],
        {"item_type": "single_choice", "answer_json": json.dumps({"letter": "b"})},
    )
    assert updated["edited_by_user"] == 1
    assert updated["item_type"] == "single_choice"
    assert json.loads(updated["answer_json"]) == {"letter": "b"}

    read_back = core.read_exercise(ADMIN, bank, exercise["id"])
    assert read_back["item_type"] == "single_choice"
    assert json.loads(read_back["answer_json"]) == {"letter": "b"}

    updated_dict = core.edit_exercise(
        ADMIN,
        bank,
        exercise["id"],
        {"answer_json": {"letters": ["a", "b"]}, "item_type": "multiple_choice"},
    )
    assert json.loads(updated_dict["answer_json"]) == {"letters": ["a", "b"]}

    with pytest.raises(ValueError):
        core.edit_exercise(ADMIN, bank, exercise["id"], {"item_type": "unknown"})
    with pytest.raises(ValueError):
        core.edit_exercise(
            ADMIN,
            bank,
            exercise["id"],
            {"item_type": "single_choice", "answer_json": {"letter": "z"}},
        )


def test_edit_keeps_exam_answer_fields_unchanged(tmp_path):
    bank = tmp_path / "bank"
    with Database(bank) as database:
        source_id = database.create_source(
            filename="examen.pdf",
            sha256="sha-exam",
            page_count=1,
            format="current",
            original_path="originals/sha-exam.pdf",
            imported_at=NOW,
        )
        exercise_id = database.insert_exercise(
            source_id=source_id,
            subject=1,
            exercise_number=1,
            answer_kind="letter",
            answer_letter="a",
            transcription_latex="x",
            choices_json='["a) 1", "b) 2"]',
            created_at=NOW,
            updated_at=NOW,
        )
    updated = core.edit_exercise(
        ADMIN,
        bank,
        exercise_id,
        {"item_type": "single_choice", "answer_json": {"letter": "b"}},
    )
    assert updated["answer_kind"] == "letter"
    assert updated["answer_letter"] == "a"
    assert updated["answer_image_file"] is None
    assert updated["item_type"] == "single_choice"
    assert json.loads(updated["answer_json"]) == {"letter": "b"}


# --- generation -------------------------------------------------------------


def test_generate_exercises_with_type_and_answer_and_no_bank_write(tmp_path):
    bank = _make_bank(tmp_path)
    before = _bank_snapshot(bank)
    images_before = _image_files(bank)
    payload = {
        "exercises": [
            {
                "text_latex": "Calculați $3+4$.",
                "choices": ["a) 6", "b) 7"],
                "item_type": "single_choice",
                "answer": {"letter": "b"},
            }
        ]
    }
    fake = FakeClient([_text_response(json.dumps(payload))])
    result = generation.generate_exercises(
        chat.READER,
        bank,
        example_ids=[1],
        count=1,
        item_type="single_choice",
        answer=True,
        client=fake,
    )
    assert result == [
        {
            "text_latex": "Calculați $3+4$.",
            "choices": ["a) 6", "b) 7"],
            "item_type": "single_choice",
            "answer": {"letter": "b"},
        }
    ]
    prompt = fake.calls[0]["messages"][0]["content"]
    assert "single_choice" in prompt
    assert "item_type" in prompt
    assert "answer" in prompt
    assert _bank_snapshot(bank) == before
    assert _image_files(bank) == images_before
    with Database(bank) as database:
        assert database.list_ai_calls() == []


def test_generate_exercises_with_concrete_answer_and_validation(tmp_path):
    bank = _make_bank(tmp_path)
    payload = {
        "exercises": [
            {
                "text_latex": "Exercițiu.",
                "choices": ["a) 1", "b) 2"],
            }
        ]
    }
    fake = FakeClient([_text_response(json.dumps(payload))])
    result = generation.generate_exercises(
        chat.READER,
        bank,
        topic_ids=["A1.1.b.1"],
        count=1,
        item_type="single_choice",
        answer={"letter": "b"},
        client=fake,
    )
    assert result[0]["item_type"] == "single_choice"
    assert result[0]["answer"] == {"letter": "b"}

    empty_fake = FakeClient([])
    with pytest.raises(ValueError):
        generation.generate_exercises(
            chat.READER,
            bank,
            example_ids=[1],
            item_type="essay",
            client=empty_fake,
        )
    with pytest.raises(ValueError):
        generation.generate_exercises(
            chat.READER,
            bank,
            example_ids=[1],
            answer={"letter": "b"},
            client=empty_fake,
        )
    assert empty_fake.calls == []

    with pytest.raises(ai.AIValidationError):
        ai.validate_generation({"exercises": [{"text_latex": "x", "item_type": "unknown"}]})
    with pytest.raises(ai.AIValidationError):
        ai.validate_generation(
            {
                "exercises": [
                    {
                        "text_latex": "x",
                        "choices": ["a) 1"],
                        "item_type": "single_choice",
                        "answer": {"letter": "b"},
                    }
                ]
            }
        )
    with pytest.raises(ai.AIValidationError):
        ai.validate_generation({"exercises": [{"text_latex": "x", "answer": {"text": "y"}}]})


def test_generated_entries_flow_to_selection_snapshots_and_answer_key(tmp_path):
    bank = _make_bank(tmp_path)
    state = chat.SessionState()
    payload = {
        "exercises": [
            {
                "text_latex": "Alege $5+5$.",
                "choices": ["a) 9", "b) 10"],
                "item_type": "single_choice",
                "answer": {"letter": "b"},
            }
        ]
    }
    fake = FakeClient([_text_response(json.dumps(payload))])
    result, ok = chat.execute_tool(
        state,
        bank,
        "generate_exercises",
        {"example_ids": [1], "count": 1, "item_type": "single_choice", "answer": True},
        client=fake,
    )
    assert ok
    assert state.generated[0]["item_type"] == "single_choice"
    assert state.generated[0]["answer"] == {"letter": "b"}
    assert result["generated"][0]["item_type"] == "single_choice"
    assert result["generated"][0]["answer"] == {"letter": "b"}

    saved, ok = chat.execute_tool(state, bank, "save_sheet", {})
    assert ok
    snapshot = state.snapshots[saved["sheet_id"]].entries
    assert snapshot[0]["exercise"]["item_type"] == "single_choice"
    assert snapshot[0]["exercise"]["answer"] == {"letter": "b"}
    exported, ok = chat.execute_tool(state, bank, "export_sheet", {"sheet_id": saved["sheet_id"]})
    assert ok
    assert exported["entries"][0]["item_type"] == "single_choice"
    barem, ok = chat.execute_tool(state, bank, "export_answer_key", {"sheet_id": saved["sheet_id"]})
    assert ok
    assert barem["url"] == f"/sheets/chat/{saved['sheet_id']}/barem"


def test_generate_without_item_type_keeps_type_less_entries(tmp_path):
    bank = _make_bank(tmp_path)
    state = chat.SessionState()
    fake = FakeClient([_text_response(json.dumps({"exercises": [{"text_latex": "Nou"}]}))])
    result, ok = chat.execute_tool(
        state,
        bank,
        "generate_exercises",
        {"example_ids": [1]},
        client=fake,
    )
    assert ok
    assert state.generated[0] == {
        "generated": True,
        "text_latex": "Nou",
        "choices": [],
        "label": "Exercițiul generat 1",
    }
    assert "item_type" not in result["generated"][0]
    assert "answer" not in result["generated"][0]


def test_add_generated_exercises_accepts_and_validates_type_and_answer(tmp_path):
    bank = _make_bank(tmp_path)
    before = _bank_snapshot(bank)
    state = chat.SessionState()
    payload, ok = chat.execute_tool(
        state,
        bank,
        "add_generated_exercises",
        {
            "exercises": [
                {
                    "text_latex": "Alege $2+2$.",
                    "choices": ["a) 3", "b) 4"],
                    "item_type": "single_choice",
                    "answer": {"letter": "b"},
                },
                {
                    "text_latex": "2+2=4.",
                    "item_type": "true_false",
                    "answer": {"value": True},
                },
            ]
        },
    )
    assert ok
    assert state.generated[0]["item_type"] == "single_choice"
    assert state.generated[0]["answer"] == {"letter": "b"}
    assert state.generated[1]["item_type"] == "true_false"
    assert payload["generated"][1]["answer"] == {"value": True}

    before_generated = copy.deepcopy(state.generated)
    for args in [
        {"exercises": [{"text_latex": "x", "item_type": "essay"}]},
        {
            "exercises": [
                {
                    "text_latex": "x",
                    "choices": ["a) 1"],
                    "item_type": "single_choice",
                    "answer": {"letter": "z"},
                }
            ]
        },
        {"exercises": [{"text_latex": "x", "answer": {"text": "y"}}]},
    ]:
        error_payload, ok = chat.execute_tool(state, bank, "add_generated_exercises", args)
        assert not ok
        assert "error" in error_payload
        assert state.generated == before_generated
    assert _bank_snapshot(bank) == before


# --- web app display --------------------------------------------------------


def test_webapp_shows_type_badge_and_source_meta(tmp_path, login):
    bank = tmp_path / "bank"
    path = tmp_path / "typed.json"
    path.write_text(
        json.dumps(
            [
                {
                    "text_latex": "Alege $1+1$.",
                    "choices": ["a) 1", "b) 2"],
                    "item_type": "single_choice",
                    "answer": {"letter": "b"},
                },
                {
                    "text_latex": "Alege numerele pare.",
                    "choices": ["a) 2", "b) 3"],
                    "item_type": "multiple_choice",
                    "answer": {"letters": ["a"]},
                },
                {"text_latex": "2+2=5.", "item_type": "true_false", "answer": {"value": False}},
                {"text_latex": "Rezolvă $x=1$.", "item_type": "written", "answer": {"text": "1"}},
                {"text_latex": "Fără tip."},
            ]
        ),
        encoding="utf-8",
    )
    core.add_typed_source(ADMIN, bank, path)
    core.create_admin("admin", "password", bank)
    client = TestClient(create_app(bank))
    login(client)
    source_page = client.get("/sources/1")
    assert source_page.status_code == 200
    for label in [
        "alegere unică",
        "alegere multiplă",
        "adevărat/fals",
        "rezolvare scrisă",
    ]:
        assert label in source_page.text

    for exercise_id, label in [
        (1, "alegere unică"),
        (2, "alegere multiplă"),
        (3, "adevărat/fals"),
        (4, "rezolvare scrisă"),
    ]:
        page = client.get(f"/sources/1/exercises/{exercise_id}")
        assert page.status_code == 200
        assert '<span class="badge type">' in page.text
        assert label in page.text
    untyped_page = client.get("/sources/1/exercises/5")
    assert untyped_page.status_code == 200
    assert '<span class="badge type">' not in untyped_page.text
    assert "Alege" in source_page.text


# --- answer key -------------------------------------------------------------


def _answer_key_bank(tmp_path: Path) -> Path:
    bank = tmp_path / "bank"
    path = tmp_path / "answers.json"
    path.write_text(
        json.dumps(
            [
                {
                    "text_latex": "Unic $1+1$.",
                    "choices": ["a) 1", "b) 2"],
                    "item_type": "single_choice",
                    "answer": {"letter": "b"},
                },
                {
                    "text_latex": "Multiplu.",
                    "choices": ["a) 2", "b) 3", "c) 4"],
                    "item_type": "multiple_choice",
                    "answer": {"letters": ["a", "c"]},
                },
                {
                    "text_latex": "Propoziția unu.",
                    "item_type": "true_false",
                    "answer": {"value": True},
                },
                {
                    "text_latex": "Propoziția doi.",
                    "item_type": "true_false",
                    "answer": {"value": False},
                },
                {"text_latex": "Scris.", "item_type": "written", "answer": {"text": "x=2"}},
                {"text_latex": "Fără răspuns."},
            ]
        ),
        encoding="utf-8",
    )
    core.add_typed_source(ADMIN, bank, path)
    core.create_admin("admin", "password", bank)
    return bank


def test_answer_key_for_saved_mcp_sheet_lists_answers_in_order(tmp_path, live_base_url, login):
    bank = _answer_key_bank(tmp_path)
    server = build_server(bank, base_url=live_base_url)

    async def _scenario():
        await server.call_tool(
            "select_exercises", {"action": "set", "exercise_ids": [1, 2, 3, 4, 5, 6]}
        )
        saved = _result_json(await server.call_tool("save_sheet", {}))
        barem = _result_json(
            await server.call_tool("export_answer_key", {"sheet_id": saved["sheet_id"]})
        )
        return saved, barem

    saved, barem = asyncio.run(_scenario())
    assert barem["sheet_id"] == saved["sheet_id"]
    assert barem["count"] == 6
    assert barem["url"] == f"{live_base_url}/sheets/mcp/{saved['sheet_id']}/barem"

    web = TestClient(create_app(bank))
    login(web)
    sheet_page = web.get(f"/sheets/mcp/{saved['sheet_id']}")
    assert sheet_page.status_code == 200
    assert "Răspuns corect" not in sheet_page.text
    assert "Adevărat" not in sheet_page.text
    assert "x=2" not in sheet_page.text

    key_page = web.get(f"/sheets/mcp/{saved['sheet_id']}/barem")
    assert key_page.status_code == 200
    items = key_page.text.split('<div class="answer-key-item">')[1:]
    answers = [
        item.split('class="answer-key-answer">')[1].split("</span>")[0].strip() for item in items
    ]
    assert answers == [
        "Răspuns corect: b)",
        "Răspuns corect: a), c)",
        "Răspuns corect: Adevărat",
        "Răspuns corect: Fals",
        "Răspuns corect: x=2",
        "—",
    ]
    query_page = web.get(f"/sheets/mcp/{saved['sheet_id']}?answer_key=true")
    assert query_page.status_code == 200
    assert "Răspuns corect: b)" in query_page.text


def test_answer_key_for_generated_entries_and_chat_sheet(tmp_path):
    bank = _make_bank(tmp_path)
    state = chat.SessionState()
    chat.execute_tool(
        state,
        bank,
        "add_generated_exercises",
        {
            "exercises": [
                {
                    "text_latex": "Generat.",
                    "item_type": "true_false",
                    "answer": {"value": True},
                },
                {
                    "text_latex": "Generat scris.",
                    "item_type": "written",
                    "answer": {"text": "42"},
                },
            ]
        },
    )
    saved, ok = chat.execute_tool(state, bank, "save_sheet", {})
    assert ok
    entries = state.snapshots[saved["sheet_id"]].entries
    assert core.answer_key_text(entries[0]["exercise"]) == "Răspuns corect: Adevărat"
    assert core.answer_key_text(entries[1]["exercise"]) == "Răspuns corect: 42"

    barem, ok = chat.execute_tool(state, bank, "export_answer_key", {"sheet_id": saved["sheet_id"]})
    assert ok
    assert barem["url"] == f"/sheets/chat/{saved['sheet_id']}/barem"
    missing, ok = chat.execute_tool(state, bank, "export_answer_key", {"sheet_id": "missing"})
    assert not ok
    assert "nu există" in missing["error"]


def test_bank_exam_answer_letter_is_not_shown_on_answer_key():
    exercise = {
        "item_type": None,
        "answer_json": None,
        "answer_kind": "letter",
        "answer_letter": "a",
        "choices_json": '["a) 1", "b) 2"]',
    }
    assert core.answer_key_text(exercise) == "—"
    corrupt = {"item_type": "single_choice", "answer_json": "{not json"}
    assert core.answer_key_text(corrupt) == "—"
