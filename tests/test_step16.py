import asyncio
import inspect
import json
import re
import socket
import subprocess
import sys
import urllib.error
import urllib.request

import httpx2
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from test_step7 import (
    BASE_URL,
    _free_port,
    _make_bank,
    _result_json,
    _subprocess_env,
    _wait_for_port,
)

from culegere import mcp

KEY = "test-mcp-connector-key"


def _http_response(url: str, method: str = "GET", body: bytes | None = None, headers=None):
    request = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, dict(response.headers), response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read().decode("utf-8")


# --- key resolution ----------------------------------------------------------


def test_get_mcp_api_key_resolution(tmp_path, monkeypatch):
    monkeypatch.delenv("CULEGERE_MCP_API_KEY", raising=False)
    secrets_dir = tmp_path / "secrets"
    assert mcp.get_mcp_api_key(secrets_dir) is None

    secrets_dir.mkdir()
    key_file = secrets_dir / "mcp_api_key.txt"
    key_file.write_text("  din-fisier  \n", encoding="utf-8")
    assert mcp.get_mcp_api_key(secrets_dir) == "din-fisier"

    monkeypatch.setenv("CULEGERE_MCP_API_KEY", "  din-env  ")
    assert mcp.get_mcp_api_key(secrets_dir) == "din-env"

    monkeypatch.setenv("CULEGERE_MCP_API_KEY", "   ")
    assert mcp.get_mcp_api_key(secrets_dir) == "din-fisier"

    key_file.write_text(" \n", encoding="utf-8")
    assert mcp.get_mcp_api_key(secrets_dir) is None


def test_api_key_middleware_uses_compare_digest():
    assert "hmac.compare_digest" in inspect.getsource(mcp._api_key_middleware)


# --- generation and fail-closed startup --------------------------------------


def test_generate_key_prints_key_without_bank_or_env(tmp_path):
    env = _subprocess_env()
    result = subprocess.run(
        [sys.executable, "-m", "culegere.mcp", "--generate-key"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0
    key = result.stdout.strip()
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", key)
    assert result.stdout.count("\n") == 1
    assert result.stderr == ""
    assert not (tmp_path / "secrets").exists()


def test_streamable_http_missing_key_fails_closed(tmp_path):
    env = _subprocess_env()
    env.pop("CULEGERE_MCP_API_KEY", None)
    port = _free_port()
    result = subprocess.run(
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
            str(tmp_path / "bank"),
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode != 0
    assert "Cheia de acces MCP lipsește" in result.stderr
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", port), timeout=0.2).close()


def test_stdio_and_sse_do_not_require_key(tmp_path, monkeypatch):
    monkeypatch.delenv("CULEGERE_MCP_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    calls = []

    class FakeServer:
        def run(self, **kwargs):
            calls.append(kwargs)

    monkeypatch.setattr(mcp, "build_server", lambda *args, **kwargs: FakeServer())
    mcp.main(["--transport", "stdio", "--bank", "bank"])
    mcp.main(["--transport", "sse", "--bank", "bank"])
    assert calls == [
        {"transport": "stdio"},
        {"transport": "sse", "host": "127.0.0.1", "port": 8100},
    ]


# --- rejection without or with the wrong key ---------------------------------


def test_middleware_rejects_before_app_runs():
    called = []

    async def app(scope, receive, send):
        called.append(True)

    middleware = mcp._api_key_middleware(app, KEY)

    async def _call(headers):
        sent = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            sent.append(message)

        await middleware(
            {"type": "http", "method": "POST", "path": "/mcp", "headers": headers},
            receive,
            send,
        )
        return sent

    for headers in [
        [],
        [(b"authorization", b"Bearer wrong")],
        [(b"authorization", b"Bearer " + KEY.encode() + b"x")],
    ]:
        sent = asyncio.run(_call(headers))
        assert sent[0]["status"] == 401
        assert b"application/json" in dict(sent[0]["headers"])[b"content-type"]
        body = json.loads(sent[1]["body"].decode("utf-8"))
        assert body == {"error": "Acces respins."}
        assert KEY not in sent[1]["body"].decode("utf-8")
    assert called == []

    sent = asyncio.run(_call([(b"authorization", f"Bearer {KEY}".encode())]))
    assert called == [True]
    assert sent == []


def _start_server(tmp_path, key=KEY, base_url=BASE_URL, cwd=None):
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
            base_url,
        ],
        cwd=cwd or tmp_path,
        env=_subprocess_env(key),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    _wait_for_port(process, port)
    return process, port, bank


def _stop_server(process):
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)
    stdout = process.stdout.read().decode("utf-8", errors="replace")
    stderr = process.stderr.read().decode("utf-8", errors="replace")
    return stdout, stderr


def test_streamable_http_rejects_missing_or_wrong_key(tmp_path):
    process, port, _ = _start_server(tmp_path)
    try:
        initialize_body = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "1"},
                },
            }
        ).encode("utf-8")
        json_headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        url = f"http://127.0.0.1:{port}/mcp"

        for method, body, headers in [
            ("POST", initialize_body, json_headers),
            ("POST", initialize_body, {**json_headers, "Authorization": "Bearer wrong"}),
            ("GET", None, {}),
            ("GET", None, {"Authorization": "Bearer wrong"}),
        ]:
            status, response_headers, text = _http_response(url, method, body, headers)
            assert status == 401
            assert "Acces respins." in text
            assert KEY not in text
            assert "mcp-session-id" not in {h.lower() for h in response_headers}
    finally:
        stdout, stderr = _stop_server(process)
    assert KEY not in stdout
    assert KEY not in stderr


# --- accepted with the key ---------------------------------------------------


def test_streamable_http_accepts_key_end_to_end(tmp_path, live_base_url):
    process, port, bank = _start_server(tmp_path, base_url=live_base_url)
    try:
        headers = {"Authorization": f"Bearer {KEY}"}

        async def _scenario():
            async with httpx2.AsyncClient(headers=headers) as http_client:
                async with streamable_http_client(
                    f"http://127.0.0.1:{port}/mcp", http_client=http_client
                ) as (read, write):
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
    finally:
        stdout, stderr = _stop_server(process)
    assert KEY not in stdout
    assert KEY not in stderr


def _modern_tool_call(url: str, request_id: int, tool: str, arguments: dict):
    body = {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": "tools/call",
        "params": {
            "name": tool,
            "arguments": arguments,
            "_meta": {
                "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                "io.modelcontextprotocol/clientCapabilities": {},
            },
        },
    }
    headers = {
        "Authorization": f"Bearer {KEY}",
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": "2026-07-28",
        "MCP-Method": "tools/call",
        "MCP-Name": tool,
    }
    status, _, text = _http_response(url, "POST", json.dumps(body).encode("utf-8"), headers)
    return status, json.loads(text)


def _modern_tool_result(payload: dict) -> dict:
    assert "error" not in payload, payload
    result = payload["result"]
    assert not result.get("isError"), result
    return json.loads(result["content"][0]["text"])


def test_streamable_http_modern_stateless_keeps_selection_state(tmp_path, live_base_url):
    process, port, _ = _start_server(tmp_path, base_url=live_base_url)
    try:
        url = f"http://127.0.0.1:{port}/mcp"
        status, selected_payload = _modern_tool_call(
            url, 1, "select_exercises", {"action": "set", "exercise_ids": [2, 3]}
        )
        assert status == 200, selected_payload
        selected = _modern_tool_result(selected_payload)
        assert selected["exercise_ids"] == [2, 3]

        status, saved_payload = _modern_tool_call(url, 2, "save_sheet", {})
        assert status == 200, saved_payload
        saved = _modern_tool_result(saved_payload)
        assert saved["count"] == 2
        assert saved["url"] == f"{live_base_url}/sheets/mcp/{saved['sheet_id']}"
    finally:
        _stop_server(process)
