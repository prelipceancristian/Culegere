import asyncio
import contextlib
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import httpx2
import pytest
from fastapi.testclient import TestClient
from mcp import Client, ClientSession
from mcp.client.sse import sse_client
from mcp.client.stdio import StdioServerParameters
from mcp.client.streamable_http import streamable_http_client
from mcp.server.mcpserver.exceptions import ToolError

from culegere import chat, core, mcp
from culegere.core import ADMIN
from culegere.db import Database
from culegere.mcp import build_server
from culegere.sheetstore import SheetStore
from culegere.webapp import create_app

NOW = "2026-12-24T00:00:00+00:00"
REPO_ROOT = Path(__file__).resolve().parents[1]
BASE_URL = "http://127.0.0.1:8000"
MCP_TEST_API_KEY = "test-mcp-api-key"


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


def _result_json(result) -> dict:
    return json.loads(result.content[0].text)


def _subprocess_env(mcp_api_key: str | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT / "src")
    env.pop("CULEGERE_CHAT_API_KEY", None)
    env.pop("OPENROUTER_API_KEY", None)
    env.pop("CULEGERE_MCP_API_KEY", None)
    if mcp_api_key is not None:
        env["CULEGERE_MCP_API_KEY"] = mcp_api_key
    return env


def _auth_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {MCP_TEST_API_KEY}"}


@contextlib.asynccontextmanager
async def _authorized_streamable_http(url: str):
    async with httpx2.AsyncClient(headers=_auth_headers()) as http_client:
        async with streamable_http_client(url, http_client=http_client) as streams:
            yield streams


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_tool_surface_matches_chat_schemas(tmp_path):
    bank = _make_bank(tmp_path)
    server = build_server(bank)

    async def _list():
        return await server.list_tools()

    tools = asyncio.run(_list())
    assert [tool.name for tool in tools] == [
        "search_exercises",
        "select_exercises",
        "save_sheet",
        "export_sheet",
        "export_answer_key",
        "add_generated_exercises",
    ]
    definitions = {
        item["function"]["name"]: item["function"] for item in chat.mcp_tool_definitions()
    }
    for tool in tools:
        definition = definitions[tool.name]
        assert tool.description == definition["description"]
        assert tool.input_schema == definition["parameters"]
    assert mcp.READER == core.Actor("teacher")
    assert mcp.TOOL_NAMES == chat.MCP_TOOL_NAMES


def test_mcp_module_has_no_ai_or_bank_write_dependencies():
    source = Path(mcp.__file__).read_text(encoding="utf-8")
    for forbidden in [
        "culegere.ai",
        "core.edit_exercise",
        "core.hide_exercise",
        "core.delete_exercise",
        "core.import_pdf",
        "edit_exercise",
        "delete_exercise",
        "hide_exercise",
        "import_pdf",
    ]:
        assert forbidden not in source


def test_mcp_tools_reuse_chat_validation(tmp_path):
    bank = _make_bank(tmp_path)
    server = build_server(bank, base_url="")
    chat_state = chat.SessionState()

    async def _scenario():
        search_args = {"topic_ids": ["A1.4.a.2"], "grade": 7, "limit": 5}
        chat_payload, chat_ok = chat.execute_tool(chat_state, bank, "search_exercises", search_args)
        assert chat_ok
        result = await server.call_tool("search_exercises", search_args)
        assert _result_json(result) == chat_payload
        assert all(item["id"] != 4 for item in chat_payload["exercises"])

        select_args = {"action": "set", "exercise_ids": [6, 2, 3]}
        chat_selected, chat_ok = chat.execute_tool(
            chat_state, bank, "select_exercises", select_args
        )
        assert chat_ok
        result = await server.call_tool("select_exercises", select_args)
        assert _result_json(result) == chat_selected

        with pytest.raises(ToolError):
            await server.call_tool("select_exercises", {"action": "add", "exercise_ids": [4, 7]})

    asyncio.run(_scenario())


def test_mcp_tool_behaviours_and_errors(tmp_path):
    bank = _make_bank(tmp_path)
    before = _bank_snapshot(bank)
    server = build_server(bank, base_url=BASE_URL)

    async def _call(name, arguments):
        try:
            result = await server.call_tool(name, arguments)
        except ToolError as exc:
            return None, str(exc)
        return _result_json(result), None

    async def _scenario():
        search, error = await _call(
            "search_exercises", {"topic_ids": ["A1.4.a.2"], "grade": 7, "limit": 5}
        )
        assert error is None
        assert search["total"] == 11
        assert all(item["id"] != 4 for item in search["exercises"])
        assert search["exercises"][0]["url"] == f"{BASE_URL}/sources/1/exercises/2"

        for bad in [
            {"topic_ids": ["Z99"]},
            {"topic_ids": ["A1.4.a.2"], "bogus": True},
            {"topic_ids": ["A1.4.a.2"], "limit": 0},
            {"topic_ids": "A1.4.a.2"},
        ]:
            _, error = await _call("search_exercises", bad)
            assert error

        selected, error = await _call(
            "select_exercises", {"action": "set", "exercise_ids": [6, 2, 3]}
        )
        assert error is None
        assert selected["exercise_ids"] == [2, 3, 6]

        _, error = await _call("select_exercises", {"action": "add", "exercise_ids": [4, 7]})
        assert error
        _, error = await _call(
            "select_exercises",
            {"action": "add", "exercise_ids": [7], "remove_id": 2},
        )
        assert error

        added, error = await _call("select_exercises", {"action": "add", "exercise_ids": [7, 8]})
        assert error is None
        assert added["exercise_ids"] == [2, 3, 6, 7, 8]

        removed, error = await _call("select_exercises", {"action": "remove", "exercise_ids": [3]})
        assert error is None
        assert removed["exercise_ids"] == [2, 6, 7, 8]

        swapped, error = await _call(
            "select_exercises", {"action": "swap", "remove_id": 2, "add_id": 9}
        )
        assert error is None
        assert swapped["exercise_ids"] == [6, 7, 8, 9]

        _, error = await _call("select_exercises", {"action": "swap", "remove_id": 2, "add_id": 10})
        assert error
        _, error = await _call("select_exercises", {"action": "remove", "exercise_ids": [4]})
        assert "ascuns" in error
        _, error = await _call("select_exercises", {"action": "remove", "exercise_ids": [999]})
        assert error

        _, error = await _call("export_sheet", {"sheet_id": "missing"})
        assert error
        _, error = await _call("export_sheet", {"sheet_id": ""})
        assert error

        _, error = await _call("delete_exercise", {"exercise_id": 1})
        assert error
        _, error = await _call("edit_exercise", {"exercise_id": 1})
        assert error
        _, error = await _call("hide_exercise", {"exercise_id": 1, "hidden": True})
        assert error

    asyncio.run(_scenario())
    assert _bank_snapshot(bank) == before


def test_mcp_save_requires_nonempty_selection(tmp_path):
    bank = _make_bank(tmp_path)
    server = build_server(bank, base_url=BASE_URL)

    async def _call():
        try:
            await server.call_tool("save_sheet", {})
        except ToolError as exc:
            return str(exc)
        return None

    error = asyncio.run(_call())
    assert error
    assert "selectate" in error


def test_mcp_sheet_store_web_route_and_snapshot(tmp_path, live_base_url, login):
    bank = _make_bank(tmp_path)
    server = build_server(bank, base_url=live_base_url)

    async def _create_sheet():
        await server.call_tool("select_exercises", {"action": "set", "exercise_ids": [2, 3]})
        saved = _result_json(await server.call_tool("save_sheet", {}))
        exported = _result_json(
            await server.call_tool("export_sheet", {"sheet_id": saved["sheet_id"]})
        )
        return saved, exported

    saved, exported = asyncio.run(_create_sheet())
    sheet_id = saved["sheet_id"]
    assert saved["count"] == 2
    assert saved["url"] == f"{live_base_url}/sheets/mcp/{sheet_id}"
    assert exported["sheet_id"] == sheet_id
    assert exported["count"] == 2
    assert exported["url"] == saved["url"]
    assert [entry["id"] for entry in exported["entries"]] == [2, 3]
    assert exported["entries"][0]["url"] == f"{live_base_url}/sources/1/exercises/2"

    sheet_file = bank / "mcp_sheets" / f"{sheet_id}.json"
    assert sheet_file.is_file()
    stored = json.loads(sheet_file.read_text(encoding="utf-8"))
    assert [entry["exercise"]["id"] for entry in stored] == [2, 3]
    assert stored[0]["source"]["filename"] == "a.pdf"

    web = TestClient(create_app(bank))
    login(web)
    response = web.get(f"/sheets/mcp/{sheet_id}")
    assert response.status_code == 200
    text = response.text
    assert text.count('<div class="sheet-exercise">') == 2
    assert '<img src="/images/1/ex-2.png"' in text
    assert '<img src="/images/1/ex-3.png"' in text
    assert "Sursa: a.pdf" in text
    assert "Tipărește" in text
    assert "window.print()" in text
    assert "@media print" in text
    assert "page-break-inside: avoid" in text
    assert "Înapoi la chat" not in text
    assert web.get("/sheets/mcp/missing").status_code == 404

    corrupt = bank / "mcp_sheets" / "corrupt.json"
    corrupt.write_text("{not json", encoding="utf-8")
    assert web.get("/sheets/mcp/corrupt").status_code == 404

    core.hide_exercise(ADMIN, bank, 2, True)
    after_hide = web.get(f"/sheets/mcp/{sheet_id}")
    assert after_hide.status_code == 200
    assert "images/1/ex-2.png" in after_hide.text
    assert after_hide.text.count('<div class="sheet-exercise">') == 2


def test_sheetstore_handles_invalid_ids_and_prunes_old_files(tmp_path):
    store = SheetStore(tmp_path, BASE_URL, max_sheet_age_days=30)
    assert store.load("missing") is None
    assert store.load("../escape") is None
    with pytest.raises(ValueError):
        store.save("../escape", [])

    old_file = tmp_path / "mcp_sheets" / "old.json"
    old_file.parent.mkdir(parents=True, exist_ok=True)
    old_file.write_text("[]", encoding="utf-8")
    old_time = time.time() - 40 * 86400
    os.utime(old_file, (old_time, old_time))
    store.save("fresh", [])
    assert not old_file.exists()
    assert (tmp_path / "mcp_sheets" / "fresh.json").is_file()


def test_stdio_transport_initialize_list_and_search(tmp_path):
    bank = _make_bank(tmp_path)
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "culegere.mcp", "--bank", str(bank), "--base-url", BASE_URL],
        env=_subprocess_env(),
    )

    async def _scenario():
        async with Client(params) as client:
            assert client.server_info.name == "culegere"
            tools = await client.list_tools()
            assert [tool.name for tool in tools.tools] == [
                "search_exercises",
                "select_exercises",
                "save_sheet",
                "export_sheet",
                "export_answer_key",
                "add_generated_exercises",
            ]
            result = await client.call_tool(
                "search_exercises", {"topic_ids": ["A1.4.a.2"], "limit": 3}
            )
            assert not result.is_error
            payload = _result_json(result)
            assert payload["total"] == 11
            assert len(payload["exercises"]) == 3
            assert payload["exercises"][0]["url"].startswith(f"{BASE_URL}/sources/")
            denied = await client.call_tool("delete_exercise", {"exercise_id": 1})
            assert denied.is_error

    asyncio.run(_scenario())


def _wait_for_port(process: subprocess.Popen, port: int, timeout: float = 15.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if process.poll() is not None:
            stderr = process.stderr.read().decode("utf-8", errors="replace")
            raise AssertionError(f"MCP SSE server exited early: {stderr}")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError:
            time.sleep(0.1)
    raise AssertionError("MCP SSE server did not start")


def test_sse_transport_full_sequence(tmp_path, live_base_url, login):
    bank = _make_bank(tmp_path)
    port = _free_port()
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "culegere.mcp",
            "--transport",
            "sse",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--bank",
            str(bank),
            "--base-url",
            live_base_url,
        ],
        env=_subprocess_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        _wait_for_port(process, port)

        async def _scenario():
            async with sse_client(f"http://127.0.0.1:{port}/sse") as (read, write):
                async with ClientSession(read, write) as session:
                    init = await session.initialize()
                    assert init.server_info.name == "culegere"
                    tools = await session.list_tools()
                    assert [tool.name for tool in tools.tools] == [
                        "search_exercises",
                        "select_exercises",
                        "save_sheet",
                        "export_sheet",
                        "export_answer_key",
                        "add_generated_exercises",
                    ]
                    search = await session.call_tool(
                        "search_exercises", {"topic_ids": ["A1.4.a.2"], "limit": 5}
                    )
                    assert not search.is_error
                    assert _result_json(search)["total"] == 11
                    selected = await session.call_tool(
                        "select_exercises", {"action": "set", "exercise_ids": [2, 3]}
                    )
                    assert not selected.is_error
                    saved = await session.call_tool("save_sheet", {})
                    assert not saved.is_error
                    saved_payload = _result_json(saved)
                    exported = await session.call_tool(
                        "export_sheet", {"sheet_id": saved_payload["sheet_id"]}
                    )
                    assert not exported.is_error
                    return saved_payload, _result_json(exported)

        saved, exported = asyncio.run(_scenario())
        assert saved["url"] == f"{live_base_url}/sheets/mcp/{saved['sheet_id']}"
        assert exported["url"] == saved["url"]
        assert exported["count"] == 2
        assert (bank / "mcp_sheets" / f"{saved['sheet_id']}.json").is_file()
        web = TestClient(create_app(bank))
        login(web)
        page = web.get(f"/sheets/mcp/{saved['sheet_id']}")
        assert page.status_code == 200
        assert "images/1/ex-2.png" in page.text
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def test_streamable_http_cli_defaults():
    parser = mcp._build_parser()
    assert mcp.DEFAULT_HTTP_PORT == 8100
    assert mcp.DEFAULT_STREAMABLE_HTTP_PATH == "/mcp"

    defaults = parser.parse_args(["--transport", "streamable-http", "--bank", "x"])
    assert defaults.port == 8100
    assert defaults.streamable_http_path == "/mcp"

    overridden = parser.parse_args(
        ["--streamable-http-path", "/mcp-alt", "--port", "9999", "--bank", "x"]
    )
    assert overridden.streamable_http_path == "/mcp-alt"
    assert overridden.port == 9999

    with pytest.raises(SystemExit):
        parser.parse_args(["--transport", "bogus"])


def test_streamable_http_transport_full_sequence(tmp_path, live_base_url, login):
    bank = _make_bank(tmp_path)
    port = _free_port()
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "culegere.mcp",
            "--transport",
            "streamable-http",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--bank",
            str(bank),
            "--base-url",
            live_base_url,
        ],
        env=_subprocess_env(MCP_TEST_API_KEY),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        _wait_for_port(process, port)

        async def _scenario():
            async with _authorized_streamable_http(f"http://127.0.0.1:{port}/mcp") as (read, write):
                async with ClientSession(read, write) as session:
                    init = await session.initialize()
                    assert init.server_info.name == "culegere"
                    tools = await session.list_tools()
                    assert [tool.name for tool in tools.tools] == [
                        "search_exercises",
                        "select_exercises",
                        "save_sheet",
                        "export_sheet",
                        "export_answer_key",
                        "add_generated_exercises",
                    ]
                    search = await session.call_tool(
                        "search_exercises", {"topic_ids": ["A1.4.a.2"], "limit": 5}
                    )
                    assert not search.is_error
                    search_payload = _result_json(search)
                    assert search_payload["total"] == 11
                    assert search_payload["exercises"][0]["url"].startswith(
                        f"{live_base_url}/sources/"
                    )
                    selected = await session.call_tool(
                        "select_exercises", {"action": "set", "exercise_ids": [2, 3]}
                    )
                    assert not selected.is_error
                    saved = await session.call_tool("save_sheet", {})
                    assert not saved.is_error
                    saved_payload = _result_json(saved)
                    exported = await session.call_tool(
                        "export_sheet", {"sheet_id": saved_payload["sheet_id"]}
                    )
                    assert not exported.is_error
                    return saved_payload, _result_json(exported)

        saved, exported = asyncio.run(_scenario())
        assert saved["url"] == f"{live_base_url}/sheets/mcp/{saved['sheet_id']}"
        assert exported["url"] == saved["url"]
        assert exported["count"] == 2
        assert (bank / "mcp_sheets" / f"{saved['sheet_id']}.json").is_file()
        web = TestClient(create_app(bank))
        login(web)
        page = web.get(f"/sheets/mcp/{saved['sheet_id']}")
        assert page.status_code == 200
        assert "images/1/ex-2.png" in page.text
        assert "Tipărește" in page.text
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def test_streamable_http_custom_path(tmp_path):
    bank = _make_bank(tmp_path)
    port = _free_port()
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "culegere.mcp",
            "--transport",
            "streamable-http",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--streamable-http-path",
            "/mcp-alt",
            "--bank",
            str(bank),
            "--base-url",
            BASE_URL,
        ],
        env=_subprocess_env(MCP_TEST_API_KEY),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        _wait_for_port(process, port)

        async def _initialize_at(path):
            async with _authorized_streamable_http(f"http://127.0.0.1:{port}{path}") as (
                read,
                write,
            ):
                async with ClientSession(read, write) as session:
                    init = await session.initialize()
                    return init.server_info.name

        assert asyncio.run(_initialize_at("/mcp-alt")) == "culegere"

        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/mcp", method="GET", headers=_auth_headers()
        )
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                status = response.status
        except urllib.error.HTTPError as exc:
            status = exc.code
        assert status == 404
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
