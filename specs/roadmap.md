# Roadmap

Detailed specs are written one step at a time.

| Step | Build                                                                                        | Done when                                                      | Status                                                                              |
| ---- | -------------------------------------------------------------------------------------------- | -------------------------------------------------------------- | ----------------------------------------------------------------------------------- |
| 0    | Test the risky parts (split, export, AI)                                                     | See `step-0.md`                                                | Done — crops accepted; Haiku 5.5 chosen; hybrid and taxonomy kept; grouping skipped |
| 1    | Core, database, roles, import of digital current-format exams with answer keys where present | The digital sample exams appear correctly in the bank          | Done — core, db, splitter, CLI; three samples imported with images and answers      |
| 2    | Web app: browse and Evaluare Națională sheets (login, editing, tags deferred)                | The teacher prints a sheet by subject and exercise number      | Done — browse demo promoted, Evaluare Națională sheets (print-ready HTML)           |
| 3    | AI ingestion (scans, old format, typed), transcription, classification                       | Scans and typed exercises are searchable by topic              | Done — AI segmentation, enrichment, typed import, search, web topics             |
| 4a   | Grade 8 manual extraction preview (`import-manual --dry-run`)                                | 1.1's 13 problems cropped correctly with a contact sheet        | Done — deterministic parser, contact sheet, 1.1/1.2 verified                        |
| 4b   | Grade 8 manual import, tagging and search                                                    | 1.1's 13 problems in the bank, tagged by topic, searchable     | Done — schema v3, manual import/merge, enrichment context, search/browse            |
| 4c   | Personalised sheets by topic                                                                 | A personalised sheet is generated from chosen topics and printed | Done — topic picker, match list, print-ready sheet                                  |
| 5    | Google Forms                                                                                 | A quiz grades itself correctly                                 | See board                                                                         |
| 6    | Website sync                                                                                 | One click brings in only new tests                             | See board                                                                         |
| 7    | Grades 5-7 and other sources                                                                 | Each is added and searchable                                   | See board                                                                         |
| 8    | MCP server or built-in agent                                                                 | A plain-language request produces a sheet                      | Done — built-in chat (`specs/step-5.md`) and external MCP server (`specs/step-7.md`) |
| 9    | Usage limits, invitations, hosting                                                           | An invited teacher generates a sheet online within their limit | See board                                                                         |

Step 0 is complete; see `specs/step-0-results.md`.
Step 1 is complete; see `specs/step-1.md`.
Step 2 is complete; see `specs/step-2.md`. Run the web app with
`uv run python -m culegere.webapp --bank bank`. Items deferred from the web app
(login/users, editing, tags/taxonomy, source metadata) are tracked in
`specs/initial_plan.md` and `specs/decisions.md`.
Step 3 is complete; see `specs/step-3.md`. Duplicate detection remains deferred.
Step 4a is complete; see `specs/step-4a.md`.
Step 4b is complete; see `specs/step-4b.md`.
Step 4c is complete; see `specs/step-4c.md`. Step 4 (4a–4c) is done; no
student trial was done. Step 5 (`specs/step-5.md`, natural-language chat) is
complete on branch `chat-sheets`; it implements the built-in agent part of
roadmap Step 8, with external MCP deferred. Step 7 (`specs/step-7.md`, external
MCP server on branch `mcp-server`) is complete and covers the external-MCP half
of roadmap Step 8; Step 8 is done. Feature `specs/step-8.md` (generate new
exercises from examples, backlog #31) is implemented on branch
`generate-exercises`. Feature `specs/step-9.md` (use transcribed text in
worksheets, backlog #32) is implemented on branch `transcribed-text-sheets`;
it is a rendering-only feature and does not change roadmap row 9 ("Usage
limits, invitations, hosting"). Feature `specs/step-10.md` (worksheet layout and
working space) is implemented: every sheet exercise is followed by a fixed
3 cm blank working area, exercise statements stay whole across page breaks
without creating empty pages, and no answer key is rendered. Feature `specs/step-11.md` (readable exercise browsing) is
implemented on branch `readable-exercise-browsing`: the source exercise list
and personalised match list are full-width feeds rendering transcriptions
inline (KaTeX) with a row-width crop image fallback. Feature `specs/step-12.md`
(polished, consistent worksheet format) is implemented: all four sheet types
render a shared header (`_sheet_header.html`) with the sheet name and exercise
count, exercises are numbered 1..N in `_sheet_entries.html`, the print CSS adds
a `@page` "page X / Y" footer, and the sheet content area gets a serif
print-oriented typeface while the app chrome keeps its system-ui stack. Feature `specs/step-13.md`
(MCP server notices when the local web app is stopped) is implemented: MCP
`save_sheet` and `export_sheet` probe `{base_url}/` (2 s timeout) before writing
or returning a URL and raise a clear Romanian error when the app is not running;
the built-in chat and search/select tools are unchanged. Feature `specs/step-14.md`
(exercise types and correct answers, schema v4) is implemented: exercises gain a
nullable `item_type` and `answer_json`, typed import/edit/generation/MCP carry
types and answers, the web app shows Romanian type badges and labels, and a
separate printable answer key ("barem") is available for chat and MCP sheets
without changing the exercise sheet. Feature `specs/step-15.md` (MCP server over
Streamable HTTP for standard chat app setup) is implemented: a third
`streamable-http` transport serves the same six tools on a single URL
`http://host:port/mcp` (default port 8100, `--streamable-http-path` defaulting
to `/mcp`), while stdio and SSE keep working unchanged. Feature `specs/step-17.md`
(login) is implemented: every bank, chat, image and sheet route (including
`/sheets/mcp/{id}` and `/images/{path}`) requires a login, via a single admin in
a `users` table (schema v5) created with `--create-admin` (fail-closed startup)
and a stateless signed session cookie; page routes 303 to a public `/login`
(200) so the MCP reachability probe keeps working, `/images/{path}` returns 404
unauthenticated, and #45's signed-URL Part B is dropped project-wide. Feature `specs/step-16.md`
(gate the MCP server connector with a shared API key) is implemented: the
Streamable HTTP transport requires `Authorization: Bearer <key>`, resolved from
`CULEGERE_MCP_API_KEY` or `secrets/mcp_api_key.txt` (compared with
`hmac.compare_digest`) via ASGI middleware that returns 401 before the MCP app
runs, fails closed when no key is configured, and adds `--generate-key` to print
a fresh `secrets.token_urlsafe(32)` key; stdio, SSE and the built-in web chat
stay ungated and the web app is unchanged.

Feature `specs/step-18.md` (UI overhaul, backlog #11) is in progress on branch
`pbi-11-ui-overhaul` (draft PR #76): shared `/static/app.css` and design tokens,
active navigation, styled controls, login integrated with the shared look,
print output (steps 10 and 12) and schema unchanged. Feature `specs/step-19.md`
(enrichment split, backlog #77 part 1) is implemented and merged (PR #83):
enrichment is split into a per-exercise `transcribe`
call (image to `{transcription_latex, choices}`, no taxonomy catalog, skipped
when a transcription already exists) and a batched, text-only `classify` call
(catalog once per batch, `--batch-size`, default 5), `--force` re-labels from
existing text and `--retranscribe` forces a new transcription, `ai_calls` gains
the `transcribe`/`classify` operations (schema v6, legacy rows preserved), and
the manual topic union and cost budget guards are unchanged. Feature `specs/step-20.md`
(taxonomy v2, backlog #77 part 2) is implemented and merged (PR #86):
the seeded `T01`–`T74` taxonomy (`specs/taxonomy.json`,
`units`/`topics` tables, `db.list_taxonomy`, `db.get_topic`, `_seed_taxonomy`)
is replaced by a file-first taxonomy loaded at runtime from
`specs/taxonomy-v2.json` by `culegere/taxonomy.py` (203 leaf topics, one taught
grade 5–8 per leaf; levels, positions, leaves and grade roll-ups derived by
walking the JSON tree, never by slicing dot codes); schema v7 drops the taxonomy
tables and rebuilds `exercise_topics` empty without a taxonomy FK, preserving
sources/exercises/exercise_images/users/ai_calls; exercises store leaf IDs only
and generic node IDs used in search, the picker, generation or `--topic` expand
to their descendant leaves; the prompt catalog becomes a compact grouped
hierarchy of leaf lines; `grade` filters (core, chat/MCP, CLI, web picker) match
exercises by leaf grades; the picker shows the new hierarchy with a class
filter, and labels render leaf names with a raw-code fallback for stale IDs.
Backlog #77 part 3 (validation trial, batch-size calibration and real
re-enrichment) is done without a step spec: the local bank was migrated to
schema v7 and its 185 exercises were re-classified with the taxonomy-v2
catalog from their existing transcriptions (classification only, text-only,
37 batches at the default batch size 5, 185/185 valid, 0 errors, $0.05674,
421 leaf links across 149 distinct leaves, no stale or old `T01`–`T74` IDs,
0 edited or untagged exercises; a 19-exercise spot-check found plausible core
labels with occasional noise tags). The production run is the calibration
evidence: the default classification batch size stays 5 (no separate
experiment script). Backlog #65 (deploy behind
a Cloudflare Tunnel with one-command updates) is done without a step spec: the
web app and key-gated MCP Streamable HTTP server run behind the tunnel, and
`sync.sh` does git pull + `uv sync` + restart. Work on the board without a step
spec yet: OAuth 2.1 for ChatGPT/Gemini MCP connectors (#73, High), extract
source figures for worksheets (#84, High), upload PDFs from the web app (#79,
High), MCP example reading (`get_exercise`, #61), in-bank exercise editing
(#58), and Google Forms (#10, blocked on Google Cloud credentials). Live
backlog status is on the board (projects/3).
