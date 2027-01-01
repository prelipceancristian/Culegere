import asyncio
import http.client
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from mcp.server.mcpserver.exceptions import ToolError

from culegere import chat, core
from culegere.db import Database
from culegere.mcp import build_server

NOW = "2026-12-26T00:00:00+00:00"
REPO_ROOT = Path(__file__).resolve().parents[1]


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
        for position in (1, 2):
            exercise_id = db.insert_exercise(
                source_id=source_id,
                position=position,
                transcription_latex=f"Calculează ${position}+1$." if position == 1 else None,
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
            db.replace_exercise_topics(exercise_id, ["A1.1.b.1"])
    images = bank / "images" / "1"
    images.mkdir(parents=True, exist_ok=True)
    for exercise_id in (1, 2):
        (images / f"ex-{exercise_id}.png").write_bytes(b"image")
    core.create_admin("admin", "password", bank)
    return bank


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _stopped_base_url() -> str:
    return f"http://127.0.0.1:{_free_port()}"


def _subprocess_env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT / "src")
    env.pop("CULEGERE_CHAT_API_KEY", None)
    env.pop("OPENROUTER_API_KEY", None)
    return env


def _wait_for_port(process: subprocess.Popen, port: int, timeout: float = 15.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if process.poll() is not None:
            stderr = process.stderr.read().decode("utf-8", errors="replace")
            raise AssertionError(f"web app exited early: {stderr}")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError:
            time.sleep(0.1)
    raise AssertionError("web app did not start")


def _start_webapp(bank: Path, port: int) -> subprocess.Popen:
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "culegere.webapp",
            "--bank",
            str(bank),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        env=_subprocess_env(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    try:
        _wait_for_port(process, port)
    except Exception:
        process.kill()
        process.wait(timeout=5)
        raise
    return process


def _stop_process(process: subprocess.Popen) -> None:
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def _result_json(result) -> dict:
    return json.loads(result.content[0].text)


def _assert_unreachable_error(error: str) -> None:
    lowered = error.lower()
    assert "aplicația locală" in lowered
    assert "nu a fost salvată" in lowered
    assert "pornește aplicația" in lowered


def _login_cookie(base_url: str, username: str, password: str) -> str:
    data = urllib.parse.urlencode({"username": username, "password": password}).encode("utf-8")
    parsed = urllib.parse.urlsplit(base_url)
    connection = http.client.HTTPConnection(parsed.hostname, parsed.port)
    connection.request(
        "POST",
        "/login",
        body=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    response = connection.getresponse()
    status = response.status
    set_cookie = response.getheader("Set-Cookie")
    connection.close()
    assert status == 303 and set_cookie
    return set_cookie.split(";")[0]


def _get_with_cookie(url: str, cookie: str) -> tuple[int, str]:
    request = urllib.request.Request(url, method="GET")
    request.add_header("Cookie", cookie)
    with urllib.request.urlopen(request, timeout=5) as response:
        return response.status, response.read().decode("utf-8")


def test_save_sheet_stopped_app_fails_clearly_and_fails_fast(tmp_path):
    bank = _make_bank(tmp_path)
    base_url = _stopped_base_url()
    server = build_server(bank, base_url=base_url)

    async def _scenario():
        await server.call_tool("select_exercises", {"action": "set", "exercise_ids": [1, 2]})
        started = time.monotonic()
        with pytest.raises(ToolError) as excinfo:
            await server.call_tool("save_sheet", {})
        return str(excinfo.value), time.monotonic() - started

    error, elapsed = asyncio.run(_scenario())
    _assert_unreachable_error(error)
    assert elapsed < 3.0
    store_dir = bank / "mcp_sheets"
    assert not store_dir.exists() or list(store_dir.glob("*.json")) == []


def test_export_sheet_stopped_app_is_mcp_error_result_over_stdio(tmp_path):
    bank = _make_bank(tmp_path)
    store_dir = bank / "mcp_sheets"
    store_dir.mkdir(parents=True, exist_ok=True)
    (store_dir / "existing.json").write_text("[]", encoding="utf-8")
    params = StdioServerParameters(
        command=sys.executable,
        args=[
            "-m",
            "culegere.mcp",
            "--bank",
            str(bank),
            "--base-url",
            _stopped_base_url(),
        ],
        env=_subprocess_env(),
    )

    async def _scenario():
        async with Client(params) as client:
            result = await client.call_tool("export_sheet", {"sheet_id": "existing"})
            assert result.is_error
            return result.content[0].text

    error = asyncio.run(_scenario())
    _assert_unreachable_error(error)
    for key in ("sheet_id", "count", "url"):
        assert f'"{key}"' not in error


def test_empty_selection_error_precedes_stopped_app_check(tmp_path):
    bank = _make_bank(tmp_path)
    server = build_server(bank, base_url=_stopped_base_url())

    async def _scenario():
        with pytest.raises(ToolError) as excinfo:
            await server.call_tool("save_sheet", {})
        return str(excinfo.value)

    error = asyncio.run(_scenario())
    assert "selectate" in error
    assert "aplicația locală" not in error


def test_export_sheet_stopped_app_fails_after_not_found_lookup(tmp_path, live_base_url):
    bank = _make_bank(tmp_path)
    save_server = build_server(bank, base_url=live_base_url)

    async def _save():
        await save_server.call_tool("select_exercises", {"action": "set", "exercise_ids": [1, 2]})
        return _result_json(await save_server.call_tool("save_sheet", {}))

    saved = asyncio.run(_save())
    sheet_id = saved["sheet_id"]

    stopped_server = build_server(bank, base_url=_stopped_base_url())

    async def _stopped():
        with pytest.raises(ToolError) as stored_exc:
            await stopped_server.call_tool("export_sheet", {"sheet_id": sheet_id})
        with pytest.raises(ToolError) as missing_exc:
            await stopped_server.call_tool("export_sheet", {"sheet_id": "unknown-id"})
        return str(stored_exc.value), str(missing_exc.value)

    error, missing_error = asyncio.run(_stopped())
    _assert_unreachable_error(error)
    assert "nu există" in missing_error
    assert "aplicația locală" not in missing_error

    async def _running():
        return _result_json(await save_server.call_tool("export_sheet", {"sheet_id": sheet_id}))

    exported = asyncio.run(_running())
    assert exported["sheet_id"] == sheet_id
    assert exported["count"] == 2
    assert exported["url"] == f"{live_base_url}/sheets/mcp/{sheet_id}"
    assert [entry["id"] for entry in exported["entries"]] == [1, 2]


def test_running_webapp_save_and_export_return_printable_sheet(tmp_path):
    bank = _make_bank(tmp_path)
    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    process = _start_webapp(bank, port)
    try:
        server = build_server(bank, base_url=base_url)

        async def _scenario():
            await server.call_tool("select_exercises", {"action": "set", "exercise_ids": [1, 2]})
            saved = _result_json(await server.call_tool("save_sheet", {}))
            exported = _result_json(
                await server.call_tool("export_sheet", {"sheet_id": saved["sheet_id"]})
            )
            return saved, exported

        saved, exported = asyncio.run(_scenario())
        sheet_id = saved["sheet_id"]
        assert saved["count"] == 2
        assert saved["url"] == f"{base_url}/sheets/mcp/{sheet_id}"
        assert exported["sheet_id"] == sheet_id
        assert exported["count"] == 2
        assert exported["url"] == saved["url"]
        assert [entry["id"] for entry in exported["entries"]] == [1, 2]
        assert (bank / "mcp_sheets" / f"{sheet_id}.json").is_file()

        # The sheet route is login-gated, so fetch it with a fresh session
        # cookie obtained from the running app's /login endpoint.
        cookie = _login_cookie(base_url, "admin", "password")
        status, page = _get_with_cookie(saved["url"], cookie)
        assert status == 200
        assert page.count('<div class="sheet-exercise">') == 2
        assert "Calculează $1+1$." in page
        assert "images/1/ex-2.png" in page
        assert "Tipărește" in page
    finally:
        _stop_process(process)


def test_search_and_select_work_with_app_stopped(tmp_path):
    bank = _make_bank(tmp_path)
    base_url = _stopped_base_url()
    server = build_server(bank, base_url=base_url)

    async def _scenario():
        search = _result_json(
            await server.call_tool("search_exercises", {"source_format": "typed"})
        )
        selected = _result_json(
            await server.call_tool("select_exercises", {"action": "set", "exercise_ids": [2, 1]})
        )
        return search, selected

    search, selected = asyncio.run(_scenario())
    assert search["total"] == 2
    assert [item["id"] for item in search["exercises"]] == [1, 2]
    assert selected["exercise_ids"] == [1, 2]
    assert len(selected["exercises"]) == 2


def test_builtin_chat_never_probes_webapp(tmp_path, monkeypatch):
    bank = _make_bank(tmp_path)

    def _fail(_base_url):
        raise AssertionError("built-in chat must not probe the web app")

    monkeypatch.setattr(chat, "_webapp_reachable", _fail)
    state = chat.SessionState()
    selected, ok = chat.execute_tool(
        state, bank, "select_exercises", {"action": "set", "exercise_ids": [1, 2]}
    )
    assert ok
    assert len(selected["exercises"]) == 2
    saved, ok = chat.execute_tool(state, bank, "save_sheet", {})
    assert ok
    assert saved["url"] == f"/sheets/chat/{saved['sheet_id']}"
    exported, ok = chat.execute_tool(state, bank, "export_sheet", {"sheet_id": saved["sheet_id"]})
    assert ok
    assert exported["url"] == saved["url"]
    assert exported["count"] == 2
    assert not (bank / "mcp_sheets").exists()


def test_webapp_reachable_requires_2xx_response():
    class _StatusHandler(BaseHTTPRequestHandler):
        status = 503

        def do_GET(self) -> None:  # noqa: N802 - http.server API
            self.send_response(self.status)
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _StatusHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        assert chat._webapp_reachable(f"http://127.0.0.1:{port}") is False
        _StatusHandler.status = 200
        assert chat._webapp_reachable(f"http://127.0.0.1:{port}/") is True
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    with pytest.raises(urllib.error.URLError):
        # Sanity check that the free port really is closed for probing tests.
        urllib.request.urlopen(_stopped_base_url(), timeout=1)
    assert chat._webapp_reachable(_stopped_base_url()) is False


def test_webapp_reachable_sends_non_default_user_agent():
    seen_user_agents: list[str | None] = []

    class _AgentHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - http.server API
            seen_user_agents.append(self.headers.get("User-Agent"))
            self.send_response(200)
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _AgentHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        assert chat._webapp_reachable(f"http://127.0.0.1:{port}") is True
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert seen_user_agents == ["Culegere/1.0"]


def test_bank_unchanged_by_stopped_save(tmp_path):
    bank = _make_bank(tmp_path)
    before = core.list_exercises(core.ADMIN, bank, include_hidden=True)
    server = build_server(bank, base_url=_stopped_base_url())

    async def _scenario():
        await server.call_tool("select_exercises", {"action": "set", "exercise_ids": [1]})
        with pytest.raises(ToolError):
            await server.call_tool("save_sheet", {})
        with pytest.raises(ToolError):
            await server.call_tool("export_sheet", {"sheet_id": "anything"})

    asyncio.run(_scenario())
    after = core.list_exercises(core.ADMIN, bank, include_hidden=True)
    assert after == before
