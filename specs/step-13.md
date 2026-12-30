# Step 13: MCP server notices when the local web app is stopped

Status: Spec written

## Goal

Make the MCP server check that the local web app is actually running before it
returns a sheet URL, so a stopped app produces a clear Romanian error instead of
a `http://127.0.0.1:8000/…` link that a chat host happily reports as saved.

## Context

- Backlog card: issue "MCP server notices when the local web app is stopped".
  This is a follow-up to #41 (`specs/step-7.md`, the external MCP server): that
  step decided the MCP server only *writes* sheet snapshots to
  `bank/mcp_sheets/` and returns an absolute URL under `--base-url`, while the
  web app (a different process) *serves* those snapshots at
  `/sheets/mcp/{sheet_id}`. Nothing in that flow ever checks that the web app is
  up.
- Today `save_sheet` (and `export_sheet`) over MCP unconditionally write the
  snapshot via the `SheetStore` backend and return `{sheet_id, count, url}`.
  When the web app is not running, the write still succeeds, so the host model is
  told the sheet was saved and echoes back a URL that returns a connection
  failure in the browser. The user is misled, and the host model cannot see the
  problem from the tool payload alone.
- Existing pieces to build on: `chat.py`'s `_tool_save` / `_tool_export` and the
  `SnapshotBackend` protocol (the `SessionSnapshots` default vs. the MCP
  `SheetStore`), the `mcp.py` `build_server`/`_run` glue and its `base_url`, and
  `urllib.request` (already used in `ai.py`, so no new runtime dependency). The
  built-in chat (in-memory `SessionSnapshots`, relative `/sheets/chat/{id}` URL)
  is served by the same process that saves it, so it never has this problem and
  must stay unchanged.

## Decisions (was: open questions)

| Topic | Decision |
| --- | --- |
| Where the check lives | In the MCP save/export path only. The check is a property of the MCP backend producing an absolute URL served by a separate process. The built-in chat's in-memory backend serves from its own process and is untouched. |
| Which tools check | `save_sheet` and `export_sheet`. `search_exercises` and `select_exercises` read directly from the bank on disk and never return a URL, so they keep working with the web app stopped (a useful property: a teacher can still search/browse while the app is off). |
| What "running" means | An HTTP `GET` to `{base_url}/` (the web app home) succeeding. The home route returns a session-cookie HTML page and does not require auth, so a 200 (after redirects) means the app is up. This avoids adding any new web route just for this check. |
| HTTP client | `urllib.request.urlopen` (already a dependency of `ai.py`), never `httpx`/`requests`. A short socket timeout so a stopped app fails fast instead of hanging the tool call. |
| Timeout | 2 seconds connect/read total. The app is expected to be on the same machine (`127.0.0.1` by default), so 2 s is plenty; it makes failure prompt without blocking an MCP call long. |
| What counts as a failure | Any `URLError`, `HTTPError` with a non-2xx status, or timeout: the app is treated as stopped. Only a 2xx response means it is running. |
| Order of operations | Check the app **before** writing the snapshot (and before generating a `sheet_id`), so a stopped app creates no orphan snapshot and returns no id/url. The snapshot is written only once the app is confirmed reachable. |
| Error shape | A `ToolError` (MCP error result, same path as other tool failures via `execute_tool` → `raise ToolError`), with a Romanian message that both the user and the host model can act on. |
| `export_sheet` reachability | Also checked, but only when the sheet is actually found in the store (a missing sheet still reports "not found" first, unchanged). This keeps a teacher from being handed a dead URL on a later `export_sheet` of an already-saved sheet. |
| Error message wording | Romanian, names the problem and the fix, and states explicitly the sheet was *not* saved so the host model cannot claim it was. See Design. |
| `--base-url` pointing elsewhere | The check always targets `base_url`, the same host whose URL is returned. A custom LAN/remote `base_url` therefore checks that host, which is correct. No special-casing of `127.0.0.1`. |
| No new web route | Decided against a dedicated `/health`. Probing `/` is enough, keeps the web app surface unchanged, and avoids a new outward-facing route. Revisited only if `/` later becomes heavy. |
| Configurability | `--base-url` stays the single source of truth. No new flag, no new env var, no `--no-check` escape hatch (a stale URL is worse than a clear error). |

## Scope

Included:

- A reachability check against `{base_url}/` that runs in the MCP server's
  `save_sheet` and `export_sheet` tool handlers before a URL is returned.
- A clear Romanian error (MCP error result) when the app is unreachable, telling
  the user to start the local app and stating the sheet was not saved.
- A small timeout and a short, non-retrying probe so a stopped app fails fast.
- Tests covering: stopped app → error with the right wording and no snapshot
  written; running app → `save_sheet` returns `{sheet_id, count, url}` exactly
  as today; `export_sheet` behaves the same with the app stopped or running; and
  the built-in chat path is byte-for-byte unchanged.

Out of scope / deferred:

- Auto-starting the web app from the MCP server (explicitly decided against in
  step 7; the server stays a passive tool host).
- A new `/health` or dedicated readiness route in the web app.
- Checking reachability in `search_exercises`/`select_exercises` (they read the
  bank on disk and return no URL; they keep working with the app stopped).
- Any change to the built-in chat, the `SheetStore` on-disk format, the
  `/sheets/mcp/{id}` route, or the sheet templates.
- Retrying, backoff, or caching of the probe result per call (each save/export
  probes once; the web app starts/stops rarely and the probe is cheap).
- Persistent sheet history (issue #12), login/limits (Step 9), Google Forms.

## Design

### Reachability probe

- A new small helper (in `chat.py`, next to the other tool helpers, or in a
  small dedicated function so both `_tool_save` and `_tool_export` share it),
  e.g. `_webapp_reachable(base_url) -> bool`:
  - builds `url = base_url.rstrip("/") + "/"`,
  - `urllib.request.urlopen(request, timeout=2)`, following redirects,
  - returns `True` only on a 2xx status; returns `False` on
    `urllib.error.URLError`, `HTTPError` (non-2xx), `socket.timeout`, or any
    other `OSError`.
- `base_url` is `None` in the built-in chat path; the check is guarded so it
  only runs when `base_url` is set (i.e. the MCP server, which always passes a
  `base_url`). The built-in chat never calls it and keeps its relative URL.

### save_sheet

- In `_tool_save`, when `base_url` is provided, before `_selection_entries`,
  `secrets.token_urlsafe` and `backend.save`:
  - if `not _webapp_reachable(base_url)`, `raise ToolError(...)` with the
    Romanian message below.
- If the app is reachable, proceed exactly as today: freeze `entries`, generate
  an unguessable `sheet_id`, `backend.save(...)`, return `{sheet_id, count, url}`.
- The empty-selection check stays first (a missing selection is still the more
  specific error).

### export_sheet

- In `_tool_export`, keep the `sheet_id`-lookup and "not found" error first
  (unchanged). After the sheet is found, if `base_url` is provided and the app
  is unreachable, `raise ToolError(...)` with the same message; otherwise return
  the current `{sheet_id, count, url, entries}` unchanged.

### Error message

- Romanian, correct diacritics, and explicit that nothing was saved, so the
  host model will not claim success:

  "Aplicația locală Culegere nu rulează, așa că fișa nu a fost salvată și nu am
  un link de deschis. Pornește aplicația web cu `uv run python -m culegere.webapp
  --bank bank`, apoi încearcă din nou."

- The wording is a plain string returned through the existing `ToolError`
  mechanism in `chat.execute_tool` (`{"error": …}`, `ok=False`), which `mcp.py`
  already converts into an MCP error result — no new error plumbing.

### Transport / process shape (unchanged)

- `mcp.py` keeps passing `base_url` into `execute_tool` for
  `save_sheet`/`export_sheet`. The change is confined to `chat.py`'s two tool
  functions (plus the helper) and needs no change to `build_server`, the tool
  schemas, or either transport.

## Acceptance criteria

1. **Stopped app fails clearly.** With no web app listening on `base_url`
   (default `http://127.0.0.1:8000`), an MCP `save_sheet` after a valid
   selection returns an MCP error result whose `error` text contains
   "aplicația locală", states the sheet was **not** saved, and tells the user to
   start the app (the decisive phrase "porn... aplicația" / "pornește
   aplicația"). It must contain **no** `sheet_id`, `count` or `url` in the
   payload.

2. **No snapshot written on failure.** After the failing `save_sheet` above,
   `bank/mcp_sheets/` contains no new `*.json` (snapshot count unchanged), so
   there is no orphan sheet to mistakenly open later.

3. **Running app works unchanged.** With the web app serving `base_url`, an MCP
   `save_sheet` returns `{sheet_id, count, url}` exactly as today — `url ==
   "{base_url}/sheets/mcp/{sheet_id}"`, `count` equals the selection size, and
   the snapshot file exists at `bank/mcp_sheets/{sheet_id}.json`. Retrieving the
   URL returns the printable sheet (200, entries, images, "Tipărește").

4. **export_sheet checks too.** With a previously saved `sheet_id`: while the
   app is stopped, `export_sheet` returns the same clear Romanian error and no
   URL; while the app is running, it returns `{sheet_id, count, url, entries}`
   as before. An unknown/foreign `sheet_id` still returns the existing
   "not found" error **before** any reachability check.

5. **Search/select unaffected.** With the app stopped, `search_exercises` and
   `select_exercises` still succeed (return summaries / selection) because they
   read the bank on disk and return no URL.

6. **Built-in chat unchanged.** The built-in chat (`chat.py` default
   `SessionSnapshots` backend, relative `/sheets/chat/{id}` URL) performs no
   network probe and its behaviour/tests are unchanged. `uv run pytest`,
   `uv run ruff check` and `uv run ruff format --check` are clean; the existing
   `test_step5.py` / `test_step7.py` (and step 8–12) tests still pass, with new
   `test_step13.py` tests added for the stopped/running cases; sample-dependent
   tests still skip when `samples/` is absent.

7. **Fast failure.** The probe fails within roughly its 2-second timeout when
   the app is stopped (a refused connection returns well under it), so an MCP
   call never hangs an agent turn on a silently dead host.

8. **Manual check.** Stop the web app, drive an MCP host (Claude Desktop over
   stdio, or an SSE client) through search → select → save, and confirm the
   assistant reports a clear "porn... aplicația" failure rather than claiming
   success. Start the app and repeat save → open the returned URL in a browser;
   it prints. Run the same against `export_sheet`.

## Dependencies

- #41 (`specs/step-7.md`): the `SheetStore` backend, `base_url` plumbing and the
  `/sheets/mcp/{id}` route the check targets.
- `chat.py`'s `_tool_save` / `_tool_export`, the `SnapshotBackend` protocol and
  the existing `ToolError` path in `execute_tool`; `mcp.py`'s `build_server` and
  `_run` glue.
- `urllib.request` / `urllib.error` from the standard library (already used by
  `ai.py`) — no new runtime dependency, no new web route, no schema change.
- No dependency on the built-in chat's conversation flow, on issue #12
  history/browsing, or on login/limits (Step 9).