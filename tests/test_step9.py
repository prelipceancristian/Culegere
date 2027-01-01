import asyncio
import json
import re
from pathlib import Path

from fastapi.testclient import TestClient

from culegere import ai, core
from culegere.db import SCHEMA_VERSION, Database
from culegere.mcp import build_server
from culegere.webapp import create_app

NOW = "2026-12-24T00:00:00+00:00"
DEFAULT_MODEL = "anthropic/claude-haiku-5.5"
BASE_URL = "http://127.0.0.1:8000"
TRANSCRIPTION = (
    "Calculează $\\frac{1}{2}+\\frac{1}{4}$.\\\\ a) Scrie rezultatul.\\\\ b) Compară cu $1$."
)


def _make_bank(tmp_path: Path) -> Path:
    bank = tmp_path / "bank"
    with Database(bank) as db:
        source_a = db.create_source(
            filename="a.pdf",
            sha256="sha-a",
            page_count=1,
            format="typed",
            original_path="originals/sha-a.pdf",
            imported_at=NOW,
        )
        source_b = db.create_source(
            filename="b.pdf",
            sha256="sha-b",
            page_count=1,
            format="current",
            original_path="originals/sha-b.pdf",
            imported_at=NOW,
        )
        source_c = db.create_source(
            filename="c.pdf",
            sha256="sha-c",
            page_count=1,
            format="current",
            original_path="originals/sha-c.pdf",
            imported_at=NOW,
        )
        source_d = db.create_source(
            filename="d.pdf",
            sha256="sha-d",
            page_count=1,
            format="current",
            original_path="originals/sha-d.pdf",
            imported_at=NOW,
        )

        def add(
            source_id: int,
            position: int,
            *,
            subject: int | None = None,
            exercise_number: int | None = None,
            transcription: str | None = None,
            choices: str | None = None,
            topics: list[str] | None = None,
        ) -> int:
            exercise_id = db.insert_exercise(
                source_id=source_id,
                position=position,
                subject=subject,
                exercise_number=exercise_number,
                transcription_latex=transcription,
                choices_json=choices,
                created_at=NOW,
                updated_at=NOW,
            )
            db.replace_exercise_images(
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
            if topics:
                db.replace_exercise_topics(exercise_id, topics)
            return exercise_id

        # 1: transcribed with choices and line breaks; 2: no transcription;
        # 3: blank transcription; 4: transcribed without choices.
        add(
            source_a,
            1,
            transcription=TRANSCRIPTION,
            choices='["a) 1/4", "b) 3/4"]',
            topics=["A1.4.a.2"],
        )
        add(source_a, 2, topics=["A1.4.a.2"])
        add(source_a, 3, transcription="   ", topics=["A1.4.a.2"])
        add(source_a, 4, transcription="Rezolvă $2x=10$.", topics=["A1.4.a.2"])
        # EN sheet: one transcribed source and one image-only source.
        add(
            source_b,
            1,
            subject=1,
            exercise_number=1,
            transcription="Subiectul I: $2+3=?$",
            choices='["a) 4", "b) 5"]',
        )
        add(source_c, 1, subject=1, exercise_number=1)
        # Subject II, exercise 1 has position 7 but must keep alt "Exercițiul 1".
        add(source_d, 1, subject=2, exercise_number=1)

    for source_id, exercise_ids in [
        (1, range(1, 5)),
        (2, range(5, 6)),
        (3, range(6, 7)),
        (4, range(7, 8)),
    ]:
        image_dir = bank / "images" / str(source_id)
        image_dir.mkdir(parents=True, exist_ok=True)
        for exercise_id in exercise_ids:
            (image_dir / f"ex-{exercise_id}.png").write_bytes(b"image")
    core.create_admin("admin", "password", bank)
    return bank


def _text_response(text: str) -> ai.AIResult:
    return ai.AIResult(content=text, prompt_tokens=0, completion_tokens=0, cost_usd=0.0)


def _tool_response(*calls: tuple[str, dict], content: str = "") -> ai.AIResult:
    tool_calls = [
        ai.ToolCall(
            id=f"call-{index}",
            name=name,
            arguments=json.dumps(arguments, ensure_ascii=False),
        )
        for index, (name, arguments) in enumerate(calls, start=1)
    ]
    return ai.AIResult(
        content=content,
        prompt_tokens=0,
        completion_tokens=0,
        cost_usd=0.0,
        tool_calls=tool_calls,
    )


class FakeChatClient:
    def __init__(self, responses):
        self.responses = list(responses)

    def chat(self, messages, tools, model=None):
        response = self.responses.pop(0)
        if callable(response):
            return response(messages, tools, model)
        return response


def _export_saved_response(messages, tools, model):
    last_result = json.loads(messages[-1]["content"])
    return _tool_response(("export_sheet", {"sheet_id": last_result["sheet_id"]}))


def _result_json(result) -> dict:
    return json.loads(result.content[0].text)


def test_personalised_sheet_renders_transcription_and_choices_instead_of_images(tmp_path, login):
    bank = _make_bank(tmp_path)
    client = TestClient(create_app(bank))
    login(client)
    response = client.get(
        "/sheets/personalised/sheet?exercises=1&exercises=2&exercises=3&exercises=4"
    )
    assert response.status_code == 200
    text = response.text
    assert text.count('<div class="sheet-exercise">') == 4
    assert "page-break-inside: avoid" in text

    # Exercise 1: transcription, line breaks and choices, no crop image.
    assert "Calculează $\\frac{1}{2}+\\frac{1}{4}$." in text
    assert "a) Scrie rezultatul.\nb) Compară cu $1$." in text
    assert "$\\frac{1}{2}+\\frac{1}{4}$" in text
    assert text.count('<ul class="choices">') == 1
    assert "a) 1/4" in text
    assert "b) 3/4" in text
    assert "images/1/ex-1.png" not in text
    assert "Sursa: a.pdf" in text
    assert 'href="/sources/1/exercises/1"' in text
    assert "Deschide exercițiul" in text

    # Exercises 2 and 3 (missing and blank transcription): crop images.
    assert "images/1/ex-2.png" in text
    assert "images/1/ex-3.png" in text
    assert 'href="/sources/1/exercises/2"' in text
    assert 'href="/sources/1/exercises/3"' in text

    # Exercise 4: transcription without choices, no crop image.
    assert "Rezolvă $2x=10$." in text
    assert "images/1/ex-4.png" not in text
    assert 'href="/sources/1/exercises/4"' in text


def test_chat_sheet_renders_bank_transcription_and_choices(tmp_path, login):
    bank = _make_bank(tmp_path)
    fake = FakeChatClient(
        [
            _tool_response(("select_exercises", {"action": "set", "exercise_ids": [1, 2]})),
            _tool_response(("save_sheet", {})),
            _export_saved_response,
            _text_response("Am creat fișa."),
        ]
    )
    client = TestClient(create_app(bank, chat_client=fake))
    login(client)
    response = client.post(
        "/chat",
        data={"message": "două exerciții", "model": DEFAULT_MODEL},
        follow_redirects=True,
    )
    assert response.status_code == 200
    sheet_url = re.findall(r"/sheets/chat/[A-Za-z0-9_-]+", response.text)[0]
    sheet = client.get(sheet_url)
    assert sheet.status_code == 200
    text = sheet.text
    assert text.count('<div class="sheet-exercise">') == 2
    assert "Calculează $\\frac{1}{2}+\\frac{1}{4}$." in text
    assert "a) Scrie rezultatul.\nb) Compară cu $1$." in text
    assert "a) 1/4" in text
    assert "b) 3/4" in text
    assert "images/1/ex-1.png" not in text
    assert "images/1/ex-2.png" in text
    assert "Sursa: a.pdf" in text
    assert "Deschide exercițiul" in text


def test_mcp_sheet_renders_bank_transcription_and_choices(tmp_path, live_base_url, login):
    bank = _make_bank(tmp_path)
    server = build_server(bank, base_url=live_base_url)

    async def _create_sheet():
        await server.call_tool("select_exercises", {"action": "set", "exercise_ids": [1, 2]})
        return _result_json(await server.call_tool("save_sheet", {}))

    saved = asyncio.run(_create_sheet())
    web = TestClient(create_app(bank))
    login(web)
    page = web.get(f"/sheets/mcp/{saved['sheet_id']}")
    assert page.status_code == 200
    text = page.text
    assert text.count('<div class="sheet-exercise">') == 2
    assert "Calculează $\\frac{1}{2}+\\frac{1}{4}$." in text
    assert "a) Scrie rezultatul.\nb) Compară cu $1$." in text
    assert "a) 1/4" in text
    assert "b) 3/4" in text
    assert "images/1/ex-1.png" not in text
    assert "images/1/ex-2.png" in text
    assert "Sursa: a.pdf" in text
    assert "Deschide exercițiul" in text

    # Older snapshots without a pre-parsed entry-level choices list still work.
    sheet_file = bank / "mcp_sheets" / f"{saved['sheet_id']}.json"
    stored = json.loads(sheet_file.read_text(encoding="utf-8"))
    for entry in stored:
        entry.pop("choices", None)
    sheet_file.write_text(json.dumps(stored, ensure_ascii=False), encoding="utf-8")
    old_page = web.get(f"/sheets/mcp/{saved['sheet_id']}")
    assert old_page.status_code == 200
    assert "a) 1/4" in old_page.text
    assert "b) 3/4" in old_page.text


def test_en_sheet_renders_transcription_choices_and_image_fallback(tmp_path, login):
    bank = _make_bank(tmp_path)
    client = TestClient(create_app(bank))
    login(client)
    response = client.get("/sheets/en", params={"subject": 1, "number": 1})
    assert response.status_code == 200
    text = response.text
    assert "Evaluare Națională — Subiectul I, exercițiul 1" in text
    assert "Creează fișa" in text
    assert text.count('class="sheet-exercise"') == 2
    assert "Subiectul I: $2+3=?$" in text
    assert "a) 4" in text
    assert "b) 5" in text
    assert "images/2/ex-5.png" not in text
    assert "images/3/ex-6.png" in text
    assert "Sursa: b.pdf" in text
    assert "Sursa: c.pdf" in text
    assert text.index("Sursa: b.pdf") < text.index("Sursa: c.pdf")
    assert "Deschide exercițiul" not in text

    subject_two = client.get("/sheets/en", params={"subject": 2, "number": 1})
    assert subject_two.status_code == 200
    assert 'alt="Exercițiul 1, partea 1"' in subject_two.text
    assert "Exercițiul 7" not in subject_two.text


def test_generated_entries_unchanged(tmp_path, live_base_url, login):
    bank = _make_bank(tmp_path)
    server = build_server(bank, base_url=live_base_url)

    async def _scenario():
        await server.call_tool(
            "add_generated_exercises",
            {
                "exercises": [
                    {
                        "text_latex": "Calculează $8-3$.",
                        "choices": ["a) 4", "b) 5"],
                    }
                ]
            },
        )
        return _result_json(await server.call_tool("save_sheet", {}))

    saved = asyncio.run(_scenario())
    web = TestClient(create_app(bank))
    login(web)
    text = web.get(f"/sheets/mcp/{saved['sheet_id']}").text
    assert "Calculează $8-3$." in text
    assert "a) 4" in text
    assert "b) 5" in text
    assert "Sursa:" not in text
    assert "Deschide exercițiul" not in text
    assert "<img" not in text


def test_bank_browse_and_exercise_pages(tmp_path, login):
    bank = _make_bank(tmp_path)
    client = TestClient(create_app(bank))
    login(client)
    source_page = client.get("/sources/1")
    assert source_page.status_code == 200
    # Step 11: transcribed exercises render inline text instead of the crop.
    assert "Calculează $\\frac{1}{2}+\\frac{1}{4}$." in source_page.text
    assert "images/1/ex-1.png" not in source_page.text
    assert "images/1/ex-2.png" in source_page.text
    assert "Transcriere" not in source_page.text

    exercise_page = client.get("/sources/1/exercises/1")
    assert exercise_page.status_code == 200
    assert "images/1/ex-1.png" in exercise_page.text
    assert "Transcriere" in exercise_page.text
    assert "Calculează $\\frac{1}{2}+\\frac{1}{4}$." in exercise_page.text

    with Database(bank) as db:
        assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
