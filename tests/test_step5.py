import copy
import io
import json
import re
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from culegere import ai, chat, core
from culegere.core import ADMIN
from culegere.db import SCHEMA_VERSION, Database
from culegere.webapp import create_app

NOW = "2026-12-24T00:00:00+00:00"
DEFAULT_MODEL = "anthropic/claude-haiku-5.5"
OTHER_MODEL = "google/gemini-3.6-flash"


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
            filename="manual.pdf",
            sha256="sha-b",
            page_count=1,
            format="manual",
            original_path="originals/sha-b.pdf",
            imported_at=NOW,
        )

        def add(
            source_id: int,
            position: int,
            topics: list[str],
            hidden: bool = False,
            section_label: str | None = None,
            number_label: str | None = None,
        ) -> int:
            exercise_id = db.insert_exercise(
                source_id=source_id,
                position=position,
                section_label=section_label,
                number_label=number_label,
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

        for position, topics in [
            (1, ["A1.1.b.1"]),
            (2, ["A1.4.a.2"]),
            (3, ["A1.1.b.1", "A1.4.a.2"]),
            (4, ["A1.4.a.2"]),
            (5, ["A1.4.a.1"]),
            (6, ["A1.4.a.2"]),
        ]:
            add(source_a, position, topics, hidden=position == 4)
        for position in range(1, 9):
            add(
                source_b,
                position,
                ["A1.4.a.2"],
                section_label="1.1 Probleme propuse",
                number_label=str(position),
            )

    for source_id, exercise_ids in [(1, range(1, 7)), (2, range(7, 15))]:
        image_dir = bank / "images" / str(source_id)
        image_dir.mkdir(parents=True, exist_ok=True)
        for exercise_id in exercise_ids:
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
            tuple(exercise["topic_ids"]),
            tuple(image["filename"] for image in exercise["images"]),
        )
        for exercise in core.list_exercises(ADMIN, bank, include_hidden=True)
    ]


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


class FakeChatClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls: list[dict] = []

    def chat(self, messages, tools, model=None):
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


# --- core search ------------------------------------------------------------


def test_core_search_sheet_exercises_filters(tmp_path):
    bank = _make_bank(tmp_path)
    all_visible = core.search_sheet_exercises(ADMIN, bank)
    assert [exercise["id"] for exercise in all_visible] == [
        1,
        2,
        3,
        5,
        6,
        7,
        8,
        9,
        10,
        11,
        12,
        13,
        14,
    ]
    both_topics = core.search_sheet_exercises(ADMIN, bank, ["A1.1.b.1", "A1.4.a.2"])
    assert [exercise["id"] for exercise in both_topics] == [1, 2, 3, 6, 7, 8, 9, 10, 11, 12, 13, 14]
    grade_7 = core.search_sheet_exercises(ADMIN, bank, ["A1.4.a.2"], grade=7)
    assert [exercise["id"] for exercise in grade_7] == [2, 3, 6, 7, 8, 9, 10, 11, 12, 13, 14]
    manual_only = core.search_sheet_exercises(ADMIN, bank, ["A1.4.a.2"], source_format="manual")
    assert [exercise["id"] for exercise in manual_only] == [7, 8, 9, 10, 11, 12, 13, 14]
    with_hidden = core.search_sheet_exercises(ADMIN, bank, include_hidden=True)
    assert 4 in [exercise["id"] for exercise in with_hidden]
    with pytest.raises(ValueError):
        core.search_sheet_exercises(ADMIN, bank, ["Z99"])
    with pytest.raises(ValueError):
        core.search_sheet_exercises(ADMIN, bank, grade=4)
    with pytest.raises(ValueError):
        core.search_sheet_exercises(ADMIN, bank, source_format="unknown")


# --- model list, separate key and AI client ---------------------------------


def test_chat_model_allowlist(monkeypatch):
    assert chat.get_chat_models() == [
        "anthropic/claude-haiku-5.5",
        "anthropic/claude-sonnet-5.5",
        "google/gemini-3.6-flash",
        "google/gemini-3.1-flash-lite",
        "openai/gpt-5.4-mini",
        "deepseek/deepseek-v4.1-flash",
    ]
    assert "anthropic/claude-opus-5.5" not in chat.DEFAULT_CHAT_MODELS
    assert chat.get_chat_models("anthropic/claude-haiku-5.5") == ["anthropic/claude-haiku-5.5"]
    assert chat.get_chat_models(" a/b , c/d, a/b ") == ["a/b", "c/d"]
    with pytest.raises(ValueError):
        chat.get_chat_models("not-a-model")
    with pytest.raises(ValueError):
        chat.get_chat_models(",")
    monkeypatch.setenv("CULEGERE_CHAT_MODELS", "anthropic/claude-haiku-5.5")
    assert chat.get_chat_models() == ["anthropic/claude-haiku-5.5"]


def test_chat_api_key_is_separate(monkeypatch, tmp_path):
    monkeypatch.delenv("CULEGERE_CHAT_API_KEY", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "shared-key")
    (tmp_path / "openrouter_api_key.txt").write_text("shared-file", encoding="utf-8")
    assert ai.get_chat_api_key(secrets_dir=tmp_path) is None
    (tmp_path / "chat_openrouter_api_key.txt").write_text("chat-file", encoding="utf-8")
    assert ai.get_chat_api_key(secrets_dir=tmp_path) == "chat-file"
    monkeypatch.setenv("CULEGERE_CHAT_API_KEY", "chat-env")
    assert ai.get_chat_api_key(secrets_dir=tmp_path) == "chat-env"


class _FakeHTTPResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def test_openrouter_chat_parses_tool_calls(monkeypatch):
    captured = {}

    def fake_urlopen(request, timeout=0):
        captured["payload"] = json.loads(request.data.decode("utf-8"))
        payload = {
            "choices": [
                {
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call-1",
                                "function": {
                                    "name": "search_exercises",
                                    "arguments": '{"topic_ids": ["A1.4.a.2"]}',
                                },
                            }
                        ],
                    }
                }
            ],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        }
        return _FakeHTTPResponse(json.dumps(payload).encode("utf-8"))

    monkeypatch.setattr(ai.urllib.request, "urlopen", fake_urlopen)
    client = ai.OpenRouterClient(api_key="test", model="anthropic/claude-sonnet-5.5")
    result = client.chat(
        [{"role": "user", "content": "salut"}],
        tools=chat.tool_definitions(),
        model="google/gemini-3.6-flash",
    )
    assert captured["payload"]["model"] == "google/gemini-3.6-flash"
    assert captured["payload"]["tools"][0]["function"]["name"] == "search_exercises"
    assert result.content == ""
    assert len(result.tool_calls) == 1
    assert result.tool_calls[0].name == "search_exercises"
    assert result.tool_calls[0].arguments == '{"topic_ids": ["A1.4.a.2"]}'


def test_openrouter_chat_rejects_malformed_provider_responses(monkeypatch):
    client = ai.OpenRouterClient(api_key="test", model="anthropic/claude-haiku-5.5")

    def invalid_utf8(request, timeout=0):
        return _FakeHTTPResponse(b"\xff")

    monkeypatch.setattr(ai.urllib.request, "urlopen", invalid_utf8)
    with pytest.raises(ai.AIResponseError):
        client.chat([{"role": "user", "content": "salut"}])

    def non_object(request, timeout=0):
        return _FakeHTTPResponse(json.dumps([]).encode("utf-8"))

    monkeypatch.setattr(ai.urllib.request, "urlopen", non_object)
    with pytest.raises(ai.AIResponseError):
        client.chat([{"role": "user", "content": "salut"}])

    def bad_usage(request, timeout=0):
        payload = {"choices": [{"message": {"content": "ok"}}], "usage": "bad"}
        return _FakeHTTPResponse(json.dumps(payload).encode("utf-8"))

    monkeypatch.setattr(ai.urllib.request, "urlopen", bad_usage)
    with pytest.raises(ai.AIResponseError):
        client.chat([{"role": "user", "content": "salut"}])


# --- tools ------------------------------------------------------------------


def test_tool_search_and_select_validation(tmp_path):
    bank = _make_bank(tmp_path)
    state = chat.SessionState()
    payload, ok = chat.execute_tool(
        state,
        bank,
        "search_exercises",
        json.dumps({"topic_ids": ["A1.4.a.2"], "grade": 7, "limit": 5}),
    )
    assert ok
    assert payload["total"] == 11
    assert len(payload["exercises"]) == 5
    assert all(item["id"] != 4 for item in payload["exercises"])
    assert payload["exercises"][0]["url"] == "/sources/1/exercises/2"

    payload, ok = chat.execute_tool(
        state, bank, "search_exercises", json.dumps({"topic_ids": ["Z99"]})
    )
    assert not ok
    assert "Z99" in payload["error"]

    payload, ok = chat.execute_tool(
        state,
        bank,
        "select_exercises",
        json.dumps({"action": "set", "exercise_ids": [6, 2, 3]}),
    )
    assert ok
    assert state.selection == [2, 3, 6]
    assert payload["exercise_ids"] == [2, 3, 6]

    before = list(state.selection)
    payload, ok = chat.execute_tool(
        state,
        bank,
        "select_exercises",
        json.dumps({"action": "add", "exercise_ids": [4, 7]}),
    )
    assert not ok
    assert state.selection == before

    payload, ok = chat.execute_tool(
        state, bank, "select_exercises", json.dumps({"action": "add", "exercise_ids": [7, 8]})
    )
    assert ok
    assert state.selection == [2, 3, 6, 7, 8]

    payload, ok = chat.execute_tool(
        state, bank, "select_exercises", json.dumps({"action": "remove", "exercise_ids": [3]})
    )
    assert ok
    assert state.selection == [2, 6, 7, 8]

    payload, ok = chat.execute_tool(
        state,
        bank,
        "select_exercises",
        json.dumps({"action": "swap", "remove_id": 2, "add_id": 9}),
    )
    assert ok
    assert state.selection == [6, 7, 8, 9]

    before = list(state.selection)
    payload, ok = chat.execute_tool(
        state,
        bank,
        "select_exercises",
        json.dumps({"action": "swap", "remove_id": 2, "add_id": 10}),
    )
    assert not ok
    assert state.selection == before

    payload, ok = chat.execute_tool(
        state, bank, "select_exercises", json.dumps({"action": "remove", "exercise_ids": [4]})
    )
    assert not ok
    assert "ascuns" in payload["error"]
    assert state.selection == before
    payload, ok = chat.execute_tool(
        state, bank, "select_exercises", json.dumps({"action": "remove", "exercise_ids": [999]})
    )
    assert not ok
    assert state.selection == before

    payload, ok = chat.execute_tool(
        state,
        bank,
        "select_exercises",
        json.dumps({"action": "add", "exercise_ids": [10], "remove_id": 6}),
    )
    assert not ok
    assert state.selection == before
    payload, ok = chat.execute_tool(
        state,
        bank,
        "select_exercises",
        json.dumps({"action": "swap", "exercise_ids": [10], "remove_id": 6, "add_id": 10}),
    )
    assert not ok
    assert state.selection == before


def test_tool_save_export_snapshots(tmp_path):
    bank = _make_bank(tmp_path)
    state = chat.SessionState()
    payload, ok = chat.execute_tool(state, bank, "save_sheet", "{}")
    assert not ok
    assert "selectate" in payload["error"]

    _, ok = chat.execute_tool(
        state,
        bank,
        "select_exercises",
        json.dumps({"action": "set", "exercise_ids": [2, 3]}),
    )
    assert ok
    payload, ok = chat.execute_tool(state, bank, "save_sheet", "{}")
    assert ok
    first_id = payload["sheet_id"]
    assert payload["count"] == 2
    assert payload["url"] == f"/sheets/chat/{first_id}"
    assert state.current_sheet_id is None

    payload, ok = chat.execute_tool(
        state, bank, "export_sheet", json.dumps({"sheet_id": "missing"})
    )
    assert not ok
    payload, ok = chat.execute_tool(state, bank, "export_sheet", json.dumps({"sheet_id": first_id}))
    assert ok
    assert state.current_sheet_id == first_id
    assert [entry["id"] for entry in payload["entries"]] == [2, 3]

    _, ok = chat.execute_tool(
        state,
        bank,
        "select_exercises",
        json.dumps({"action": "set", "exercise_ids": [6, 7]}),
    )
    assert ok
    payload, ok = chat.execute_tool(state, bank, "save_sheet", "{}")
    assert ok
    second_id = payload["sheet_id"]
    assert second_id != first_id
    assert len(state.snapshots[first_id].entries) == 2
    assert [entry["exercise"]["id"] for entry in state.snapshots[first_id].entries] == [2, 3]
    assert [entry["exercise"]["id"] for entry in state.snapshots[second_id].entries] == [6, 7]

    core.hide_exercise(ADMIN, bank, 2, True)
    assert [entry["exercise"]["id"] for entry in state.snapshots[first_id].entries] == [2, 3]
    payload, ok = chat.execute_tool(
        state,
        bank,
        "select_exercises",
        json.dumps({"action": "set", "exercise_ids": [2, 3]}),
    )
    assert not ok
    assert "ascuns" in payload["error"]
    hidden_state = chat.SessionState(selection=[2, 3])
    payload, ok = chat.execute_tool(hidden_state, bank, "save_sheet", "{}")
    assert not ok
    assert "ascuns" in payload["error"]


def test_tool_rejects_unknown_and_malformed_calls(tmp_path):
    bank = _make_bank(tmp_path)
    state = chat.SessionState()
    before = _bank_snapshot(bank)
    for name, arguments in [
        ("edit_exercise", {"exercise_id": 1}),
        ("delete_exercise", {"exercise_id": 1}),
        ("hide_exercise", {"exercise_id": 1, "hidden": True}),
        ("search_exercises", "{bad json"),
    ]:
        payload, ok = chat.execute_tool(state, bank, name, arguments)
        assert not ok
        assert "error" in payload
    assert _bank_snapshot(bank) == before
    assert state.selection == []


# --- web chat ---------------------------------------------------------------


def test_chat_default_selector_lists_six_models(tmp_path, monkeypatch, login):
    bank = _make_bank(tmp_path)
    monkeypatch.delenv("CULEGERE_CHAT_MODELS", raising=False)
    fake = FakeChatClient([])
    client = TestClient(create_app(bank, chat_client=fake))
    login(client)
    response = client.get("/")
    assert response.status_code == 200
    assert response.text.count('<option value="') == 6
    for model in chat.DEFAULT_CHAT_MODELS:
        assert f'value="{model}"' in response.text
    assert "opus" not in response.text.lower()


def test_chat_home_has_model_selector_and_allowed_tools(tmp_path, monkeypatch, login):
    bank = _make_bank(tmp_path)
    monkeypatch.setenv("CULEGERE_CHAT_MODELS", DEFAULT_MODEL)
    fake = FakeChatClient([_text_response("Bună!")])
    client = TestClient(create_app(bank, chat_client=fake))
    login(client)
    response = client.get("/")
    assert response.status_code == 200
    text = response.text
    assert "Asistent Culegere" in text
    assert 'name="model"' in text
    assert f'value="{DEFAULT_MODEL}"' in text
    assert "Conversație nouă" in text
    assert "Trimite" in text
    assert 'id="chat-submit"' in text
    assert 'id="chat-progress"' in text
    assert 'id="chat-progress" role="status" aria-live="polite" hidden' in text
    assert "Se așteaptă răspunsul... poate dura câteva secunde." in text
    assert "submitButton.disabled = true" in text
    assert "progress.hidden = false" in text
    assert "opus" not in text.lower()
    assert 'href="/sources"' in text
    assert 'href="/sheets/personalised"' in text

    response = client.post(
        "/chat",
        data={"message": "ce faci?", "model": DEFAULT_MODEL},
        follow_redirects=False,
    )
    assert response.status_code == 303
    page = client.get("/")
    assert "Bună!" in page.text
    assert f"Asistent · {DEFAULT_MODEL}" in page.text
    assert fake.calls[0]["model"] == DEFAULT_MODEL
    assert [tool["function"]["name"] for tool in fake.calls[0]["tools"]] == [
        "search_exercises",
        "select_exercises",
        "save_sheet",
        "export_sheet",
        "export_answer_key",
        "generate_exercises",
    ]
    system_prompt = fake.calls[0]["messages"][0]["content"]
    assert "refuză politicos" in system_prompt
    assert "search_exercises" in system_prompt
    assert "Nu inventa informații despre sursă, an, tipul examenului sau dificultate." in (
        system_prompt
    )
    assert "nu adăuga mențiuni sau avertismente necerute" in system_prompt
    assert "Alege exercițiile doar dintre cele returnate de search_exercises" in system_prompt
    assert "Nu afișa niciodată ID-uri interne de exerciții sau de teme" in system_prompt
    assert "link Markdown" in system_prompt
    assert "Markdown simplu" in system_prompt
    assert "[Deschide fișa](/sheets/chat/...)" in system_prompt
    assert "/sources/1/exercises/10" in system_prompt


def test_render_message_content_supports_safe_markdown():
    rendered = chat.render_message_content(
        "**Bold**\n\n1. Unu\n2. Doi\n\n- A\n- B\n\n<script>alert(1)</script>\n"
        "[Exercițiu](/sources/1/exercises/2)"
    )
    assert "<strong>Bold</strong>" in rendered
    assert "<ol><li>Unu</li><li>Doi</li></ol>" in rendered
    assert "<ul><li>A</li><li>B</li></ul>" in rendered
    assert "<script>" not in rendered
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in rendered
    assert (
        '<a href="/sources/1/exercises/2" target="_blank" rel="noopener noreferrer">Exercițiu</a>'
    ) in rendered
    sheet_link = chat.render_message_content("[Deschide fișa](/sheets/chat/abc_123)")
    assert (
        '<a href="/sheets/chat/abc_123" target="_blank" rel="noopener noreferrer">Deschide fișa</a>'
    ) in sheet_link
    raw_sheet_link = chat.render_message_content("[/sheets/chat/abc_123](/sheets/chat/abc_123)")
    assert ">Deschide fișa</a>" in raw_sheet_link
    assert "](/sheets/chat/abc_123)" not in raw_sheet_link
    bad_link = chat.render_message_content("[x](/sheets/chat/bad%3Cscript%3E)")
    assert "<a " not in bad_link


def test_chat_renders_exercise_links_in_reply(tmp_path, login):
    bank = _make_bank(tmp_path)
    reply = (
        "Am găsit exerciții: "
        "[Constanța, aprilie 2024, Subiectul II, ex. 4](/sources/1/exercises/10) "
        "și [alt link](https://example.com/not-allowed)."
    )
    fake = FakeChatClient([_text_response(reply)])
    client = TestClient(create_app(bank, chat_client=fake))
    login(client)
    client.post(
        "/chat",
        data={"message": "arată-mi exerciții", "model": DEFAULT_MODEL},
        follow_redirects=True,
    )
    text = client.get("/").text
    assert (
        '<a href="/sources/1/exercises/10" target="_blank" rel="noopener noreferrer">'
        "Constanța, aprilie 2024, Subiectul II, ex. 4</a>"
    ) in text
    assert "](/sources/1/exercises/10)" not in text
    assert 'href="https://example.com/not-allowed"' not in text


def test_chat_rejects_tampered_model(tmp_path, login):
    bank = _make_bank(tmp_path)
    fake = FakeChatClient([])
    client = TestClient(create_app(bank, chat_client=fake))
    login(client)
    client.get("/")
    response = client.post("/chat", data={"message": "vreau o fișă", "model": "evil/model"})
    assert response.status_code == 400
    assert "Modelul selectat nu este disponibil." in response.text
    assert fake.calls == []


def test_chat_missing_separate_key_shows_message(tmp_path, monkeypatch, login):
    bank = _make_bank(tmp_path)
    monkeypatch.setattr(ai, "get_chat_api_key", lambda *args, **kwargs: None)
    monkeypatch.setenv("OPENROUTER_API_KEY", "shared-key-must-not-be-used")
    client = TestClient(create_app(bank))
    login(client)
    page = client.get("/")
    assert page.status_code == 200
    response = client.post(
        "/chat", data={"message": "vreau o fișă", "model": DEFAULT_MODEL}, follow_redirects=True
    )
    assert response.status_code == 200
    assert "lipsește cheia API separată pentru chat" in response.text
    assert "shared-key-must-not-be-used" not in response.text


def test_chat_uses_separate_key_for_openrouter(tmp_path, monkeypatch, login):
    bank = _make_bank(tmp_path)
    captured = {}

    class CapturingClient:
        def __init__(self, api_key=None, model=None):
            captured["api_key"] = api_key
            captured["model"] = model

        def chat(self, messages, tools, model=None):
            captured["call_model"] = model
            return _text_response("Salut!")

    monkeypatch.setattr(ai, "get_chat_api_key", lambda: "chat-secret-key")
    monkeypatch.setattr(ai, "OpenRouterClient", CapturingClient)
    client = TestClient(create_app(bank))
    login(client)
    client.get("/")
    response = client.post(
        "/chat",
        data={"message": "salut", "model": DEFAULT_MODEL},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "Salut!" in response.text
    assert captured == {
        "api_key": "chat-secret-key",
        "model": DEFAULT_MODEL,
        "call_model": DEFAULT_MODEL,
    }
    assert "chat-secret-key" not in response.text


def test_chat_creates_sheet_and_shows_print_page(tmp_path, login):
    bank = _make_bank(tmp_path)
    selected_ids = [2, 3, 6, 7, 8, 9, 10, 11, 12, 13]
    fake = FakeChatClient(
        [
            _tool_response(
                ("search_exercises", {"topic_ids": ["A1.4.a.2"], "grade": 7, "limit": 20})
            ),
            _tool_response(("select_exercises", {"action": "set", "exercise_ids": selected_ids})),
            _tool_response(("save_sheet", {})),
            _export_saved_response,
            _text_response("Am creat fișa cu 10 exerciții."),
        ]
    )
    before = _bank_snapshot(bank)
    client = TestClient(create_app(bank, chat_client=fake))
    login(client)
    response = client.post(
        "/chat",
        data={
            "message": "10 exerciții cu fracții și ecuații pentru clasa a VII-a",
            "model": DEFAULT_MODEL,
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    text = response.text
    assert "Am creat fișa cu 10 exerciții." in text
    assert text.count('<div class="sheet-exercise">') == 10
    assert "Tipărește" in text
    assert "Deschide fișa" in text
    assert "manual.pdf · 1.1 Probleme propuse" in text
    assert 'href="/sources/1/exercises/2" target="_blank" rel="noopener noreferrer"' in text
    assert 'href="/sources/2/exercises/13" target="_blank" rel="noopener noreferrer"' in text
    assert "Deschide exercițiul" in text
    assert f'<option value="{DEFAULT_MODEL}" selected>' in text
    assert _bank_snapshot(bank) == before

    sheet_url = re.findall(r"/sheets/chat/[A-Za-z0-9_-]+", text)[0]
    sheet_page = client.get(sheet_url)
    assert sheet_page.status_code == 200
    sheet_text = sheet_page.text
    assert sheet_text.count('<div class="sheet-exercise">') == 10
    assert "Tipărește" in sheet_text
    assert "window.print()" in sheet_text
    assert "@media print" in sheet_text
    assert "page-break-inside: avoid" in sheet_text
    assert "images/2/ex-13.png" in sheet_text
    assert "images/2/ex-14.png" not in sheet_text
    assert "images/1/ex-4.png" not in sheet_text
    assert "manual.pdf · 1.1 Probleme propuse" in sheet_text
    assert 'href="/sources/1/exercises/2"' in sheet_text
    assert 'href="/sources/2/exercises/13"' in sheet_text
    assert client.get("/sources/1/exercises/2").status_code == 200
    with Database(bank) as db:
        assert db.list_ai_calls() == []
        assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    assert fake.calls[0]["model"] == DEFAULT_MODEL
    system_prompt = fake.calls[0]["messages"][0]["content"]
    assert "Reuniunea și intersecția mulțimilor finite" in system_prompt
    assert "A1.4.a.2" in system_prompt


def test_chat_follow_up_switches_model_and_keeps_snapshots(tmp_path, login):
    bank = _make_bank(tmp_path)
    fake = FakeChatClient(
        [
            _tool_response(
                ("search_exercises", {"topic_ids": ["A1.4.a.2"], "grade": 7, "limit": 20})
            ),
            _tool_response(("select_exercises", {"action": "set", "exercise_ids": [2, 3]})),
            _tool_response(("save_sheet", {})),
            _export_saved_response,
            _text_response("Fișa are 2 exerciții."),
            _tool_response(("select_exercises", {"action": "add", "exercise_ids": [14]})),
            _tool_response(("save_sheet", {})),
            _export_saved_response,
            _text_response("Am adăugat încă un exercițiu."),
        ]
    )
    app = create_app(bank, chat_client=fake)
    client = TestClient(app)
    login(client)
    client.post(
        "/chat",
        data={"message": "două exerciții", "model": DEFAULT_MODEL},
        follow_redirects=True,
    )
    first_page = client.get("/")
    assert first_page.text.count('<div class="sheet-exercise">') == 2
    first_urls = re.findall(r"/sheets/chat/[A-Za-z0-9_-]+", first_page.text)
    first_url = first_urls[0]
    first_sheet = client.get(first_url)
    assert first_sheet.status_code == 200
    assert first_sheet.text.count('<div class="sheet-exercise">') == 2

    client.post(
        "/chat",
        data={"message": "mai adaugă unul", "model": OTHER_MODEL},
        follow_redirects=True,
    )
    second_page = client.get("/")
    assert "Am adăugat încă un exercițiu." in second_page.text
    assert fake.calls[-1]["model"] == OTHER_MODEL
    assert f'<option value="{OTHER_MODEL}" selected>' in second_page.text
    # Both the old card (2) and the current card (3) are in the conversation.
    assert second_page.text.count('<div class="sheet-exercise">') == 5
    assert "current-sheet" in second_page.text
    urls = re.findall(r"/sheets/chat/[A-Za-z0-9_-]+", second_page.text)
    assert first_url in urls
    second_url = next(url for url in urls if url != first_url)
    # The earlier snapshot kept its two exercises.
    old_sheet = client.get(first_url)
    assert old_sheet.status_code == 200
    assert old_sheet.text.count('<div class="sheet-exercise">') == 2
    # The new snapshot has three and includes exercise 14.
    new_sheet = client.get(second_url)
    assert new_sheet.status_code == 200
    assert new_sheet.text.count('<div class="sheet-exercise">') == 3
    assert "images/2/ex-14.png" in new_sheet.text

    other_client = TestClient(app)
    login(other_client)
    assert other_client.get(first_url).status_code == 404
    assert other_client.get(second_url).status_code == 404

    reset = client.post("/chat/reset", follow_redirects=True)
    assert reset.status_code == 200
    assert "Începe o conversație" in reset.text
    assert client.get(first_url).status_code == 404


def test_chat_refusal_and_forbidden_tools_do_not_change_bank(tmp_path, login):
    bank = _make_bank(tmp_path)
    before = _bank_snapshot(bank)
    fake = FakeChatClient(
        [
            _text_response("Îmi pare rău, pot ajuta doar cu fișe din banca de exerciții."),
            _tool_response(
                ("edit_exercise", {"exercise_id": 1}),
                ("delete_exercise", {"exercise_id": 1}),
                ("hide_exercise", {"exercise_id": 1, "hidden": True}),
            ),
            _text_response("Nu pot modifica banca."),
        ]
    )
    client = TestClient(create_app(bank, chat_client=fake))
    login(client)
    client.post(
        "/chat",
        data={"message": "rezolvă ecuația 2x+3=7", "model": DEFAULT_MODEL},
        follow_redirects=True,
    )
    page = client.get("/")
    assert "pot ajuta doar cu fișe" in page.text

    client.post(
        "/chat",
        data={"message": "șterge exercițiul 1", "model": DEFAULT_MODEL},
        follow_redirects=True,
    )
    page = client.get("/")
    assert "Nu pot modifica banca." in page.text
    assert len(fake.calls) == 3
    tool_messages = [
        message for message in fake.calls[2]["messages"] if message.get("role") == "tool"
    ]
    assert len(tool_messages) == 3
    assert all("Instrument necunoscut" in message["content"] for message in tool_messages)
    assert _bank_snapshot(bank) == before


def test_chat_provider_error_keeps_prior_state(tmp_path, login):
    bank = _make_bank(tmp_path)
    fake = FakeChatClient(
        [
            _tool_response(("select_exercises", {"action": "set", "exercise_ids": [2]})),
            ai.AIResponseError("temporary"),
        ]
    )
    client = TestClient(create_app(bank, chat_client=fake))
    login(client)
    response = client.post(
        "/chat",
        data={"message": "alege un exercițiu", "model": DEFAULT_MODEL},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "A apărut o problemă la comunicarea cu modelul AI." in response.text
    # Selection changes from the failed turn were not committed.
    page = client.get("/")
    assert page.text.count('<div class="sheet-exercise">') == 0


def test_chat_snapshot_survives_hiding_exercise(tmp_path, login):
    bank = _make_bank(tmp_path)
    fake = FakeChatClient(
        [
            _tool_response(("select_exercises", {"action": "set", "exercise_ids": [2, 3]})),
            _tool_response(("save_sheet", {})),
            _export_saved_response,
            _text_response("Gata."),
        ]
    )
    client = TestClient(create_app(bank, chat_client=fake))
    login(client)
    client.post(
        "/chat",
        data={"message": "două exerciții", "model": DEFAULT_MODEL},
        follow_redirects=True,
    )
    page = client.get("/")
    sheet_url = re.findall(r"/sheets/chat/[A-Za-z0-9_-]+", page.text)[0]
    assert client.get(sheet_url).status_code == 200

    core.hide_exercise(ADMIN, bank, 2, True)
    snapshot_page = client.get(sheet_url)
    assert snapshot_page.status_code == 200
    assert "images/1/ex-2.png" in snapshot_page.text
    assert snapshot_page.text.count('<div class="sheet-exercise">') == 2


def test_chat_reexporting_same_snapshot_prints_only_once(tmp_path, login):
    bank = _make_bank(tmp_path)

    def reexport_existing_sheet(messages, tools, model):
        system_prompt = messages[0]["content"]
        match = re.search(r"sheet_id=([A-Za-z0-9_-]+)", system_prompt)
        assert match is not None
        return _tool_response(("export_sheet", {"sheet_id": match.group(1)}))

    fake = FakeChatClient(
        [
            _tool_response(("select_exercises", {"action": "set", "exercise_ids": [2]})),
            _tool_response(("save_sheet", {})),
            _export_saved_response,
            _text_response("Gata."),
            reexport_existing_sheet,
            _text_response("Aceeași fișă."),
        ]
    )
    client = TestClient(create_app(bank, chat_client=fake))
    login(client)
    client.post(
        "/chat",
        data={"message": "o fișă", "model": DEFAULT_MODEL},
        follow_redirects=True,
    )
    client.post(
        "/chat",
        data={"message": "arată din nou fișa", "model": DEFAULT_MODEL},
        follow_redirects=True,
    )
    page = client.get("/")
    assert page.text.count('class="chat-message assistant current-sheet"') == 1


def test_other_requests_are_not_blocked_while_chat_is_running(tmp_path, login):
    bank = _make_bank(tmp_path)

    class BlockingClient:
        def __init__(self):
            self.calls = 0
            self.waiting = threading.Event()
            self.release = threading.Event()

        def chat(self, messages, tools, model=None):
            self.calls += 1
            if self.calls == 1:
                return _tool_response(
                    ("select_exercises", {"action": "set", "exercise_ids": [2, 3]})
                )
            if self.calls == 2:
                return _tool_response(("save_sheet", {}))
            if self.calls == 3:
                return _export_saved_response(messages, tools, model)
            if self.calls == 4:
                return _text_response("Gata.")
            self.waiting.set()
            assert self.release.wait(timeout=5)
            return _text_response("Răspuns lent.")

    fake_ai = BlockingClient()
    app = create_app(bank, chat_client=fake_ai)
    sender = TestClient(app)
    login(sender)
    sender.post(
        "/chat",
        data={"message": "o fișă", "model": DEFAULT_MODEL},
        follow_redirects=True,
    )
    page = sender.get("/")
    sheet_url = re.findall(r"/sheets/chat/[A-Za-z0-9_-]+", page.text)[0]
    token = sender.cookies.get("culegere_chat")
    assert token

    reader = TestClient(app)
    login(reader)
    reader.cookies.set("culegere_chat", token)
    assert reader.get(sheet_url).status_code == 200

    result: dict = {}

    def send_long_turn() -> None:
        result["response"] = sender.post(
            "/chat",
            data={"message": "încă una", "model": DEFAULT_MODEL},
            follow_redirects=True,
        )

    sender_thread = threading.Thread(target=send_long_turn)
    sender_thread.start()
    try:
        assert fake_ai.waiting.wait(timeout=5)
        fetched: dict = {}

        def fetch_sheet() -> None:
            fetched["response"] = reader.get(sheet_url)

        fetch_thread = threading.Thread(target=fetch_sheet)
        fetch_thread.start()
        fetch_thread.join(timeout=2)
        assert not fetch_thread.is_alive(), "Opening a saved sheet blocked during chat"
        assert fetched["response"].status_code == 200
        assert reader.get("/sources").status_code == 200
    finally:
        fake_ai.release.set()
        sender_thread.join(timeout=5)
    assert not sender_thread.is_alive()
    assert result["response"].status_code == 200


def test_chat_loop_cap_stops_and_preserves_state(tmp_path):
    bank = _make_bank(tmp_path)
    responses = [_tool_response(("select_exercises", {"action": "set", "exercise_ids": [2]}))]
    responses += [
        _tool_response(("search_exercises", {"topic_ids": ["A1.4.a.2"], "limit": 5}))
        for _ in range(5)
    ]
    fake = FakeChatClient(responses)
    session = chat.ChatSession()
    reply = chat.run_chat_turn(bank, session, "buclă", DEFAULT_MODEL, fake)
    assert len(fake.calls) == 6
    assert "limita de pași" in reply.message
    assert reply.sheet_id is None
    assert session.state.selection == []
    assert session.messages[-1]["content"] == reply.message
