# Step 5: Natural language sheets in a chat interface

Status: Implemented

## Goal

Make the web app's main page a Romanian chat where a teacher requests a
worksheet in plain language; an AI agent may only act through read-only core
tools (search, select, save, export), returns a print-ready sheet in the
conversation, and adjusts it on follow-up messages without ever editing or
deleting exercises in the bank.

## Context

- Backlog card: issue #9 "Natural language sheets in a chat interface"
  (Priority High). On `specs/roadmap.md` this corresponds to the "MCP server or
  built-in agent" row; this spec implements the **built-in web agent**. An
  external MCP server remains deferred (the issue's open question).
- Existing pieces to build on: core read/search operations, the 74-topic
  taxonomy, personalised-sheet rendering and print CSS, the OpenRouter AI client
  and model-settings pattern.
- Numbering note: this is the next sequential spec file (`step-5.md`) because
  the board's priority puts this card ahead of the Google Forms roadmap row.

## Decisions settled during spec review

| Topic | Decision |
| --- | --- |
| Chat API key | Use a **separate secret** for chat only: `CULEGERE_CHAT_API_KEY` env var or `secrets/chat_openrouter_api_key.txt`. Existing `OPENROUTER_API_KEY` / `secrets/openrouter_api_key.txt` remains for import/enrichment. No fallback from chat to the existing key, so chat usage can be monitored at key level in OpenRouter. |
| Chat models | The user can choose from an allowlist of models in the chat UI. All share the separate chat key. The list is configurable via `CULEGERE_CHAT_MODELS` (comma-separated OpenRouter model IDs), so it can be narrowed or reduced to one model later without code changes. |
| Model per message | The selected model applies to the next user message; the conversation and current sheet stay intact when switching models. Each assistant message records which model produced it. |
| Cost control | **Deferred for this step.** No per-message budget cap, no chat logging in `ai_calls`, no schema v4 migration. Keep the existing schema v3 and existing import/enrichment cost control unchanged. |
| Conversation persistence | **In memory only**, per browser session. No conversation or sheet tables; conversations and saved snapshots are lost on server restart. Persistent history stays with issue #12/login later. |
| `save` semantics | Freeze a standalone snapshot in the current chat session only; persistent sheet history/browsing stays issue #12. |

## Scope

Included:

- Web chat as the home page at `/` (Romanian, correct diacritics):
  conversation history, a **model selector** populated from the allowlist,
  message input, "Trimite" button, and a "Conversație nouă" reset action.
- Chat model allowlist: default configured list plus optional
  `CULEGERE_CHAT_MODELS` override; server-side validation of the submitted
  model; default list shown in the selector even when the env override is not
  set.
- Per-browser conversation state (opaque session cookie; server-side in-memory
  storage) holding the conversation, the current selection, saved sheet
  snapshots and the last selected model. No new database tables for
  conversations or sheets; state is lost on server restart.
- Separate chat API key helper (`ai.get_chat_api_key()` or similar) reading
  `CULEGERE_CHAT_API_KEY` or `secrets/chat_openrouter_api_key.txt`; never uses
  the shared enrichment key; missing chat key yields a friendly Romanian chat
  message and no provider call.
- New agent module (e.g. `src/culegere/chat.py`) with a strict whitelist of
  core tools:
  - `search_exercises` — find non-hidden exercises by topic IDs, optional grade
    and optional source format; returns compact exercise summaries in bank
    order.
  - `select_exercises` — set, add, remove or swap exercise IDs in the current
    selection; validates every ID through core reads.
  - `save_sheet` — freezes a standalone snapshot of the current selection for
    this conversation (metadata, source labels, images); does not touch the
    bank.
  - `export_sheet` — returns the print-ready sheet for a saved snapshot and
    makes it the sheet shown in the conversation.
- AI tool-calling support in `ai.py` via OpenRouter's OpenAI-compatible tool
  interface, with the model passed per call; injectable/fake client for tests.
- System prompt in Romanian providing the taxonomy catalogue, the four tool
  descriptions, the current selection, and the rules: build/adjust sheets from
  existing bank exercises only; politely refuse any other request (solving
  maths, general chat, creating/editing/deleting/hiding/importing/tagging
  exercises) without calling tools.
- Tool-call validation in code: unknown tool names, malformed arguments,
  unknown topic IDs, hidden/unknown exercise IDs and invalid actions are
  rejected and never executed; the error is returned to the model so it can
  recover. Tool handlers use a non-admin actor.
- Basic safety loop cap (max 6 model calls per user message) and graceful
  missing-key / provider-error / invalid-AI-response handling. No cost cap or
  chat AI-call logging in this step.
- Print-ready sheet route `/sheets/chat/{sheet_id}` rendered from the saved
  snapshot (all crop images, source labels, "Tipărește", print CSS hiding
  navigation/chat, `page-break-inside: avoid`), plus an inline sheet card in
  the conversation with a print button/link.
- Header/brand link to the chat home; existing browse and sheet pages remain
  reachable and unchanged in behaviour.
- Tests and README updates.

Out of scope / deferred:

- External MCP server exposing the same tools later.
- Persistent worksheet history/browsing saved sheets across sessions/restarts
  (issue #12). `save_sheet` is a snapshot for the current conversation only.
- Login/users/sessions with accounts and usage limits (Step 9); no ownership
  model beyond the anonymous browser session.
- Cost caps, token/cost accounting, and `ai_calls` chat logging/schema changes
  for this step.
- Any bank edit/delete/hide/import/retag/re-crop from chat; AI-generated
  exercises; difficulty/notes; answers on sheets.
- Streaming responses, background jobs, PDF file export (browser print only).
- CLI changes and changes to EN/personalised sheet flows beyond shared
  CSS/partial reuse.

## Design

### Core read operation

- Add one core multi-filter read operation, e.g.
  `core.search_sheet_exercises(actor, bank_dir, topic_ids=None, grade=None,
  source_format=None, include_hidden=False)`:
  - validates topic IDs against the taxonomy, grade 5–8 and source format
    (`current`, `ai_pdf`, `typed`, `manual`);
  - matches ANY of `topic_ids` when given; `grade` requires the exercise to have
    at least one topic of that grade; `source_format` filters the source;
  - excludes hidden exercises by default, deduplicates, orders by source import
    order then position (`source_id`, `COALESCE(position, 0)`, `id`);
  - all SQL stays in `db.py`; empty filters return all non-hidden exercises.
- Existing `list_exercises_by_topics`, `search_exercises` and personalised sheet
  behaviour stay unchanged.
- Tool handlers validate selection IDs with existing core reads
  (`read_exercise`/`search_sheet_exercises`) and reject hidden/unknown IDs.
- No sheet/conversation tables and no `ai_calls` schema change; schema stays
  v3.

### Chat model list and API key

- Default allowlist (all verified to support OpenRouter `tools` and
  `tool_choice`):
  - `anthropic/claude-haiku-5.5`
  - `anthropic/claude-sonnet-5.5`
  - `google/gemini-3.6-flash`
  - `google/gemini-3.1-flash-lite`
  - `openai/gpt-5.4-mini`
  - `deepseek/deepseek-v4.1-flash`
- `CULEGERE_CHAT_MODELS` (comma-separated) overrides the list, e.g. one model
  later. Unknown/blank entries are trimmed and validated as non-empty OpenRouter
  IDs; at least one model is required. When the override has one model the UI
  shows only it (selector may be a single option).
- The model select field on `/` lists only allowlisted models. The POST handler
  validates the submitted model against the current allowlist; a tampered or
  unknown model is rejected with a friendly Romanian error and no AI call.
- The selected model is remembered in the session for the next message; the
  conversation, current selection and saved snapshots do not reset when the
  model changes. Assistant messages display the model used.
- Chat key helper reads `CULEGERE_CHAT_API_KEY` then
  `secrets/chat_openrouter_api_key.txt`; it never reads
  `OPENROUTER_API_KEY` / `secrets/openrouter_api_key.txt`. The key is never
  shown in the UI, logs or error messages. Existing import/enrichment key
  handling stays unchanged.

### AI tool calling

- Extend `ai.py` with a chat/tool-calling method (e.g.
  `OpenRouterClient.chat(messages, tools, model=...)`) that sends
  OpenAI-compatible `messages` + `tools` to OpenRouter for the selected model,
  parses text content and `tool_calls` (`id`, `name`, JSON arguments) and
  returns the result; same retry rules as existing calls. Existing `complete`
  and prompts stay compatible. Passing a chat model ID does not require adding
  it to the enrichment `MODELS` pricing table because this step neither caps nor
  logs chat cost.
- Tool JSON schemas (names above) define:
  - `search_exercises`: `topic_ids` (optional list of known IDs; required
    unless grade/format is given), `grade` (optional 5–8), `source_format`
    (optional), `limit` (1–50, default 20). Returns total count and up to
    `limit` summaries: id, label (same format as web pages), source filename,
    topics, has-image flag and short transcription preview. Hidden excluded.
  - `select_exercises`: `action` = `set` | `add` | `remove` | `swap`;
    `exercise_ids` for set/add/remove; `remove_id` + `add_id` for swap.
    Validation is atomic for the call: unknown/hidden IDs or invalid swap leave
    the selection unchanged. Duplicates are deduplicated; `set` replaces,
    `add` ignores already selected IDs, `remove` ignores IDs not selected,
    `swap` requires `remove_id` selected and `add_id` not selected. The
    returned selection is in bank order.
  - `save_sheet`: requires a non-empty selection; freezes a new snapshot
    (exercise copies/metadata + source label + image paths) with an opaque
    `sheet_id` in the session; returns `sheet_id`, count and URL. Does not
    change the current selection or the bank.
  - `export_sheet`: `sheet_id` must belong to the current session; returns its
    URL and entries and marks it as the conversation's current sheet.
- No other tools exist. There is no tool or endpoint for editing, deleting,
  hiding, importing, re-tagging or creating exercises.
- Agent loop: system prompt + recent conversation + current selection/sheet
  info + user message; call the selected model; if it returns tool calls,
  execute them in order, append tool results, call again; stop after the model
  returns a normal assistant message or after a maximum of 6 model calls per
  user message. Tool results are treated as data, not instructions.
- No `ai_calls` row and no cost budget are created for chat calls in this step.

### Conversation state and web flow

- `GET /` renders the chat home (no redirect): conversation messages with the
  model used for assistant replies, any exported sheet inline (images + source
  labels, "Tipărește" button and link to its standalone page), the model
  selector, and the message form.
- `POST /chat` with form fields `message` and `model`:
  - gets/creates the session from an opaque cookie
    (`HttpOnly`, `SameSite=Lax`), appends the user message, runs the agent with
    the validated model, stores assistant messages/tool updates, and redirects
    back to `/` (POST/Redirect/Get).
- `POST /chat/reset` starts a new empty conversation for that session (clears
  messages, selection and saved snapshots).
- Sessions are stored in an in-memory app-level map keyed by random token, with
  a lock per session. Two browser clients have separate conversations; only
  they can open their own `/sheets/chat/{sheet_id}` (otherwise 404). No
  student data is stored.
- `/sheets/chat/{sheet_id}` is standalone print-ready HTML rendered from the
  snapshot (all images, source label `filename` or `filename · section` for
  manuals), "Tipărește" (`window.print()`), print CSS hiding nav/buttons and
  `page-break-inside: avoid`. Chat page inline sheet uses the same partial/CSS;
  print preview shows only the sheet.
- Main nav: brand links to `/`; links for "Chat", "Surse", "Evaluare
  Națională", "Fișe personalizate". Existing `/sources`, `/sheets/en`,
  `/sheets/personalised` and `/sheets/personalised/sheet` keep working.

## Acceptance criteria

1. `GET /` returns 200 with the Romanian chat UI (heading, model selector
   populated from the allowlist, message input, send button, reset action,
   hint) and does not redirect; `/sources`, `/sheets/en`,
   `/sheets/personalised` and personalised sheet generation keep working.
   Existing tests are updated only where `/` previously redirected.
2. Model allowlist: the default selector lists exactly the configured default
   models; `CULEGERE_CHAT_MODELS` overrides it (including a single-model list);
   POSTing an allowlisted model passes that model to the fake AI client and
   records it on the assistant message; POSTing an unknown/tampered model is
   rejected with a friendly Romanian message, no AI call and no selection
   change; switching model on a later message keeps the conversation, selection
   and saved snapshots.
3. Separate chat key: chat reads only `CULEGERE_CHAT_API_KEY` or
   `secrets/chat_openrouter_api_key.txt`; with only the existing
   `OPENROUTER_API_KEY`/`secrets/openrouter_api_key.txt` present, chat shows a
   friendly missing-key message and makes no provider call; the key is never
   rendered in page HTML or errors. Existing import/enrichment key behaviour is
   unchanged.
4. Core `search_sheet_exercises` returns only non-hidden exercises matching ANY
   given topic ID, AND having a topic of the given grade, AND matching the
   given source format; results are deduplicated in `(source_id, position, id)`
   order; empty filters return all non-hidden exercises; unknown topic/grade/
   format raise `ValueError`; existing core search/list functions are
   unchanged.
5. With an injected fake AI client returning a tool-call sequence for a request
   like "10 exerciții cu fracții și ecuații pentru clasa a VII-a":
   `search_exercises` is called with valid taxonomy topic IDs and grade 7, then
   `select_exercises` selects exactly 10 non-hidden exercises, `save_sheet`
   creates a snapshot, and `export_sheet` returns its URL. `POST /chat` shows
   the assistant reply and inline print-ready sheet with those 10 exercises,
   their images and source labels, and the standalone sheet page returns 200
   with "Tipărește", `window.print()`, `@media print`, `page-break-inside:
   avoid`, all images and source labels.
6. A follow-up `POST /chat` in the same session (fake AI calling
   `select_exercises` with `add`, `remove` or `swap`) changes the selection,
   and a new save/export reflects the change in the print page; the earlier
   saved snapshot remains unchanged and still renders its original entries.
   A different client session cannot see or open the first session's sheet
   (404), and `POST /chat/reset` clears conversation, selection and snapshots.
7. Unrelated requests are refused: the system prompt states the refusal rule
   and contains only the four allowed tools; a fake AI returning a polite
   Romanian refusal with no tool calls is displayed and leaves selection/sheet
   unchanged. Fake tool calls named `edit_exercise`, `delete_exercise`,
   `hide_exercise` or with unknown topic IDs/hidden exercise IDs/malformed
   arguments are rejected without execution, return an error to the model,
   and leave bank exercise count/content and selection unchanged. No edit/
   delete/import tool or route is exposed by the chat.
8. `select_exercises` supports `set`, `add`, `remove`, `swap`; rejects
   unknown/hidden IDs and invalid swaps atomically; deduplicates and returns
   selection in bank order. `save_sheet` rejects an empty selection; snapshots
   stay standalone after selection changes (and after an exercise is hidden in
   the bank); `export_sheet` rejects snapshots from another session/unknown id.
9. Missing chat key or provider error returns a friendly Romanian message in
   the chat (HTTP 200 or redirect, never 500), keeps prior state and leaves the
   form usable. Tests inject fake clients and never hit the network or require a
   real API key. No `ai_calls` rows are created and the database schema remains
   v3.
10. `uv run pytest` passes, `uv run ruff check` and `uv run ruff format --check`
    are clean; existing browse/EN/personalised tests keep passing; tests needing
    `samples/` skip when it is absent.
11. Manual check with the local bank and the separate chat key: open `/`, switch
    between models in the selector and ask for sheets in Romanian (e.g. 10
    exercises on fractions/equations for grade 7 if such topics exist in the
    bank), see the sheet and print preview on A4; reply to add/remove/swap an
    exercise and see the updated sheet; ask an unrelated maths question and get
    a polite refusal; verify the bank's exercise count/content is unchanged.
    Confirm afterwards which models to keep in the allowlist.

## Open questions (confirm or change before implementation)

| Question | Proposed default |
| --- | --- |
| Default model list | The six models in "Chat model list and API key" above (no Opus); configurable with `CULEGERE_CHAT_MODELS`, narrowable to one model after testing. |
| Model selector scope | Per message, remembered in the session; switching keeps conversation/selection/snapshots; model shown on each assistant message. |
| Separate chat key names | `CULEGERE_CHAT_API_KEY` env or `secrets/chat_openrouter_api_key.txt`; no fallback to the existing key. |
| Cost control | Deferred for this step: no chat cost cap, no `ai_calls` chat logging, schema stays v3. |
| Conversation storage | Server-side in-memory per browser cookie; lost on server restart; no DB table for chats/sheets. |
| What `save` means | Freeze a standalone snapshot in the current chat session only; persistent history stays issue #12. |
| Built-in web chat vs external MCP now | Built-in web chat only; external MCP deferred. |
| Search semantics | Topic IDs are OR; optional grade and format are AND filters; hidden excluded; results in bank order; tool limit 1–50 (default 20). |
| Sheet order and printing | Bank order as existing personalised sheets; inline in conversation plus `/sheets/chat/{sheet_id}`; browser print only. |

## Dependencies

- Existing core reads, taxonomy (`specs/taxonomy.json`), personalised sheet
  template/print CSS, OpenRouter client, and the separate chat key (needed only
  for the manual check; tests use injected fakes).
- Existing bank with exercises/topics for manual check; sample-dependent tests
  skip when `samples/` is absent.
- No dependency on issue #12 (worksheet history), Step 9 (logins/limits), or an
  external MCP server under the proposed defaults.
