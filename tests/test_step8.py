import asyncio
import copy
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from mcp.server.mcpserver.exceptions import ToolError

from culegere import ai, chat, core, generation
from culegere.core import ADMIN
from culegere.db import SCHEMA_VERSION, Database
from culegere.mcp import build_server
from culegere.webapp import create_app

NOW = "2026-12-24T00:00:00+00:00"
DEFAULT_MODEL = "anthropic/claude-haiku-5.5"
BASE_URL = "http://127.0.0.1:8000"


def _make_bank(tmp_path: Path) -> Path:
    bank = tmp_path / "bank"
    with Database(bank) as db:
        source_id = db.create_source(
            filename="a.pdf",
            sha256="sha-a",
            page_count=1,
            format="typed",
            original_path="originals/sha-a.pdf",
            imported_at=NOW,
        )

        def add(
            position: int,
            topics: list[str],
            transcription: str | None = None,
            choices: str | None = None,
            hidden: bool = False,
        ) -> int:
            exercise_id = db.insert_exercise(
                source_id=source_id,
                position=position,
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
            db.replace_exercise_topics(exercise_id, topics)
            if hidden:
                db.update_exercise_fields(exercise_id, {"hidden": 1, "updated_at": NOW})
            return exercise_id

        add(
            1,
            ["A1.4.a.2"],
            transcription="Calculați $1+1$.",
            choices='["a) 1", "b) 2", "c) 3"]',
        )
        add(2, ["A1.1.b.1"], transcription="Rezolvați $x+2=5$.")
        add(3, ["A1.4.a.2"], transcription="Exercițiu ascuns.", hidden=True)
        add(4, ["A1.1.b.1"])
    image_dir = bank / "images" / str(source_id)
    image_dir.mkdir(parents=True, exist_ok=True)
    for exercise_id in range(1, 5):
        (image_dir / f"ex-{exercise_id}.png").write_bytes(b"image")
    core.create_admin("admin", "password", bank)
    return bank


def _bank_snapshot(bank: Path) -> list[tuple]:
    return [
        (
            exercise["id"],
            exercise["source_id"],
            exercise["position"],
            exercise["hidden"],
            exercise["transcription_latex"],
            exercise["choices_json"],
            tuple(exercise["topic_ids"]),
            tuple(image["filename"] for image in exercise["images"]),
        )
        for exercise in core.list_exercises(ADMIN, bank, include_hidden=True)
    ]


def _image_files(bank: Path) -> list[str]:
    return sorted(
        path.relative_to(bank).as_posix() for path in (bank / "images").rglob("*") if path.is_file()
    )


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


def _export_saved_response(messages, tools, model):
    last_result = json.loads(messages[-1]["content"])
    return _tool_response(("export_sheet", {"sheet_id": last_result["sheet_id"]}))


def _result_json(result) -> dict:
    return json.loads(result.content[0].text)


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
        if not self.responses:
            raise AssertionError("No scripted response left")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        if callable(response):
            response = response(messages, tools, model)
        if isinstance(response, ai.AIResult):
            return response
        if isinstance(response, str):
            return _text_response(response)
        raise AssertionError(f"Unknown scripted response: {response!r}")


# --- core generation --------------------------------------------------------


def test_generation_reads_examples_and_never_writes_bank(tmp_path):
    bank = _make_bank(tmp_path)
    before = _bank_snapshot(bank)
    images_before = _image_files(bank)
    payload = {
        "exercises": [
            {"text_latex": "Calculați $3+4$.", "choices": ["a) 6", "b) 7"]},
            {"text_latex": "Calculați $10-3$."},
        ]
    }
    fake = FakeClient([_text_response(json.dumps(payload))])
    result = generation.generate_exercises(
        chat.READER,
        bank,
        example_ids=[1],
        count=2,
        instructions="numere mai mari",
        client=fake,
        model=DEFAULT_MODEL,
    )
    assert result == [
        {"text_latex": "Calculați $3+4$.", "choices": ["a) 6", "b) 7"]},
        {"text_latex": "Calculați $10-3$.", "choices": []},
    ]
    assert len(fake.calls) == 1
    call = fake.calls[0]
    assert call["model"] == DEFAULT_MODEL
    assert call["tools"] is None
    prompt = call["messages"][0]["content"]
    assert "Calculați $1+1$." in prompt
    assert "a) 1" in prompt
    assert "numere mai mari" in prompt
    assert "Create 2 new exercise(s)" in prompt
    assert _bank_snapshot(bank) == before
    assert _image_files(bank) == images_before
    with Database(bank) as db:
        assert db.list_ai_calls() == []
        assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


def test_generation_validates_examples_topics_and_response(tmp_path):
    bank = _make_bank(tmp_path)
    before = _bank_snapshot(bank)
    images_before = _image_files(bank)

    fake = FakeClient([])
    with pytest.raises(ValueError):
        generation.generate_exercises(chat.READER, bank, example_ids=[3], client=fake)
    with pytest.raises(ValueError):
        generation.generate_exercises(chat.READER, bank, example_ids=[999], client=fake)
    with pytest.raises(ValueError):
        generation.generate_exercises(chat.READER, bank, topic_ids=["Z99"], client=fake)
    with pytest.raises(ValueError):
        generation.generate_exercises(
            chat.READER, bank, example_ids=[1], topic_ids=["A1.4.a.2"], client=fake
        )
    with pytest.raises(ValueError):
        generation.generate_exercises(chat.READER, bank, client=fake)
    with pytest.raises(ValueError):
        generation.generate_exercises(chat.READER, bank, example_ids=[1], count=0, client=fake)
    with pytest.raises(ValueError):
        generation.generate_exercises(chat.READER, bank, example_ids=[1], count=11, client=fake)
    assert fake.calls == []

    topic_fake = FakeClient([_text_response(json.dumps({"exercises": [{"text_latex": "Tema"}]}))])
    result = generation.generate_exercises(
        chat.READER, bank, topic_ids=["A1.4.a.2"], count=1, client=topic_fake
    )
    assert result == [{"text_latex": "Tema", "choices": []}]
    topic_prompt = topic_fake.calls[0]["messages"][0]["content"]
    assert "Introducerea factorilor sub radical" in topic_prompt
    assert "Theme topics:" in topic_prompt

    image_fake = FakeClient([_text_response(json.dumps({"exercises": [{"text_latex": "Nou"}]}))])
    generation.generate_exercises(chat.READER, bank, example_ids=[4], client=image_fake)
    assert (
        "image-only exercise, no transcription available"
        in (image_fake.calls[0]["messages"][0]["content"])
    )

    with pytest.raises(ai.AIValidationError):
        generation.generate_exercises(
            chat.READER,
            bank,
            example_ids=[1],
            count=2,
            client=FakeClient(
                [_text_response(json.dumps({"exercises": [{"text_latex": "doar unul"}]}))]
            ),
        )
    with pytest.raises(ai.AIValidationError):
        ai.validate_generation({"exercises": []})
    with pytest.raises(ai.AIValidationError):
        ai.validate_generation({"exercises": [{"text_latex": ""}]})
    with pytest.raises(ai.AIValidationError):
        ai.validate_generation({"exercises": [{"text_latex": "x", "choices": "not a list"}]})
    assert _bank_snapshot(bank) == before
    assert _image_files(bank) == images_before


# --- chat tools -------------------------------------------------------------


def test_generate_exercises_tool_selection_save_and_export(tmp_path):
    bank = _make_bank(tmp_path)
    before = _bank_snapshot(bank)
    state = chat.SessionState()
    payload = {
        "exercises": [
            {"text_latex": "Nou $x$", "choices": ["a) 1", "b) 2"]},
            {"text_latex": "Nou $y$"},
        ]
    }
    fake = FakeClient([_text_response(json.dumps(payload))])
    result, ok = chat.execute_tool(
        state,
        bank,
        "generate_exercises",
        {"example_ids": [1], "count": 2, "instructions": "alt context"},
        client=fake,
        model=DEFAULT_MODEL,
    )
    assert ok
    assert state.selection == []
    assert len(state.generated) == 2
    assert state.generated[0]["generated"] is True
    assert state.generated[0]["label"] == "Exercițiul generat 1"
    assert state.generated[0]["text_latex"] == "Nou $x$"
    assert state.generated[0]["choices"] == ["a) 1", "b) 2"]
    assert state.generated[1]["label"] == "Exercițiul generat 2"
    assert result["generated"][0]["generated"] is True
    assert result["generated"][0]["transcription_preview"] == "Nou $x$"
    assert result["generated"][0]["choices"] == ["a) 1", "b) 2"]
    assert result["exercise_ids"] == []
    assert len(result["exercises"]) == 2

    saved, ok = chat.execute_tool(state, bank, "save_sheet", {})
    assert ok
    assert saved["count"] == 2
    exported, ok = chat.execute_tool(state, bank, "export_sheet", {"sheet_id": saved["sheet_id"]})
    assert ok
    assert exported["count"] == 2
    assert [entry["generated"] for entry in exported["entries"]] == [True, True]
    snapshot_entries = state.snapshots[saved["sheet_id"]].entries
    assert snapshot_entries[0]["exercise"]["generated"] is True
    assert snapshot_entries[0]["exercise"]["text_latex"] == "Nou $x$"
    assert "source" not in snapshot_entries[0]

    _, ok = chat.execute_tool(
        state, bank, "select_exercises", {"action": "add", "exercise_ids": [2]}
    )
    assert ok
    assert state.selection == [2]
    assert len(state.generated) == 2
    mixed, ok = chat.execute_tool(state, bank, "save_sheet", {})
    assert ok
    assert mixed["count"] == 3

    calls_before = len(fake.calls)
    generated_before = copy.deepcopy(state.generated)
    assert len(generated_before) == 2
    for args in [
        {"example_ids": [3]},
        {"example_ids": [999]},
        {"example_ids": [1], "topic_ids": ["A1.4.a.2"]},
        {},
        {"example_ids": [1], "count": 0},
        {"example_ids": [1], "count": 11},
        {"example_ids": [1], "bogus": True},
        {"topic_ids": ["Z99"]},
        {"example_ids": [1], "instructions": 5},
    ]:
        error_payload, ok = chat.execute_tool(
            state, bank, "generate_exercises", args, client=fake, model=DEFAULT_MODEL
        )
        assert not ok
        assert "error" in error_payload
        assert state.generated == generated_before
    assert len(fake.calls) == calls_before

    no_client, ok = chat.execute_tool(state, bank, "generate_exercises", {"example_ids": [1]})
    assert not ok
    assert "client AI" in no_client["error"]

    _, ok = chat.execute_tool(
        state, bank, "select_exercises", {"action": "set", "exercise_ids": [1]}
    )
    assert ok
    assert state.selection == [1]
    assert state.generated == []
    assert _bank_snapshot(bank) == before


def test_add_generated_exercises_tool_validation(tmp_path):
    bank = _make_bank(tmp_path)
    before = _bank_snapshot(bank)
    state = chat.SessionState()
    payload, ok = chat.execute_tool(
        state,
        bank,
        "add_generated_exercises",
        {"exercises": [{"text_latex": "Scris $2+2$", "choices": ["a) 3", "b) 4"]}]},
    )
    assert ok
    assert len(state.generated) == 1
    assert state.generated[0]["text_latex"] == "Scris $2+2$"
    assert payload["generated"][0]["generated"] is True

    before_generated = copy.deepcopy(state.generated)
    for args in [
        {},
        {"exercises": []},
        {"exercises": "bad"},
        {"exercises": ["bad"]},
        {"exercises": [{"choices": ["a) 1"]}]},
        {"exercises": [{"text_latex": ""}]},
        {"exercises": [{"text_latex": "x", "choices": [1]}]},
        {"exercises": [{"text_latex": "x", "bogus": True}]},
        {"exercises": [{"text_latex": "ok"}, {"text_latex": ""}]},
    ]:
        error_payload, ok = chat.execute_tool(state, bank, "add_generated_exercises", args)
        assert not ok
        assert "error" in error_payload
        assert state.generated == before_generated
    assert _bank_snapshot(bank) == before


def test_chat_and_mcp_tool_surfaces(tmp_path):
    chat_names = [item["function"]["name"] for item in chat.tool_definitions()]
    assert chat_names == [
        "search_exercises",
        "select_exercises",
        "save_sheet",
        "export_sheet",
        "export_answer_key",
        "generate_exercises",
    ]
    mcp_names = [item["function"]["name"] for item in chat.mcp_tool_definitions()]
    assert mcp_names == [
        "search_exercises",
        "select_exercises",
        "save_sheet",
        "export_sheet",
        "export_answer_key",
        "add_generated_exercises",
    ]
    assert "generate_exercises" not in mcp_names

    bank = _make_bank(tmp_path)
    server = build_server(bank, base_url=BASE_URL)

    async def _list():
        return await server.list_tools()

    tools = asyncio.run(_list())
    assert [tool.name for tool in tools] == mcp_names

    state = chat.SessionState()
    add_args = {"exercises": [{"text_latex": "x"}]}
    payload, ok = chat.execute_tool(
        state, bank, "add_generated_exercises", add_args, allowed_names=chat.TOOL_NAMES
    )
    assert not ok
    assert "necunoscut" in payload["error"]
    payload, ok = chat.execute_tool(
        state,
        bank,
        "generate_exercises",
        {"example_ids": [1]},
        allowed_names=chat.MCP_TOOL_NAMES,
    )
    assert not ok
    assert "necunoscut" in payload["error"]


def test_generation_calls_count_toward_tool_round_cap(tmp_path):
    bank = _make_bank(tmp_path)
    fake = FakeClient(
        [
            _tool_response(("generate_exercises", {"example_ids": [1], "count": 1})),
            _text_response(json.dumps({"exercises": [{"text_latex": "Nou"}]})),
        ]
    )
    session = chat.ChatSession()
    reply = chat.run_chat_turn(bank, session, "generează", DEFAULT_MODEL, fake, max_tool_rounds=2)
    assert len(fake.calls) == 2
    assert "limita de pași" in reply.message
    assert session.state.generated == []


# --- web chat and rendering -------------------------------------------------


def test_chat_generation_flow_prints_generated_sheet(tmp_path, login):
    bank = _make_bank(tmp_path)
    before = _bank_snapshot(bank)
    images_before = _image_files(bank)
    generated_payload = {
        "exercises": [
            {
                "text_latex": "Calculează $7+5$.",
                "choices": ["a) 11", "b) 12", "c) 13"],
            },
            {"text_latex": "Rezolvă $2x=10$."},
        ]
    }
    fake = FakeClient(
        [
            _tool_response(
                (
                    "generate_exercises",
                    {"example_ids": [1], "count": 2, "instructions": "alt context"},
                )
            ),
            _text_response(json.dumps(generated_payload)),
            _tool_response(("save_sheet", {})),
            _export_saved_response,
            _text_response("Am creat fișa cu 2 exerciții generate."),
        ]
    )
    client = TestClient(create_app(bank, chat_client=fake))
    login(client)
    response = client.post(
        "/chat",
        data={
            "message": "fă 2 exerciții noi ca exercițiul 1",
            "model": DEFAULT_MODEL,
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    text = response.text
    assert "Am creat fișa cu 2 exerciții generate." in text
    assert text.count('<div class="sheet-exercise">') == 2
    assert "Calculează $7+5$." in text
    assert "a) 11" in text
    assert "Rezolvă $2x=10$." in text
    assert "Sursa:" not in text
    assert "Deschide exercițiul" not in text
    assert text.count('<ul class="choices">') == 1

    sheet_url = re.findall(r"/sheets/chat/[A-Za-z0-9_-]+", text)[0]
    sheet_page = client.get(sheet_url)
    assert sheet_page.status_code == 200
    sheet_text = sheet_page.text
    assert sheet_text.count('<div class="sheet-exercise">') == 2
    assert "Calculează $7+5$." in sheet_text
    assert "a) 11" in sheet_text
    assert "Rezolvă $2x=10$." in sheet_text
    assert "Sursa:" not in sheet_text
    assert "Deschide exercițiul" not in sheet_text
    assert sheet_text.count('<ul class="choices">') == 1
    assert "/static/katex/katex.min.js" in sheet_text
    assert "renderMathInElement" in sheet_text
    assert "Tipărește" in sheet_text
    assert "window.print()" in sheet_text
    assert "@media print" in sheet_text
    assert "page-break-inside: avoid" in sheet_text
    assert "images/" not in sheet_text

    assert [tool["function"]["name"] for tool in fake.calls[0]["tools"]] == [
        "search_exercises",
        "select_exercises",
        "save_sheet",
        "export_sheet",
        "export_answer_key",
        "generate_exercises",
    ]
    system_prompt = fake.calls[0]["messages"][0]["content"]
    assert "generate_exercises" in system_prompt
    assert "nu sunt salvate niciodată în bancă" in system_prompt
    assert "refuză politicos" in system_prompt
    assert fake.calls[1]["model"] == DEFAULT_MODEL
    assert fake.calls[1]["tools"] is None

    assert _bank_snapshot(bank) == before
    assert _image_files(bank) == images_before
    with Database(bank) as db:
        assert db.list_ai_calls() == []
        assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


def test_generated_plain_text_breaks_render_without_breaking_math(tmp_path, live_base_url, login):
    text = (
        "Maria are $\\frac{1}{4}$ din rest.\\\\ a) Câte pagini?\\\\ b) Altele? "
        "$\\begin{cases}1\\\\2\\end{cases}$"
    )
    formatted = chat.format_generated_text(text)
    assert "rest.\na) Câte pagini?\nb) Altele?" in formatted
    assert "$\\begin{cases}1\\\\2\\end{cases}$" in formatted
    assert "\\\\ a)" not in formatted

    bank = _make_bank(tmp_path)
    server = build_server(bank, base_url=live_base_url)

    async def _scenario():
        await server.call_tool("add_generated_exercises", {"exercises": [{"text_latex": text}]})
        return _result_json(await server.call_tool("save_sheet", {}))

    saved = asyncio.run(_scenario())
    web = TestClient(create_app(bank))
    login(web)
    page = web.get(f"/sheets/mcp/{saved['sheet_id']}")
    assert page.status_code == 200
    html = page.text
    assert "rest.\na) Câte pagini?\nb) Altele?" in html
    assert "$\\begin{cases}1\\\\2\\end{cases}$" in html


def test_mcp_add_generated_exercises_renders_without_bank_write(tmp_path, live_base_url, login):
    bank = _make_bank(tmp_path)
    before = _bank_snapshot(bank)
    images_before = _image_files(bank)
    server = build_server(bank, base_url=live_base_url)

    async def _scenario():
        with pytest.raises(ToolError):
            await server.call_tool("add_generated_exercises", {"exercises": []})
        with pytest.raises(ToolError):
            await server.call_tool(
                "add_generated_exercises",
                {"exercises": [{"text_latex": "ok"}, {"text_latex": ""}]},
            )
        added = _result_json(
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
        )
        saved = _result_json(await server.call_tool("save_sheet", {}))
        exported = _result_json(
            await server.call_tool("export_sheet", {"sheet_id": saved["sheet_id"]})
        )
        return added, saved, exported

    added, saved, exported = asyncio.run(_scenario())
    assert added["generated"][0]["generated"] is True
    assert saved["count"] == 1
    assert exported["count"] == 1
    assert exported["entries"][0]["generated"] is True
    assert exported["entries"][0]["label"] == "Exercițiul generat 1"

    sheet_file = bank / "mcp_sheets" / f"{saved['sheet_id']}.json"
    stored = json.loads(sheet_file.read_text(encoding="utf-8"))
    assert stored[0]["exercise"]["generated"] is True
    assert stored[0]["exercise"]["text_latex"] == "Calculează $8-3$."
    assert "source" not in stored[0]

    web = TestClient(create_app(bank))
    login(web)
    page = web.get(f"/sheets/mcp/{saved['sheet_id']}")
    assert page.status_code == 200
    text = page.text
    assert "Calculează $8-3$." in text
    assert "a) 4" in text
    assert "b) 5" in text
    assert "Sursa:" not in text
    assert "Deschide exercițiul" not in text
    assert "<img" not in text
    assert "Tipărește" in text
    assert "window.print()" in text
    assert "@media print" in text
    assert "page-break-inside: avoid" in text
    assert _bank_snapshot(bank) == before
    assert _image_files(bank) == images_before
