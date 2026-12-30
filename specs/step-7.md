# Step 7: MCP server to use the bank from external chat apps

Status: Approved

## Goal

Expose the four read-only sheet tools (`search_exercises`, `select_exercises`,
`save_sheet`, `export_sheet`) as an MCP server so a teacher can build a
print-ready worksheet from the bank inside their own AI chat app (Claude
Desktop, ChatGPT, Gemini) over stdio or HTTP/SSE, and receive a URL that the
locally hosted web app renders and they print.

## Context

- Backlog card: issue #41 "MCP server to use the bank from external chat apps".
  This is the external-MCP half of the roadmap Step 8 ("MCP server or built-in
  agent"); the built-in half is already implemented as the web chat
  (`specs/step-5.md`, branch `chat-sheets`). Those four tools and their
  validation already exist and must be reused, not reimplemented.
- Existing pieces to build on: the four tool handlers and JSON schemas in
  `src/culegere/chat.py`, the read-only shelf of `core.py`
  (`search_sheet_exercises`, `read_exercise`, `list_sources`, `list_taxonomy`),
  the print-ready sheet template `_sheet_entries.html` plus its print CSS, and
  the web app's `/images/{path}` route that serves bank crop images.

## Scope

Included:

- An MCP **tool server** (not an agent). It registers the four tools, validates
  arguments, runs them against the bank, and returns results. It never runs an
  AI agent loop, never calls a model, never reads the OpenRouter/chat keys, and
  does not import `culegere.ai`. The external app (Claude Desktop, ChatGPT,
  Gemini) is the AI host that decides which tools to call.
- Reuse of the four handlers and schemas from `chat.py`, parameterised only by
  their snapshot backend, so the tool contract is identical to the built-in
  chat.
- Two transports: **stdio** (desktop apps) and **HTTP/SSE** (browser/remote
  MCP clients).
- A durable, shared sheet store on disk plus a web-app route that serves those
  sheets as print-ready pages and returns an absolute URL on save/export that
  the teacher opens later.
- Read-only enforcement: only the four tools exist; handlers use a non-admin
  actor exactly like the built-in chat.
- Built-in web chat kept working unchanged.

Out of scope / deferred:

- Any bank edit/delete/hide/import/retag/re-crop/create tool or route from the
  MCP server. These operations do not exist in the MCP tool list.
- An AI agent loop, model selection, cost caps, chat logging or any OpenRouter
  dependency inside the MCP server.
- New tools beyond the four. Persistent sheet *history/browsing UI* stays
  issue #12; this step only adds the minimal serve-the-sheet route.
- Login, users, invitations, usage limits (Step 9). Student data stays out.
- The external apps themselves: their configuration, system prompts, model
  behaviour and whether they call the tools correctly are outside our control;
  we only define and implement the tool contract.
- Google Forms, EN/personalised sheet flows, and the CLI.

## Design

### MCP server is a tool server, not an agent

State this explicitly: the MCP server is a plain tool host. It answers MCP
`initialize` / `tools/list` / `tools/call`, validates arguments in code, and
executes the four read-only handlers. It has no model client, no agent loop, no
system prompt of its own, and no API key. The external host supplies the
intelligence and the Romanian conversation; our server supplies the tools and
the bank. (We may ship a README snippet showing a suggested install config and
tool descriptions, but the host's system prompt is not our concern here.)

### Reusing the four tools

- `chat.py` currently couples the handlers to an in-memory per-browser
  `SessionState`. To reuse them, lift the argument-parsing/validation helpers
  (`_parse_arguments`, `_check_args`, `_int_list`, `_validate_ids`,
  `_selection_entries`, `_exercise_summary`, etc.) and the four tool functions
  behind a small pluggable **snapshot backend**, injected into
  `save_sheet`/`export_sheet`:
  - `backend.save(sheet_id, entries) -> None`
  - `backend.load(sheet_id) -> list[dict] | None`
  - `backend.url(sheet_id) -> str`
- `search_exercises` and `select_exercises` do not depend on the backend;
  selection stays an in-memory `chat.SessionState` per connection (identical to
  today's chat selection).
- The **default backend** for the built-in chat is the current in-memory
  `SessionState.snapshots` with relative URLs `/sheets/chat/{id}`. This makes
  the refactor behaviour-preserving: every existing `test_step5.py` /
  `test_webapp.py` test keeps passing unchanged, and `/sheets/chat/{id}` keeps
  working as before.
- The **MCP backend** is the on-disk `SheetStore` below, with absolute URLs.
- Tool JSON schemas come from `chat.tool_definitions()` unchanged: the four
  names, parameters and descriptions are identical to the web chat.

### Sheet store and URL (the key architectural risk)

The built-in chat keeps snapshots in server memory and serves them at
`/sheets/chat/{id}` from the same process. The MCP server is a **different
process** (stdio child of Claude Desktop; its own process for SSE), so a
snapshot saved there cannot rely on the web app's memory. The design is a
shared on-disk store that both the MCP server (writer) and the web app (reader +
image server) access through the one shared `--bank` directory:

- New module `src/culegere/sheetstore.py` with `SheetStore(bank_dir, base_url)`:
  - store directory `bank_dir / "mcp_sheets"`;
  - `save(sheet_id, entries)` writes the standalone snapshot — a deep copy of
    `entries` as produced today by `chat._selection_entries` (each
    `{"exercise": {...}, "source": {...}}` with bank-relative image paths) — as
    UTF-8 JSON `mcp_sheets/{sheet_id}.json`, atomically (temp file +
    `os.replace`), via `json.dumps(..., ensure_ascii=False)` and
    `read_text/write_text(encoding="utf-8")` (Windows-safe, no shell);
  - `load(sheet_id) -> entries | None`, returning `None` for a missing or
    corrupt file;
  - `url(sheet_id) -> f"{base_url.rstrip('/')}/sheets/mcp/{sheet_id}"`;
  - `sheet_id = secrets.token_urlsafe(12)` (unguessable, as in the chat).
- Because snapshots store their own copies of exercise + source data, a later
  bank edit/hide does not change an existing MCP sheet — the same standalone
  semantics decided for all sheets (see `specs/decisions.md` "Sheets").
- The web app adds a read-only route `GET /sheets/mcp/{sheet_id}` that:
  - loads `SheetStore(bank).load(sheet_id)` with **no session cookie required**
    (unlike `/sheets/chat/{id}`, so a fresh browser or another machine can open
    it);
  - renders a new `mcp_sheet.html` that extends `base.html` and reuses the
    `_sheet_entries.html` partial (title "Fișă Culegere", "Tipărește" button,
    `window.print()`, the existing `@media print` / `page-break-inside: avoid`
    rules; no "Înapoi la chat" link);
  - returns 404 for an unknown or corrupt id.
- Images inside MCP sheets keep their bank-relative paths (`images/…`) and are
  served by the existing `/images/{path}` route, so no image copying or URL
  rewriting is needed; the store stays JSON-only.
- Both processes must open the same `bank` directory: the web app serves the
  sheets and images; the MCP server writes the JSON. The MCP server never hosts
  the sheet route itself (in stdio mode it serves nothing over HTTP; in SSE
  mode it serves only the MCP transport on its own port).

### MCP tool behaviours (reused, backend-injected)

- `search_exercises`: same filters as the chat (`topic_ids` OR, optional
  `grade` 5–8 and `source_format` AND, hidden excluded, `limit` 1–50 default
  20); returns summaries with `id`, `label`, `source`, `topics`, `topic_ids`,
  `has_image`, `transcription_preview`, and a `url`. In MCP the exercise `url`
  is absolute (`{base}/sources/{source_id}/exercises/{id}`), in the chat it
  stays relative.
- `select_exercises`: `set`/`add`/`remove`/`swap` with the same atomic
  validation, hidden/unknown rejection, deduplication and bank-order result as
  the chat; selection is per connection in memory.
- `save_sheet`: requires a non-empty selection; freezes the snapshot into the
  backend store and returns `{sheet_id, count, url}` with an absolute URL.
- `export_sheet`: looks up `sheet_id` in the backend, returns
  `{sheet_id, count, url, entries}` and marks it current for the connection;
  unknown/foreign id is an error.
- Unknown tool names and malformed arguments return an MCP error (JSON-RPC
  error result) without touching the bank.

### Transport

- Use the official **`mcp` Python SDK** (`FastMCP`) rather than a hand-rolled
  JSON-RPC-MCP layer. Rationale: MCP's framing, the `initialize`/`tools/list`/
  `tools/call` handshake, SSE streaming and the small per-host compatibility
  quirks (event-stream headers, protocol/session ids, cancellation/reset
  notifications) are easy to get subtly wrong across three different hosts;
  `FastMCP` is the reference implementation and supports both stdio and
  HTTP/SSE from the same decorated handler set. It adds a runtime dependency.
- `pyproject.toml` gains `mcp` (which pulls in `pydantic`, `anyio`, `httpx`,
  `starlette`/`uvicorn` — already effectively present via FastAPI). Pin to a
  compatible range; treat the fast-moving `mcp` package as the main version
  risk.
- `mcp.py` registers the four tools via `FastMCP` tool decorators that call the
  reused handler functions; a single `main()` selects the transport:
  - `uv run python -m culegere.mcp --bank bank --base-url http://127.0.0.1:8000`
    (default: stdio transport; what Claude Desktop launches);
  - `uv run python -m culegere.mcp --transport sse --host 0.0.0.0 --port 8100
    --bank bank --base-url http://127.0.0.1:8000` (what a ChatGPT/Gemini custom
    MCP connector points at).
- One `chat.SessionState` is kept per connection (stdio process or SSE session):
  selection and "current sheet" live in memory for that connection; saved sheets
  live on disk and survive reconnects (a later `export_sheet` can re-open a
  previously saved id).

### Actor and permission model

- Every handler acts as a **non-admin** actor `core.Actor("teacher")`, exactly
  like `chat.READER` / `webapp.VIEWER`, and calls only read core functions. No
  admin actor exists in the MCP module and there is no flag to opt into one.
- The MCP tool list contains **exactly** the four names; there is no
  `edit_exercise`, `delete_exercise`, `hide_exercise`, `import_*`, `create_*` or
  tag tool or handler in `mcp.py`, and the module never imports those core write
  functions.

### Built-in chat kept unchanged

- The `chat.py` refactor is behaviour-preserving: the default snapshot backend
  remains the in-memory session store producing relative `/sheets/chat/{id}`
  URLs. No web route, template, system prompt, model/key handling or session
  flow changes; every existing chat test keeps passing without edits to its
  expectations.

## Acceptance criteria

1. **Built-in chat unchanged.** `uv run pytest`, `uv run ruff check` and
   `uv run ruff format --check` are clean; all existing `test_step5.py` and
   `test_webapp.py` tests pass with no expectation changes (chat home, model
   selector, separate key, `/sheets/chat/{id}` print page, refusal of edit/
   delete/hide tool names). Sample-dependent tests still skip when `samples/`
   is absent.

2. **Exact tool surface.** The MCP server's tool list contains exactly, in
   order, `search_exercises`, `select_exercises`, `save_sheet`, `export_sheet`
   — no other names. There is no handler registered or routable for
   `edit_exercise`, `delete_exercise`, `hide_exercise`, `import_*` or any
   tag/create tool; a `tools/call` for `delete_exercise` returns an error and a
   bank exercise-count/content snapshot taken before and after is unchanged.

3. **Non-admin actor only.** The MCP module has no admin actor and requires no
   API key: `mcp.py` must not import `culegere.ai` or `core.edit_exercise` /
   `core.hide_exercise` / `core.delete_exercise` / `core.import_pdf` (assertable
   by grep). The server answers `tools/list` with no OpenRouter or chat key
   present.

4. **Tool behaviours reuse the chat validation.** Unit tests drive the MCP tool
   handlers directly (no host): `search_exercises` filters by topic/grade/format
   and excludes hidden; `select_exercises` supports `set`/`add`/`remove`/`swap`
   and rejects unknown/hidden IDs atomically; `save_sheet` rejects an empty
   selection; `export_sheet` rejects an unknown/foreign `sheet_id` — all with
   the same results as `chat.execute_tool`.

5. **Durable store + openable/printable URL.** After `select_exercises` +
   `save_sheet`, a JSON file exists at `bank/mcp_sheets/{sheet_id}.json`, the
   returned URL equals `{base}/sheets/mcp/{sheet_id}`, and `export_sheet` with
   that id returns the same URL plus entries. Requesting that route on the web
   app (`create_app(bank)`) **without any session cookie** returns 200 with: all
   entries' images (`<img src="/images/...">`), source labels, "Tipărește",
   `window.print()`, `@media print`, and `page-break-inside: avoid`. A missing id
   returns 404. After hiding one of the exercises in the bank, the saved sheet
   still renders it (standalone snapshot).

6. **stdio transport works.** Starting the server with default (stdio) transport
   and driving the JSON-RPC handshake over its stdin/stdout (or via the `mcp`
   client harness in-process) yields a successful `initialize`, a `tools/list`
   with the four tools, and a `tools/call search_exercises` returning summaries
   from the bank.

7. **HTTP/SSE transport works.** Starting the server with `--transport sse` on a
   local port and connecting with an MCP/SSE client yields the same
   `initialize` / `tools/list` / `tools/call` result, and a full
   search → select → save → export sequence returns an absolute, openable sheet
   URL.

8. **End-to-end manual check.** With the web app running
   (`uv run python -m culegere.webapp --bank bank`) and the MCP server wired
   into at least one host (Claude Desktop over stdio, or a remote MCP client
   over SSE), a Romanian request such as "fă o fișă cu 10 exerciții despre
   fracții și ecuații pentru clasa a VII-a" produces, through the four tools, a
   reply whose sheet URL opens in a browser and prints a clean A4 sheet built
   from bank exercises. Verify the bank's exercise count/content is unchanged
   afterwards.

## Open questions (confirm or change before implementation)

| Question | Proposed default |
| --- | --- |
| Transport implementation | Official `mcp` Python SDK (`FastMCP`); add `mcp` to `pyproject.toml`. Alternative: hand-roll minimal JSON-RPC-MCP to avoid the dependency. |
| Sheet store location | `bank_dir / "mcp_sheets" / "{sheet_id}.json"` (JSON, atomic writes, UTF-8). |
| Sheet lifetime | Persist indefinitely; add an optional `--max-sheet-age-days` (default 30) applied as a lazy prune on `save`. Simple `rm bank/mcp_sheets/*.json` is the manual cleanup. |
| Sheet URL base | `--base-url` / `CULEGERE_MCP_BASE_URL`, default `http://127.0.0.1:8000`; no LAN IP auto-detection in this step (reuse `webapp._lan_ip` later if needed). |
| Who serves the sheet | The locally hosted web app, via a new `/sheets/mcp/{sheet_id}` (built-in chat keeps `/sheets/chat/{id}`). The MCP server never hosts sheets. |
| Web app must be running | Assumed already running at `base_url`; the MCP server does not auto-start it. In SSE mode the MCP server serves only the MCP transport on its own port. |
| Exercise links in search results | Absolute under `base_url` in MCP; relative in the built-in chat. |
| Snapshot backend refactor | Inject a small `save`/`load`/`url` backend into `save_sheet`/`export_sheet`; default backend = today's in-memory session store, so chat behaviour and tests are untouched. |
| MCP SDK version | Pin/constrain `mcp` (the project moves fast); treat upgrades as a deliberate change. |

## Dependencies

- New runtime dependency: `mcp` (and its `pydantic`/`anyio`/`httpx`/`starlette`
  transitive deps).
- Existing core reads + taxonomy, the `chat.py` handlers/schemas/validation, the
  `_sheet_entries.html` partial and print CSS, and the `/images/{path}` route.
- No dependency on `cuelgere.ai` / an OpenRouter or chat key, on the built-in
  chat's conversation flow, on issue #12 history/browsing, or on login/limits
  (Step 9) under the proposed defaults.