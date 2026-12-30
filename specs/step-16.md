# Step 16: Gate the MCP server connector with a shared API key

Status: Spec written

## Goal

Gate the MCP server's **Streamable HTTP** transport behind a single shared API
key (`Authorization: Bearer <key>`), so that cloud-hosted chat apps (ChatGPT,
Gemini, claude.ai, Claude custom connectors — which reach the server from the
vendor's cloud, not from the teacher's machine) can add the server as a custom
connector by URL and authenticate with a static credential, while the bank is
not open to anyone holding the endpoint URL. stdio, SSE, the six tools and the
built-in web chat keep working unchanged. The browser front — a teacher opening
sheets, images or exercises in a browser — is already login-gated by `specs/step-17.md`
(#14, DONE) and is not touched by this step.

## Context

- Backlog card: issue #45 "Gate the MCP server connector with a shared API key".
  It depends on #44 (Streamable HTTP, `specs/step-15.md`, implemented in
  `src/culegere/mcp.py`), and #65 (Cloudflare Tunnel) will later expose the
  endpoint this step secures. The #65 issue body states it must not run until
  both #14's login (step-17) and this step are in.
- The installed `mcp` SDK (`mcp>=2.4,<2.5`) has **no** built-in static-API-key
  mode. Verified facts:
  - `AuthSettings` (the `auth=` argument) is OAuth-only — its only required
    field is `issuer_url: AnyHttpUrl`, and the `token_verifier` protocol
    verifies OAuth *access tokens*. There is no "check a constant key" path.
  - `MCPServer(middleware=...)` runs a `ServerMiddleware` — `async (ctx,
    call_next)` — around every inbound *MCP message*. It can read the HTTP
    `Authorization` header (for Streamable HTTP, `ctx.request` is the Starlette
    `Request`) and veto by raising before `call_next`. But it is **provisional**
    ("the middleware signature may change in a 2.x minor release"), gates per
    *message* rather than per HTTP request, and runs only after the transport
    has accepted the connection and (for Streamable HTTP) established a
    session; a clean 401 is awkward there.
  - `MCPServer.streamable_http_app(...)` returns a Starlette app, and
    `run(transport="streamable-http", ...)` just wraps `streamable_http_app()` +
    uvicorn. We can build that app ourselves and wrap it in our own ASGI
    middleware.
- Today `main()` in `src/culegere/mcp.py` dispatches `--transport` over
  `("stdio", "sse", "streamable-http")` (argparse, `mcp.py:186`), reuses
  `--host`/`--port`/`--streamable-http-path` (defaults `127.0.0.1`, 8100
  (`DEFAULT_HTTP_PORT`, `mcp.py:42`), `/mcp` (`DEFAULT_STREAMABLE_HTTP_PATH`,
  `mcp.py:43`)), and in the `streamable-http` branch calls
  `server.run(transport="streamable-http", host=..., port=...,
  streamable_http_path=...)` (`mcp.py:236-242`). `build_server()` (`mcp.py:91`)
  is unchanged. The module docstring currently states it has "no API key"
  (`mcp.py:6`); that sentence covers *model* keys and stays true for AI, but the
  connector key added here is a new concept and the docstring needs a clarifying
  line.
- Key-storage pattern to mirror: `ai.get_chat_api_key()` resolves
  `CULEGERE_CHAT_API_KEY` first, then `secrets/chat_openrouter_api_key.txt`
  (`src/culegere/ai.py:86`); `webapp._resolve_session_secret()` (`webapp.py:58`)
  is the env → `secrets/` → generate idiom. `secrets/` is gitignored and never
  committed.
- **Relationship to login (#14/#17, DONE).** The MCP server returns URLs served
  by the **web app**: `/sheets/mcp/{sheet_id}` (and `/barem`), `/images/{path}`
  (the `src`s inside the sheet HTML), and
  `/sources/{source_id}/exercises/{exercise_id}` (the exercise `url` in
  `search_exercises` and `export_sheet` results). Step-17 already gates every one
  of those routes behind login (`webapp.py` `_require_login` /
  `_authenticated`); an unauthorised browser gets a 303 to `/login` on pages and
  a 404 on images. This step's key covers only the **machine** front (the MCP
  endpoint). The old signed-URL "Part B" that proposed a separate
  short-lived-signature policy for those routes is **dropped project-wide** (see
  `specs/decisions.md`, "Login everywhere", 2026-12-30): login already closes the
  "open from any browser" hole, so #45 must not re-open those routes.

## Scope

Included:

- A shared API-key gate on the **Streamable HTTP transport only**. A request to
  any path on that endpoint without the correct `Authorization: Bearer <key>` is
  refused with a 401 before the MCP app runs, so **no MCP session and no
  per-connection state is created** for an unauthenticated caller.
- Key storage/resolution mirroring the chat key: env var `CULEGERE_MCP_API_KEY`,
  fallback `secrets/mcp_api_key.txt`, a `--generate-key` action
  (`secrets.token_urlsafe(32)`) that is never committed, and comparison with
  `hmac.compare_digest` (never `==`).
- A `main()` change that builds the wrapped ASGI app and serves it with uvicorn,
  preserving `--transport`/`--host`/`--port`/`--streamable-http-path` and the
  step-15 default port 8100.
- Tests for: key resolution, fail-closed startup, 401 on missing/wrong key (both
  POST and SSE GET), an authorised end-to-end Streamable HTTP round-trip, and
  "stdio/SSE stay ungated". The two existing step-15 Streamable HTTP subprocess
  tests in `tests/test_step7.py` are updated to supply the key.

Out of scope / deferred:

- OAuth, and any per-user identity, roles, invitations, limits, revocation or
  password reset. There is exactly one shared key for the machine front.
  Multi-user login for people is #14 (step-17, DONE); per-teacher accounts stay
  deferred.
- The Cloudflare Tunnel, DNS, public certificate, hosted services or `sync.sh` —
  that is #65, which builds on this step's gate.
- Gating stdio or SSE. stdio is a local process handshake; SSE remains the
  LAN/locally-installed path and is left exactly as step-7/step-15 made it.
- The built-in web chat: it keeps its own `CULEGERE_CHAT_API_KEY` model and must
  not be gated by this MCP key.
- **Any web-app change.** No route, template, cookie or redirect is added or
  changed; the sheet/image/exercise routes stay login-gated exactly as step-17
  left them. The signed-URL "Part B" of the previous `step-16.md` is dropped and
  must not reappear here.
- Any change to the six tool names/schemas/handlers, `chat.py` validation,
  `sheetstore.py`, or the sheet templates.

## Design

### Shared API key (storage and resolution)

Add to `mcp.py` (the MCP-specific home; it stays `culegere.ai`-free):

```python
def get_mcp_api_key(secrets_dir: Path = Path("secrets")) -> str | None:
    key = os.environ.get("CULEGERE_MCP_API_KEY")
    if key and key.strip():
        return key.strip()
    key_file = Path(secrets_dir) / "mcp_api_key.txt"
    if key_file.exists():
        value = key_file.read_text(encoding="utf-8").strip()
        return value or None
    return None
```

- A key is generated with `secrets.token_urlsafe(32)` (ASCII URL-safe, so it is
  safe for the header and for `hmac.compare_digest`) and must never be
  committed (`secrets/` is already gitignored). Add a `--generate-key` argparse
  action that prints one fresh key and exits; it does not require a bank or a
  configured key, and normal serving never prints the key.
- Comparisons use `hmac.compare_digest`, never `==`.

### Mechanism: wrap the Streamable HTTP ASGI app

Choose **ASGI wrapping**, not `AuthSettings`/`token_verifier` (OAuth-only) and
not `MCPServer(middleware=...)`. Rationale:

1. `AuthSettings`/`token_verifier` cannot express "a single constant key" — the
   SDK's HTTP auth is OAuth access-token verification only.
2. `ServerMiddleware` gates per inbound *message*, so an unauthenticated client
   still completes the HTTP/SSE handshake and establishes a session before the
   key is ever checked; a clean 401 is awkward, and the `(ctx, call_next)`
   contract is provisional.
3. Wrapping `server.streamable_http_app(...)` in a small ASGI middleware checks
   the key *before* the MCP app runs: it rejects both `POST` (JSON-RPC) and
   `GET` (SSE stream) identically with a clean `401`, returns a short Romanian
   body, and creates no MCP session or per-connection state for an
   unauthenticated caller. uvicorn and Starlette are already runtime
   dependencies of the SDK and of the web app, so no new dependency is added.
4. The wrap is transparent for authenticated clients — `Mcp-Session-Id`,
   `initialize`/`tools/list`/`tools/call`, resubmission and the GET event stream
   behave exactly as in step-15.

The middleware expects the MCP-standard `Authorization: Bearer <key>` header and
compares it with `hmac.compare_digest`:

```python
def _api_key_middleware(app, key: str):
    expected = f"Bearer {key}"

    async def wrapped(scope, receive, send):
        if scope["type"] == "http":
            auth = dict(scope["headers"]).get(b"authorization", b"").decode("latin-1")
            if not hmac.compare_digest(auth.strip(), expected):
                await _send_401(send)  # 401 + {"error": "Acces respins."}
                return
        await app(scope, receive, send)

    return wrapped
```

`_send_401` is a tiny helper that sends `status: 401`,
`content-type: application/json`, a Romanian body (`{"error": "Acces respins."}`)
and does not echo the key.

### `main()` changes (the only code that changes)

`mcp.py` gains `import hmac`, `import secrets` and `import uvicorn` (all
standard library / already-installed; none of them trips the grep-based import
ban in `test_mcp_module_has_no_ai_or_bank_write_dependencies`). Only the
`streamable-http` branch changes; `sse` and `stdio` branches are untouched and
never call `get_mcp_api_key`:

```python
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
```

- `--generate-key` is handled in `main()` before `build_server(...)`: it prints
  `secrets.token_urlsafe(32)` and returns, binding no port and requiring no key.
- Passing `host=args.host` to `streamable_http_app` preserves the SDK's localhost
  DNS-rebinding defaults, exactly as `server.run` did in step-15.
- Failing closed (`SystemExit`) means a missing key can never silently serve an
  ungated endpoint; the key is **not** auto-generated-on-start and then
  discarded, because the operator must actually save it into their connector
  config.

### Relationship to login (#14/#17) — the browser front is unchanged

The key gate in this step is independent of the browser front. The MCP server
returns URLs the **web app** serves; step-17 already login-gates
`/sheets/mcp/{id}`(+`/barem`), `/images/{path}` and
`/sources/{sid}/exercises/{id}` (303-to-`/login` on pages, 404 on images). A
teacher handed an MCP URL opens it by logging in (not by pasting the key), and a
random holder of the URL gets the login page, not the content. This step
therefore adds **no** route, cookie, signature or web-app code, and it must not
re-open the signed-URL discussion the previous `step-16.md` carried: that policy
is dropped (`specs/decisions.md`, "Login everywhere"), and an MCP-returned link
below `{base_url}` is protected only by login.

### Unchanged transports and built-in chat

- stdio and SSE are not key-gated and require no new code path.
- The built-in web chat (`webapp.py` + `chat.py`) is untouched: it keeps its
  in-memory session backend, relative URLs and its separate
  `CULEGERE_CHAT_API_KEY`.

## Acceptance criteria

1. **Quality gates.** `uv run pytest`, `uv run ruff check` and
   `uv run ruff format --check` are clean. Sample-dependent tests still skip when
   `samples/` is absent.

2. **Key resolution.** `get_mcp_api_key()` returns the env value when
   `CULEGERE_MCP_API_KEY` is set (whitespace stripped); otherwise the
   `secrets/mcp_api_key.txt` value; otherwise `None`. A blank env value is
   ignored (falls through); an empty file yields `None`; env wins over file.

3. **Fails closed, no silent ungated serving.** With no key configured,
   `python -m culegere.mcp --transport streamable-http ...` exits non-zero and
   prints a Romanian message; no port is bound. With a key configured it starts
   normally. `--generate-key` prints a `secrets.token_urlsafe(32)`-format key,
   binds no port, and does not require a key or a bank; normal serving (stdio,
   SSE, Streamable HTTP with a key) never prints the key.

4. **Rejects without or with the wrong key.** Against a running
   `streamable-http` server with key `K`: an HTTP `POST` to `/mcp` with no
   `Authorization` → `401`; with `Authorization: Bearer wrong` → `401`; a
   `GET /mcp` (the SSE stream) without the key → `401`. The 401 body is Romanian
   ("Acces respins.") and does not echo the key. No MCP session or per-connection
   state is created by these requests (asserted at the object/state level, or by
   showing `initialize` can never complete without the key).

5. **Accepts with the key.** The same server, driven with
   `streamable_http_client(f"http://127.0.0.1:{port}/mcp",
   http_client=httpx.AsyncClient(headers={"Authorization": f"Bearer {K}"}))`
   (`http_client` is the SDK's argument for exactly this), completes
   `initialize` (`server_info.name == "culegere"`), `list_tools` (the same six
   tools, in order: `search_exercises`, `select_exercises`, `save_sheet`,
   `export_sheet`, `export_answer_key`, `add_generated_exercises`), then
   `search_exercises` → `select_exercises` → `save_sheet` → `export_sheet`,
   returning an absolute sheet URL whose snapshot exists in
   `bank/mcp_sheets/{sheet_id}.json`. This is the concrete "a cloud chat app can
   add the server as a custom connector over Streamable HTTP, supplying the key"
   check.

6. **stdio and SSE stay open.** With the key *absent* from the environment, the
   existing stdio and SSE subprocess tests (`test_stdio_transport_initialize_
   list_and_search`, `test_sse_transport_full_sequence` in `tests/test_step7.py`)
   still initialize and call tools successfully — no key required.

7. **Invariants preserved.** `mcp.py` still contains no `culegere.ai` import and
   no bank-edit/delete/hide/import call (the existing
   `test_mcp_module_has_no_ai_or_bank_write_dependencies` grep passes). `TOOL_NAMES`,
   `READER`, `DEFAULT_HTTP_PORT = 8100` and `DEFAULT_STREAMABLE_HTTP_PATH = "/mcp"`
   are unchanged. The key is never printed during normal serving; `secrets/`
   stays gitignored and `mcp_api_key.txt` must not be committed.

8. **Existing step-15 Streamable HTTP tests updated for the key; no web-app
   diff.** The two Streamable HTTP subprocess tests
   (`test_streamable_http_transport_full_sequence`, `test_streamable_http_custom_path`
   in `tests/test_step7.py`) now set `CULEGERE_MCP_API_KEY` in the subprocess
   environment (a small shared helper, mirroring `_subprocess_env`) and keep all
   their existing assertions (six tools, search URL under `base_url`,
   snapshot/URL, custom path). Their content expectations are unchanged; only the
   key setup changes. `webapp.py`, `chat.py`, `sheetstore.py` and `templates/`
   have no diff in this step's branch — the browser front remains login-gated by
   step-17, with no route, cookie or signature added.

## Open questions (confirm or change before implementation)

| Question | Proposed default |
| --- | --- |
| **Which header cloud connectors send.** | Standard `Authorization: Bearer <key>` (the MCP authentication header). Verify per-host connector docs during implementation; if some host only allows a custom fixed header name, accept that name as a *second* header, but never a `?key=` query param (that leaks the key into logs). |
| **Missing-key behaviour for `streamable-http`.** | Fail closed with a Romanian `SystemExit` (never silently serve ungated); never auto-generate-and-discard a key each start, because the operator must save the key into the connector. |
| **`--generate-key` side effect.** | Print only, never write to `secrets/mcp_api_key.txt` (writing could clobber an existing key); the operator copies the printed key to the env var or the file. |
| **Gate status code.** | `401` for both `POST` and the `GET` SSE stream, with a short Romanian body. No `404` here — that concealment belongs to the login-gated browser routes, not to the connector gate. |
| **Key rotation / multiple keys.** | Not supported this step. One shared key; rotation is manual (edit the env var/file, restart the server). |

## Dependencies

- The Step 15 Streamable HTTP work, already in `src/culegere/mcp.py`
  (`--transport streamable-http`, `--streamable-http-path`, port 8100,
  `streamable_http_client` test harness), plus the existing `MCPServer`
  `build_server()` and the six tools from `chat.py`/`mcp.py`. `main()`'s
  `streamable-http` branch (`mcp.py:236-242`) is the seam this step changes.
- `uvicorn` and Starlette (already runtime dependencies of the SDK and the web
  app); `hmac` and `secrets` are standard library. No new runtime dependency, no
  OpenRouter/chat key.
- The login work (#14 / `specs/step-17.md`, DONE) gates the browser front this
  step relies on but does not modify. #45 only depends on it conceptually (the
  returned URLs are already login-gated); it does not share code with it.
- No dependency on `culegere.ai`, the built-in chat's conversation flow, or
  `sheetstore.py`. #65 (Cloudflare Tunnel) depends on this step and on step-17
  and must not run until both are in place.
- Docs to update when built: `specs/roadmap.md` (mark the card) and the `mcp.py`
  module docstring (update the "no API key" sentence to clarify it means no
  *model* key; add the Streamable HTTP run command with the
  `CULEGERE_MCP_API_KEY` requirement). `specs/decisions.md` already records the
  login-everywhere decision that retired the signed-URL Part B.
