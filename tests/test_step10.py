import asyncio
import json
import re
from pathlib import Path

from fastapi.testclient import TestClient

from culegere import ai, core
from culegere.db import SCHEMA_VERSION, Database
from culegere.mcp import build_server
from culegere.webapp import create_app

NOW = "2026-12-26T00:00:00+00:00"
DEFAULT_MODEL = "anthropic/claude-haiku-5.5"
BASE_URL = "http://127.0.0.1:8000"
ANSWER_IMAGE = "images/1/answer-key.png"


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

        def add(
            source_id: int,
            position: int,
            *,
            subject: int | None = None,
            exercise_number: int | None = None,
            transcription: str | None = None,
            choices: str | None = None,
            topics: list[str] | None = None,
            answer_kind: str | None = None,
            answer_letter: str | None = None,
            answer_image_file: str | None = None,
        ) -> int:
            exercise_id = db.insert_exercise(
                source_id=source_id,
                position=position,
                subject=subject,
                exercise_number=exercise_number,
                transcription_latex=transcription,
                choices_json=choices,
                answer_kind=answer_kind,
                answer_letter=answer_letter,
                answer_image_file=answer_image_file,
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

        # 1: transcribed with choices and a letter answer.
        add(
            source_a,
            1,
            transcription="Calculează $2+3$.",
            choices='["a) 4", "b) 5"]',
            topics=["A1.4.a.2"],
            answer_kind="letter",
            answer_letter="d",
        )
        # 2: image-only with an answer-key image.
        add(
            source_a,
            2,
            topics=["A1.4.a.2"],
            answer_kind="image",
            answer_image_file=ANSWER_IMAGE,
        )
        # 3: EN sheet exercise with a letter answer.
        add(
            source_b,
            1,
            subject=1,
            exercise_number=1,
            transcription="Subiectul I: $2+3=?$",
            answer_kind="letter",
            answer_letter="d",
        )
        # 4: EN sheet image-only exercise with an answer-key image.
        add(
            source_c,
            1,
            subject=1,
            exercise_number=1,
            answer_kind="image",
            answer_image_file=ANSWER_IMAGE,
        )

    for source_id, exercise_ids in [(1, range(1, 3)), (2, range(3, 4)), (3, range(4, 5))]:
        image_dir = bank / "images" / str(source_id)
        image_dir.mkdir(parents=True, exist_ok=True)
        for exercise_id in exercise_ids:
            (image_dir / f"ex-{exercise_id}.png").write_bytes(b"image")
    (bank / "images" / "1" / "answer-key.png").write_bytes(b"answer")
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


def _assert_workspace_per_exercise(html: str, expected: int) -> None:
    assert html.count('<div class="sheet-exercise">') == expected
    # Working space is the exercise's bottom padding (3 cm), so it flows with
    # the exercise and never creates an empty trailing page.
    assert re.search(r"\.sheet-exercise\s*\{[^}]*padding:\s*1rem 0 3cm;", html)
    print_css = html.split("@media print", 1)[1]
    assert re.search(r"\.sheet-exercise\s*\{[^}]*padding:\s*\.5rem 0 3cm;", print_css)


def _assert_no_answers(html: str) -> None:
    assert ANSWER_IMAGE not in html
    assert "Răspuns" not in html
    assert "Litera d" not in html
    assert "litera d" not in html


def test_personalised_sheet_has_workspace_per_exercise_and_no_answers(tmp_path, login):
    bank = _make_bank(tmp_path)
    client = TestClient(create_app(bank))
    login(client)
    response = client.get("/sheets/personalised/sheet?exercises=1&exercises=2")
    assert response.status_code == 200
    _assert_workspace_per_exercise(response.text, 2)
    _assert_no_answers(response.text)


def test_chat_sheet_has_workspace_per_exercise_and_no_answers(tmp_path, login):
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
    _assert_workspace_per_exercise(sheet.text, 2)
    _assert_no_answers(sheet.text)


def test_mcp_sheet_has_workspace_per_exercise_including_generated(tmp_path, live_base_url, login):
    bank = _make_bank(tmp_path)
    server = build_server(bank, base_url=live_base_url)

    async def _create_sheet():
        await server.call_tool("select_exercises", {"action": "set", "exercise_ids": [1, 2]})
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

    saved = asyncio.run(_create_sheet())
    web = TestClient(create_app(bank))
    login(web)
    page = web.get(f"/sheets/mcp/{saved['sheet_id']}")
    assert page.status_code == 200
    _assert_workspace_per_exercise(page.text, 3)
    assert "Calculează $8-3$." in page.text
    _assert_no_answers(page.text)


def test_en_sheet_has_workspace_per_exercise_and_no_answers(tmp_path, login):
    bank = _make_bank(tmp_path)
    client = TestClient(create_app(bank))
    login(client)
    response = client.get("/sheets/en", params={"subject": 1, "number": 1})
    assert response.status_code == 200
    _assert_workspace_per_exercise(response.text, 2)
    _assert_no_answers(response.text)


def test_workspace_css_is_single_fixed_default_and_breakable(tmp_path, login):
    bank = _make_bank(tmp_path)
    client = TestClient(create_app(bank))
    login(client)
    html = client.get("/sheets/personalised/sheet?exercises=1").text

    # A single fixed default working space, in cm, shown on screen and in print.
    assert html.count("padding: 1rem 0 3cm") == 1
    print_css = html.split("@media print", 1)[1]
    assert re.search(r"\.sheet-exercise\s*\{[^}]*padding:\s*\.5rem 0 3cm;", print_css)
    assert ".workspace" not in html

    # The exercise statement is protected from splitting; the exercise block
    # (and its bottom working space) is breakable so no empty page is created.
    statement_rule = re.search(r"\.sheet-statement\s*\{([^}]*)\}", html)
    assert statement_rule is not None
    assert "page-break-inside: avoid" in statement_rule.group(1)
    assert "break-inside: avoid" in statement_rule.group(1)
    exercise_rule = re.search(r"\.sheet-exercise\s*\{([^}]*)\}", html)
    assert exercise_rule is not None
    assert "avoid" not in exercise_rule.group(1)


def test_workspace_only_on_sheets_and_no_schema_change(tmp_path, login):
    bank = _make_bank(tmp_path)
    client = TestClient(create_app(bank))
    login(client)
    source_page = client.get("/sources/1")
    assert source_page.status_code == 200
    assert 'class="workspace"' not in source_page.text
    exercise_page = client.get("/sources/1/exercises/1")
    assert exercise_page.status_code == 200
    assert 'class="workspace"' not in exercise_page.text

    with Database(bank) as db:
        assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
