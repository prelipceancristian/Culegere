import asyncio
import json
import re
from pathlib import Path

from fastapi.testclient import TestClient

from culegere import ai
from culegere.db import Database
from culegere.mcp import build_server
from culegere.webapp import create_app

NOW = "2026-12-26T00:00:00+00:00"
DEFAULT_MODEL = "anthropic/claude-haiku-5.5"
BASE_URL = "http://127.0.0.1:8000"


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
        ) -> int:
            exercise_id = db.insert_exercise(
                source_id=source_id,
                position=position,
                subject=subject,
                exercise_number=exercise_number,
                transcription_latex=transcription,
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
            return exercise_id

        add(source_a, 1, transcription="Calculează $2+3$.")
        add(source_a, 2)
        add(source_b, 1, subject=1, exercise_number=1, transcription="Subiectul I: $2+3=?$")
        add(source_c, 1, subject=1, exercise_number=1)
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


def _header(html: str) -> tuple[str | None, str | None]:
    title = re.search(r'<h1 class="sheet-title">(.*?)</h1>', html)
    subtitle = re.search(r'<p class="sheet-subtitle">(.*?)</p>', html)
    return (title.group(1) if title else None, subtitle.group(1) if subtitle else None)


def _numbers(html: str) -> list[int]:
    return [int(value) for value in re.findall(r'<span class="sheet-number">(\d+)\.</span>', html)]


def _assert_shared_header(html: str, title: str, count: int) -> None:
    assert html.count('<div class="sheet-header">') == 1
    assert html.count('class="sheet-title"') == 1
    assert html.count('class="sheet-subtitle"') == 1
    actual_title, actual_subtitle = _header(html)
    assert actual_title == title
    assert actual_subtitle == f"{count} exerciții"


def test_personalised_sheet_shared_header_and_numbering(tmp_path):
    bank = _make_bank(tmp_path)
    client = TestClient(create_app(bank))
    response = client.get("/sheets/personalised/sheet", params={"exercises": ["1", "2"]})
    assert response.status_code == 200
    _assert_shared_header(response.text, "Fișă de lucru", 2)
    assert _numbers(response.text) == [1, 2]


def test_en_sheet_shared_header_and_numbering(tmp_path):
    bank = _make_bank(tmp_path)
    client = TestClient(create_app(bank))
    response = client.get("/sheets/en", params={"subject": 1, "number": 1})
    assert response.status_code == 200
    _assert_shared_header(response.text, "Evaluare Națională — Subiectul I, exercițiul 1", 2)
    assert _numbers(response.text) == [1, 2]


def test_chat_sheet_shared_header_and_numbering(tmp_path):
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
    response = client.post(
        "/chat",
        data={"message": "două exerciții", "model": DEFAULT_MODEL},
        follow_redirects=True,
    )
    assert response.status_code == 200
    sheet_url = re.findall(r"/sheets/chat/[A-Za-z0-9_-]+", response.text)[0]
    sheet = client.get(sheet_url)
    assert sheet.status_code == 200
    _assert_shared_header(sheet.text, "Fișă de lucru", 2)
    assert _numbers(sheet.text) == [1, 2]


def test_mcp_sheet_shared_header_and_continuous_numbering_including_generated(tmp_path):
    bank = _make_bank(tmp_path)
    server = build_server(bank, base_url=BASE_URL)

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
    page = web.get(f"/sheets/mcp/{saved['sheet_id']}")
    assert page.status_code == 200
    _assert_shared_header(page.text, "Fișă de lucru", 3)
    # Bank and generated entries share one sequential 1..N numbering.
    assert _numbers(page.text) == [1, 2, 3]


def test_page_number_css_is_present_and_print_only(tmp_path):
    bank = _make_bank(tmp_path)
    client = TestClient(create_app(bank))
    html = client.get("/sheets/personalised/sheet?exercises=1").text
    page_css = re.search(r"@page\s*\{(.*?)\n    \}", html, re.DOTALL)
    assert page_css is not None
    page_block = page_css.group(1)

    # `@page` only applies to print; no screen rule renders a page number.
    assert "@bottom-center" not in html.split("@page", 1)[0]
    assert re.search(r"@page\s*\{[^}]*margin:\s*0\s+0\s+\d", html)
    assert "@bottom-center" in page_block
    assert 'content: counter(page) "/" counter(pages);' in page_block
    assert "padding-bottom" in page_block
    # Browser default headers/footers (date/time, URL, page number) are
    # explicitly suppressed in the other margin boxes.
    for box in ("@top-left", "@top-center", "@top-right", "@bottom-left", "@bottom-right"):
        assert re.search(re.escape(box) + r"\s*\{\s*content:\s*none;\s*\}", page_block)


def test_sheet_typography_css_is_present_and_scoped(tmp_path):
    bank = _make_bank(tmp_path)
    client = TestClient(create_app(bank))
    html = client.get("/sheets/personalised/sheet?exercises=1").text

    assert re.search(r"\.sheet-title\s*\{[^}]*Georgia", html)
    assert re.search(r"\.sheet-title\s*\{[^}]*font-size:\s*1\.5rem", html)
    assert re.search(r"\.sheet-title\s*\{[^}]*border-bottom", html)
    assert re.search(r"\.sheet-subtitle\s*\{", html)
    assert re.search(r"\.sheet-number\s*\{[^}]*font-weight:\s*700", html)

    # Serif statement text is scoped to the sheet content, not the app chrome.
    scoped = re.search(r"\.sheet-exercise \.transcription\s*\{([^}]*)\}", html)
    assert scoped is not None
    assert "Georgia" in scoped.group(1)
    assert "line-height" in scoped.group(1)
    bare = re.search(r"\.transcription\s*\{([^}]*)\}", html)
    assert bare is not None
    assert "Georgia" not in bare.group(1)

    # The app chrome keeps the existing system-ui stack.
    assert re.search(r"body\s*\{[^}]*font-family:\s*system-ui", html)


def test_step10_layout_guarantees_still_hold(tmp_path):
    bank = _make_bank(tmp_path)
    client = TestClient(create_app(bank))
    html = client.get("/sheets/personalised/sheet?exercises=1").text

    statement_rule = re.search(r"\.sheet-statement\s*\{([^}]*)\}", html)
    assert statement_rule is not None
    assert "page-break-inside: avoid" in statement_rule.group(1)
    assert "break-inside: avoid" in statement_rule.group(1)
    assert html.count("padding: 1rem 0 3cm") == 1
