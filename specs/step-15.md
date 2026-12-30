# Step 15: Connect the MCP server through standard chat app setup

Status: Spec written

## Goal

Expose the existing MCP server over the Streamable HTTP transport on a
single URL (e.g. `http://host:port/mcp`) so a chat app's connector can add it by
URL instead of hand-editing `claude_desktop_config.json`, while stdio, SSE, the
provided tools and the built-in web chat all keep working unchanged.

## Context

- Backlog card: issue #44 "Connect the MCP server through standard chat app
  setup". Today the MCP server (built in `specs/step-7.md`, branch `mcp-server`)
  is reachable only over stdio (hand-edited `claude_desktop_config.json`) or
  HTTP/SSE. Modern chat apps connect over **Streamable HTTP** on a single URL,
  from the desktop app or a vendor cloud.
- `src/culegere/mcp.py` builds one `MCPServer` in `build_server()` and starts it
  with `server.run(transport=...)`, where argparse currently restricts
  `--transport` to `("stdio", "sse")` plus `--host`/`--port` (SSE default port
  8100). `build_server()` registers the six tools and their per-connection state
  once; the transport is chosen only in `main()` — this is the seam this step
  extends.
- The installed `mcp` SDK (`mcp>=2.4,<2.5`) already supports a third transport:
  `server.run(transport="streamable-http", host=..., port=...,
  streamable_http_path="/mcp", ...)`. The SDK's `run_streamable_http_async`
  default path is `/mcp`, but its default port is **8000**, which collides with
  the default web-app port. Our CLI must therefore pass an explicit default port
  (8100, matching the existing SSE default) so the MCP server never clobbers the
  web app out of the box.
- The SDK also ships a matching test client,
  `from mcp.client.streamable_http import streamable_http_client`, used the same
  way `sse_client` is used in `tests/test_step7.py`.

## Scope

Included:

- A third `streamable-http` transport on the existing `MCPServer` built by
  `build_server()`. The server listens on one URL (`http://host:port/mcp` by
  default) through the official SDK; a chat app connector points at that URL.
- An argparse change only: extend `--transport` choices to
  `("stdio", "sse", "streamable-http")`, add `--streamable-http-path`
  (default `/mcp`), and route `main()` to
  `server.run(transport="streamable-http", host=..., port=...,
  streamable_http_path=...)` with an explicit default port.
- A new end-to-end test in `tests/test_step7.py` that drives the Streamable
  HTTP transport over a subprocess, following the existing SSE test pattern
  exactly (see "Acceptance criteria" 2).
- A README/docstring note with the new run command for URL-based connectors.

Out of scope / deferred:

- Authentication, public HTTPS and any credential handling — that is issue #45.
- A Cloudflare Tunnel or any public hosting at a domain — that is issue #65.
- The `.mcpb` desktop-extension install path (local-only; the primary direction
  is a hosted server per #45 and #65).
- Any Node bridge, any new tools, or changes to the tool surface.
- Any change to SSE/stdio internals, `chat.py` handlers or schemas,
  `sheetstore.py`, or the web-app routes/templates — the built-in web chat and
  the locally hosted `/sheets/mcp/{id}` pages stay exactly as they are.

## Design

### One server, three transports

`build_server()` is not changed: it keeps building the same `MCPServer`, the
same six tools (`search_exercises`, `select_exercises`, `save_sheet`,
`export_sheet`, `export_answer_key`, `add_generated_exercises`), the same
non-admin `READER` actor, and the same per-connection `chat.SessionState`
handling. The transport is a launch-time decision in `main()`, so tools, handlers,
permission checks and state-per-connection are byte-for-byte identical across
stdio, SSE and Streamable HTTP. Only the wire framing differs, and the SDK
provides that.

### `mcp.py` changes (the only code that changes)

- Docstring/run examples: add a Streamable HTTP command line.
- `--transport` choices become `("stdio", "sse", "streamable-http")`; default
  stays `"stdio"` (what Claude Desktop launches today).
- `--host` and `--port` are reused for both HTTP transports; update their help
  text from "SSE" to "SSE / streamable HTTP" (Romanian, with diacritics).
- Add `--streamable-http-path` (default `"/mcp"`, matching the SDK default).
- Default port: keep `DEFAULT_SSE_PORT = 8100` as the shared default (rename to
  a transport-neutral name such as `DEFAULT_HTTP_PORT` if it reads better), so
  `--transport streamable-http` binds port 8100, not the SDK's 8000, and does not
  collide with the web app at `http://127.0.0.1:8000`.
- `main()` dispatch:
  - `sse` → `server.run(transport="sse", host=args.host, port=args.port)` (unchanged);
  - `streamable-http` →
    `server.run(transport="streamable-http", host=args.host, port=args.port,
    streamable_http_path=args.streamable_http_path)`;
  - `stdio` (default) → `server.run(transport="stdio")` (unchanged).

The resulting single URL is `http://{host}:{port}{streamable_http_path}`, e.g.
`http://127.0.0.1:8100/mcp`. The SDK serves both the POST request and the GET
event stream on that same path, so a connector needs exactly this one URL.

## Acceptance criteria

1. **Existing suite stays green.** `uv run pytest`, `uv run ruff check` and
   `uv run ruff format --check` are clean; every existing `test_step7.py`
   (stdio and SSE), `test_step5.py` and `test_webapp.py` test passes with no
   expectation changes. Sample-dependent tests still skip when `samples/` is
   absent.

2. **New Streamable HTTP end-to-end test, `test_step7.py` pattern.** Launch
   `python -m culegere.mcp --transport streamable-http --host 127.0.0.1 --port
   <free> --bank <bank> --base-url <base>` as a subprocess, wait for the port
   (reusing `_wait_for_port` / `_free_port` / `_subprocess_env`), connect with
   `streamable_http_client(f"http://127.0.0.1:{port}/mcp")`, and assert:
   - `initialize` returns `server_info.name == "culegere"`;
   - `list_tools` returns exactly, in order, `search_exercises`,
     `select_exercises`, `save_sheet`, `export_sheet`, `export_answer_key`,
     `add_generated_exercises`;
   - a `search_exercises` call returns summaries with absolute URLs under
     `base_url`;
   - `select_exercises` → `save_sheet` → `export_sheet` round-trips and returns
     an absolute openable URL `{base}/sheets/mcp/{sheet_id}` whose snapshot file
     `bank/mcp_sheets/{sheet_id}.json` exists and renders on the web app route
     (200, images, "Tipărește").

3. **Custom path and default.** `--streamable-http-path` defaults to `/mcp` and,
   when overridden (e.g. `--streamable-http-path /mcp-alt`), the server serves on
   `http://127.0.0.1:{port}/mcp-alt` and a client connecting there works; the
   default `/mcp` path no longer answers.

4. **No port clash by default.** `--transport streamable-http` with no `--port`
   binds 8100 (never 8000), verified either by the command's help/behaviour or by
   asserting the URL in the default run path. The SSE default port stays 8100.

5. **Same six tools across all three transports.** The tool list served over
   Streamable HTTP is identical in name, order, description and input schema to
   stdio and SSE (the unit test `test_tool_surface_matches_chat_schemas` already
   locks the schema; the new test locks the wire list).

6. **Invariants unchanged.** The module still has no `culegere.ai` import, no
   admin actor, no bank-edit/delete/hide/import path, and no authentication or
   key handling (grep assertion, as in
   `test_mcp_module_has_no_ai_or_bank_write_dependencies`). `TOOL_NAMES` and
   `READER` are unchanged.

7. **Built-in web chat unchanged.** No diff to `chat.py`, `sheetstore.py`,
   or the web-app routes/templates; the built-in chat and `/sheets/mcp/{id}`
   keep working exactly as in `specs/step-7.md`/`step-14.md`.

## Open questions (confirm or change before implementation)

| Question | Proposed default |
| --- | --- |
| Default port for Streamable HTTP | 8100 (same as SSE), explicitly passed to `run` so the SDK's 8000 default cannot collide with the web app. |
| Streamable HTTP path flag | Add `--streamable-http-path` defaulting to `/mcp` (SDK default); no need for a separate `--sse-path` in this step. |
| README snippet | Include a one-line "add by URL" example (`http://127.0.0.1:8100/mcp`) in the module docstring / README; no connector-specific guides until #45 lands. |

## Dependencies

- The existing `mcp.py` `build_server()`, the `chat.py` handlers/schemas
  (including `export_answer_key` / `add_generated_exercises` from later steps),
  `sheetstore.py` and the `/sheets/mcp/{id}` + `/images/{path}` web-app routes.
- The installed `mcp` SDK (`>=2.4,<2.5`), which already provides the
  `streamable-http` server transport and `streamable_http_client`; no new
  runtime dependency and no OpenRouter/chat key.
- Issues #45 (authentication / public HTTPS) and #65 (Cloudflare Tunnel) build
  on this step and are **not** prerequisites for it; this step's single-URL
  endpoint is the surface they will later secure and expose.