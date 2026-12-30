"""Read-only MCP tool server for building worksheets from the exercise bank.

This is a plain tool host, not an agent: it answers MCP initialize, tools/list
and tools/call, validates arguments in code, and executes the same four
read-only sheet handlers as the built-in web chat. It has no model client, no
agent loop and no model API key, and it never exposes bank-editing operations.
The Streamable HTTP transport requires a separate shared connector key
(`CULEGERE_MCP_API_KEY` or `secrets/mcp_api_key.txt`).

Run (stdio, e.g. from Claude Desktop):
    uv run python -m culegere.mcp --bank bank --base-url http://127.0.0.1:8000

Run (HTTP/SSE):
    uv run python -m culegere.mcp --transport sse --host 0.0.0.0 --port 8100 \
        --bank bank --base-url http://127.0.0.1:8000

Generate a connector key (printed once, never written automatically):
    uv run python -m culegere.mcp --generate-key

Run (Streamable HTTP, add by URL from a chat app connector):
    CULEGERE_MCP_API_KEY=<key> uv run python -m culegere.mcp \
        --transport streamable-http --host 0.0.0.0 --port 8100 \
        --bank bank --base-url http://127.0.0.1:8000

    Point the connector at the single URL http://127.0.0.1:8100/mcp and send
    the shared key as `Authorization: Bearer <key>`.
"""

from __future__ import annotations

import argparse
import hmac
import json
import os
import secrets
import threading
from pathlib import Path
from typing import Any

import uvicorn
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.tools import Tool
from mcp.server.mcpserver.utilities.func_metadata import ArgModelBase, FuncMetadata
from pydantic import ConfigDict

from culegere import chat
from culegere.core import Actor
from culegere.sheetstore import SheetStore

READER = Actor("teacher")
DEFAULT_BASE_URL = "http://127.0.0.1:8000"
DEFAULT_HTTP_PORT = 8100
DEFAULT_STREAMABLE_HTTP_PATH = "/mcp"
DEFAULT_MAX_SHEET_AGE_DAYS = 30
TOOL_NAMES = chat.MCP_TOOL_NAMES


class _RawArguments(ArgModelBase):
    """Pass raw tool arguments to the reused chat validation unchanged."""

    model_config = ConfigDict(
        arbitrary_types_allowed=True,
        hide_input_in_errors=True,
        extra="allow",
    )

    def model_dump_one_level(self) -> dict[str, Any]:
        return dict(self.model_extra or {})


def _state_for(
    context: Context,
    states: dict[Any, chat.SessionState],
    lock: threading.Lock,
) -> chat.SessionState:
    try:
        request = context.request_context.request
    except (AttributeError, ValueError):
        request = None
    headers = getattr(request, "headers", None)
    if headers:
        session_id = headers.get("mcp-session-id")
        if session_id:
            key: Any = session_id
        elif headers.get("mcp-protocol-version"):
            # The modern (2026-07-28) stateless Streamable HTTP path builds a
            # fresh Connection per request and has no session id, so one shared
            # key keeps the selection state across consecutive tool calls of
            # this single-user server.
            key = "streamable-http"
        else:
            key = None
        if key is not None:
            with lock:
                state = states.get(key)
                if state is None:
                    state = chat.SessionState()
                    states[key] = state
                return state
    try:
        # The SDK builds a fresh ServerSession per request; its Connection is
        # stable for the lifetime of the stdio process or SSE connection.
        connection = getattr(context.request_context.session, "_connection", None)
    except (AttributeError, ValueError):
        connection = None
    if connection is not None:
        with lock:
            state = connection.state.get("culegere_mcp_state")
            if not isinstance(state, chat.SessionState):
                state = chat.SessionState()
                connection.state["culegere_mcp_state"] = state
            return state
    try:
        key: Any = id(context.request_context.session)
    except (AttributeError, ValueError):
        key = None
    with lock:
        state = states.get(key)
        if state is None:
            state = chat.SessionState()
            states[key] = state
        return state


def build_server(
    bank_dir: Path,
    base_url: str = DEFAULT_BASE_URL,
    max_sheet_age_days: int = DEFAULT_MAX_SHEET_AGE_DAYS,
) -> MCPServer:
    """Create the read-only MCP server with the four sheet tools."""
    bank_dir = Path(bank_dir)
    base_url = base_url.rstrip("/")
    store = SheetStore(bank_dir, base_url, max_sheet_age_days=max_sheet_age_days)
    server = MCPServer(
        name="culegere",
        instructions=(
            "Culegere oferă instrumente doar pentru căutarea, selecția și salvarea "
            "de fișe din banca de exerciții. Exercițiile noi pot fi adăugate în fișă "
            "cu add_generated_exercises, dar nu sunt salvate niciodată în bancă. "
            "Banca nu poate fi modificată."
        ),
    )
    states: dict[Any, chat.SessionState] = {}
    states_lock = threading.Lock()
    execute_lock = threading.Lock()

    def _run(context: Context, name: str, arguments: dict[str, Any]) -> dict:
        state = _state_for(context, states, states_lock)
        with execute_lock:
            payload, ok = chat.execute_tool(
                state,
                bank_dir,
                name,
                arguments,
                backend=store,
                base_url=base_url,
                allowed_names=TOOL_NAMES,
            )
        if not ok:
            raise ToolError(payload["error"])
        return payload

    async def _search(_mcp_context: Context, **arguments: Any) -> dict:
        return _run(_mcp_context, "search_exercises", arguments)

    async def _select(_mcp_context: Context, **arguments: Any) -> dict:
        return _run(_mcp_context, "select_exercises", arguments)

    async def _save(_mcp_context: Context, **arguments: Any) -> dict:
        return _run(_mcp_context, "save_sheet", arguments)

    async def _export(_mcp_context: Context, **arguments: Any) -> dict:
        return _run(_mcp_context, "export_sheet", arguments)

    async def _export_answer_key(_mcp_context: Context, **arguments: Any) -> dict:
        return _run(_mcp_context, "export_answer_key", arguments)

    async def _add_generated(_mcp_context: Context, **arguments: Any) -> dict:
        return _run(_mcp_context, "add_generated_exercises", arguments)

    handlers = {
        "search_exercises": _search,
        "select_exercises": _select,
        "save_sheet": _save,
        "export_sheet": _export,
        "export_answer_key": _export_answer_key,
        "add_generated_exercises": _add_generated,
    }
    for definition in chat.mcp_tool_definitions():
        function = definition["function"]
        name = function["name"]
        tool = Tool(
            fn=handlers[name],
            name=name,
            description=function["description"],
            parameters=function["parameters"],
            fn_metadata=FuncMetadata(arg_model=_RawArguments),
            is_async=True,
            context_kwarg="_mcp_context",
        )
        server._tool_manager._tools[name] = tool
    return server


def _default_base_url(raw: str | None) -> str:
    if raw:
        return raw
    env = os.environ.get("CULEGERE_MCP_BASE_URL")
    if env and env.strip():
        return env.strip()
    return DEFAULT_BASE_URL


def get_mcp_api_key(secrets_dir: Path = Path("secrets")) -> str | None:
    """Shared connector key: env var first, then ``secrets/mcp_api_key.txt``."""
    key = os.environ.get("CULEGERE_MCP_API_KEY")
    if key and key.strip():
        return key.strip()
    key_file = Path(secrets_dir) / "mcp_api_key.txt"
    if key_file.exists():
        value = key_file.read_text(encoding="utf-8").strip()
        return value or None
    return None


async def _send_401(send: Any) -> None:
    body = json.dumps({"error": "Acces respins."}, ensure_ascii=False).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": 401,
            "headers": [
                (b"content-type", b"application/json; charset=utf-8"),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


def _api_key_middleware(app: Any, key: str) -> Any:
    """ASGI wrapper that requires ``Authorization: Bearer <key>`` for HTTP."""
    expected = f"Bearer {key}"

    async def wrapped(scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            headers = dict(scope["headers"])
            auth = headers.get(b"authorization", b"").decode("latin-1")
            if not hmac.compare_digest(auth.strip(), expected):
                await _send_401(send)
                return
        await app(scope, receive, send)

    return wrapped


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="culegere-mcp",
        description="Culegere: server MCP read-only pentru fișe din bancă",
    )
    parser.add_argument(
        "--transport",
        choices=("stdio", "sse", "streamable-http"),
        default="stdio",
        help="transportul MCP (implicit: stdio)",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="adresa de ascultare pentru SSE / streamable HTTP",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_HTTP_PORT,
        help="portul pentru SSE / streamable HTTP",
    )
    parser.add_argument(
        "--streamable-http-path",
        default=DEFAULT_STREAMABLE_HTTP_PATH,
        help="calea URL pentru transportul streamable HTTP (implicit: /mcp)",
    )
    parser.add_argument(
        "--bank",
        type=Path,
        default=Path("bank"),
        help="directorul băncii",
    )
    parser.add_argument(
        "--base-url",
        default=None,
        help="URL-ul de bază al aplicației web (sau CULEGERE_MCP_BASE_URL)",
    )
    parser.add_argument(
        "--max-sheet-age-days",
        type=int,
        default=DEFAULT_MAX_SHEET_AGE_DAYS,
        help="șterge fișele MCP mai vechi de atâtea zile la salvare (0 dezactivează)",
    )
    parser.add_argument(
        "--generate-key",
        action="store_true",
        help="afișează o cheie de acces MCP nouă și iese",
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    args = _build_parser().parse_args(argv)
    if args.generate_key:
        print(secrets.token_urlsafe(32))
        return
    server = build_server(
        args.bank,
        base_url=_default_base_url(args.base_url),
        max_sheet_age_days=args.max_sheet_age_days,
    )
    if args.transport == "sse":
        server.run(transport="sse", host=args.host, port=args.port)
    elif args.transport == "streamable-http":
        key = get_mcp_api_key()
        if not key:
            raise SystemExit(
                "Cheia de acces MCP lipsește. Setează CULEGERE_MCP_API_KEY sau "
                "creează secrets/mcp_api_key.txt (generează una cu "
                "`uv run python -m culegere.mcp --generate-key`)."
            )
        app = server.streamable_http_app(
            streamable_http_path=args.streamable_http_path, host=args.host
        )
        uvicorn.run(_api_key_middleware(app, key), host=args.host, port=args.port)
    else:
        server.run(transport="stdio")


if __name__ == "__main__":
    main()
