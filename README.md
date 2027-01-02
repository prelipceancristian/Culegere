# Culegere

Turns Romanian maths PDFs into a tagged exercise bank, then builds worksheets and
Google Forms quizzes from it. In early development; see `specs/roadmap.md`.

## Setup

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then:

```
uv sync
uv run pytest
```

uv installs the right Python version itself.

## Sample files

PDFs in `samples/` are not stored in Git. Copy them by hand to other computers.

## Import and inspect a bank

Current-format digital exams are imported without AI:

```
uv run python -m culegere.cli import samples/Model_EN_2021.pdf --bank bank
uv run python -m culegere.cli list --bank bank
```

Old-format and scanned PDFs use AI segmentation automatically when the
deterministic splitter does not recognise the format. You need an OpenRouter key:

```
export OPENROUTER_API_KEY=...
# or create secrets/openrouter_api_key.txt

uv run python -m culegere.cli import samples/Iasi_EN_2013.pdf --bank bank
```

AI commands have a per-command cap of **$0.25** by default:

```
uv run python -m culegere.cli import samples/Iasi_EN_2013.pdf --bank bank --max-cost 0.50
```

Enrichment (transcription and topic classification) is explicit and runs in two
steps: **transcribe** (one AI call per exercise image, with no taxonomy catalog;
skipped when the exercise already has a transcription) and **classify**
(text-only, batched — the taxonomy catalog is sent once per batch, 5 exercises
per batch by default). Enrich during or after import with `--enrich` or the
separate `enrich` command:

```
uv run python -m culegere.cli import samples/Model_EN_2021.pdf --bank bank --enrich
uv run python -m culegere.cli enrich --bank bank
uv run python -m culegere.cli enrich --bank bank --source 1 --force
uv run python -m culegere.cli enrich --bank bank --batch-size 10
uv run python -m culegere.cli enrich --bank bank --retranscribe
```

`--force` re-labels completed exercises from their existing text without
transcribing them again; `--retranscribe` forces a new transcription from the
images. `--batch-size N` sets how many exercises are classified per AI request
(default 5).

Typed exercises (text/LaTeX in a JSON list) and search:

```
uv run python -m culegere.cli import-typed exercises.json --bank bank --enrich
uv run python -m culegere.cli search --bank bank --topic A1.2.b.1.1
uv run python -m culegere.cli search --bank bank --topic A1.2.b
uv run python -m culegere.cli search --bank bank --grade 5 --format typed
```

Old/scanned imports are cached per page, so if a page fails, retrying does not
pay for pages that already succeeded. A failed page rejects the whole PDF; no
partial source is added. Import and duplicate handling never merge exercises.
Duplicate detection is deferred for now.

The taxonomy is file-first: it lives in `specs/taxonomy-v2.json` (two areas,
13 domains, 36 subdomains, 79 micro-topics, 168 sub-items, 55 details and 203
leaf topics) and is loaded at runtime by `culegere/taxonomy.py`; the bank has no
taxonomy tables and nothing is seeded. Node IDs are the teacher's dot codes
(`A1.2.b.1.1`): levels, sibling order, leaves and grade roll-ups are computed by
walking the JSON tree, never by parsing the code. Exercises are tagged only with
leaf IDs; a generic node (area, domain, subdomain, micro-topic or a sub-item
with details) used in search, the picker, generation or `--topic` is a roll-up
that expands to all its descendant leaves. Every leaf carries one taught grade
(5–8); `search --grade`, the chat/MCP `grade` argument and the web picker filter
match exercises carrying any leaf of that grade. `specs/taxonomy.json`
(`T01`–`T74`) is gone. This version uses schema version 7: a version 6 bank is
migrated in place (the `units` and `topics` tables are dropped, the
`exercise_topics` links are rebuilt empty because old topic IDs are invalid,
and all other data is kept), banks created at version 2 to 5 migrate through the
same chain, while a version 1 bank must be deleted and re-imported. Optional
exercise types (`single_choice`, `multiple_choice`, `true_false`, `written`) and
answers live in `item_type` and `answer_json`.

## Manuals (grade 8)

Digital manuals are split deterministically from the PDF text layer. Preview
the crops for one section without touching the bank or calling AI:

```
uv run python -m culegere.cli import-manual samples/manuals/matematica-8-2025.pdf --section 1.1 --dry-run
```

This writes crop PNGs and a contact sheet to `out/manual-<section>/` (override
with `--out DIR`; `--scale` sets the render resolution). It extracts numbered
problems from `Probleme propuse` and `Autoevaluare`, skipping theory and worked
examples.

Import the section into the bank (without `--dry-run`):

```
uv run python -m culegere.cli import-manual samples/manuals/matematica-8-2025.pdf --section 1.1 --bank bank
```

Manual exercises have no exam subject or number; they keep the section/part and
the printed problem number (`1.1 Probleme propuse`, problem 4). Importing
another section of the same PDF adds its exercises to the same source;
re-importing a section updates images only when the exercise was not edited by
a user and keeps orphans.

Enrichment is opt-in: the lesson title is sent as context with the transcription
of each manual exercise, and classification is batched and text-only. `--topic`
attaches explicit topic IDs to every exercise of the import (kept when AI topics
are added):

```
uv run python -m culegere.cli import-manual samples/manuals/matematica-8-2025.pdf --section 1.1 --bank bank --enrich
uv run python -m culegere.cli import-manual samples/manuals/matematica-8-2025.pdf --section 1.1 --bank bank --topic A1.2.b.1
uv run python -m culegere.cli search --bank bank --format manual --topic A1.2.b.1.1
```

## Login and browse the bank

The web app requires a login with an admin account before it serves any bank,
sheet, exercise or image content. Create the admin once; the password is hashed
(PBKDF2-SHA256 with a per-user salt) and never stored or shown in the clear:

```
uv run python -m culegere.webapp --bank bank --create-admin
```

The username defaults to `admin` (override with `--admin-user NAME`). The
password is read from `CULEGERE_ADMIN_PASSWORD`, or typed interactively with
`getpass` (hidden) when that is unset. Re-running `--create-admin` for an
existing username is an error. Starting the app against a bank with no admin
fails closed: it prints a Romanian message telling you to run `--create-admin`
and exits without binding a port.

Now start the app and sign in:

```
uv run python -m culegere.webapp --bank bank
```

Then open http://127.0.0.1:8000 and log in ("Autentificare"). Every page is
behind the login, unauthenticated page requests redirect to `/login`, image
requests return 404, and **Deconectare** (logout) clears the session cookie. Pick
a source to see its exercises grouped by subject in a full-width feed, one
exercise per row: exercises with a transcription render it inline with KaTeX,
and the rest show their first crop scaled to the row width. Answers, topic
badges and the link to the full exercise page stay in each row.

To share the app with someone on the same local network:

```
uv run python -m culegere.webapp --bank bank --lan
```

This listens on `0.0.0.0` and prints a link such as
`http://192.168.1.23:8000/` that you can send to the teacher. (Equivalent to
`--host 0.0.0.0`.) The KaTeX assets are served locally; the page does not need
internet access to render maths.

## Sheet format

All four worksheet types (Evaluare Națională, personalised, chat and MCP) share
one print-ready layout. Each sheet opens with a common header (sheet name plus
the exercise count) rendered from the shared `_sheet_header.html` partial, its
exercises are numbered sequentially 1..N by the shared `_sheet_entries.html`
partial, and a CSS-generated "page X / Y" footer sits at the bottom of every
printed page. The sheet content uses a serif, print-oriented typeface while the
rest of the app keeps the system-ui stack. Answers are never rendered on sheets;
where answers exist, a separate printable answer key ("barem") is available at
`/sheets/chat/{id}/barem` and `/sheets/mcp/{id}/barem` (and through the MCP
`export_answer_key` tool).

## Evaluare Națională sheets

In the web app open **Evaluare Națională**, choose a subject (I/II/III) and an exercise
number (1–6). The sheet stacks that exercise from every source, with the source
filename below each one. Exercises with a transcription render their LaTeX text
(and choices, when present) instead of the crop image; exercises without one
keep their crop image. Every exercise is followed by a blank working area
(3 cm by default) for the student's written solution; each exercise statement
is kept whole across page breaks while the working space can flow, so no empty
pages are created. Use the **Tipărește** button or the browser's print
function (with "Save as PDF") to export; hidden exercises and answers are not
included.

## Personalised sheets

In the web app open **Fișe personalizate** (`/sheets/personalised`). The picker
shows the whole taxonomy hierarchy (area → domain → subdomain → micro-topic →
sub-item → detail) with the taught grade of every leaf; tick one or more topics
(leaves or whole groups — a group matches all its subtopics) and optionally pick
a class in the **Clasa** filter, press **Arată exercițiile**, untick any
exercises you do not want, then **Creează fișa**. The match list is a
full-width feed too: each row shows the transcription inline when present or
the first crop scaled to the row width otherwise, with the checkbox, label,
source filename and topic badges preserved. The result is a
print-ready page: use **Tipărește** or the browser's print function ("Save as
PDF") to export it. Exercises with a transcription render their LaTeX text (and
choices, when present) instead of the crop image; exercises without one keep
their crop image. Each exercise is followed by the same blank working area as
on the other sheets. Hidden exercises are skipped; manual exercises show the
source filename and section/part below each exercise (`matematica-8-2025.pdf ·
1.1 Probleme propuse`). Saving sheets/history is not built yet.

## Chat sheets (natural language)

The home page (`/`) is a Romanian chat that builds worksheets from the bank.
For example, ask for "10 exerciții cu fracții și ecuații pentru clasa a VII-a",
then reply to add, remove or swap exercises. The AI can only call read-only
tools to search, select, save and export exercises, generate new ones and export
a separate answer key; it cannot edit or delete anything in the bank, and
unrelated requests are refused.

The assistant can also generate new exercises on the same theme as bank
examples (or a topic), with a chosen count and optional instructions for how
they should differ. Generated exercises are rendered from LaTeX (with optional
choices), can be saved and printed in a sheet, and are never written to the
bank. Bank exercises with a transcription are also rendered from their LaTeX
text (and choices, when present) on chat and MCP sheets, falling back to their
crop images when no transcription exists.

Chat uses a **separate OpenRouter key** so its usage can be monitored on its
own:

```
export CULEGERE_CHAT_API_KEY=...
# or create secrets/chat_openrouter_api_key.txt
```

The existing `OPENROUTER_API_KEY` / `secrets/openrouter_api_key.txt` stays for
import and enrichment; chat does not fall back to it.

Choose the model from the dropdown in the chat page. The default allowlist is
`anthropic/claude-haiku-5.5`, `anthropic/claude-sonnet-5.5`,
`google/gemini-3.6-flash`, `google/gemini-3.1-flash-lite`,
`openai/gpt-5.4-mini` and `deepseek/deepseek-v4.1-flash`. Override or restrict
the list with a comma-separated environment variable:

```
export CULEGERE_CHAT_MODELS=anthropic/claude-haiku-5.5
```

Conversations, selections and saved sheet snapshots live in server memory per
browser session; restarting the app clears them. Persistent sheet history is
still deferred. Chat calls are not capped or logged in `ai_calls` in this
version.

## MCP server (external chat apps)

Six sheet tools are exposed as an MCP tool server, so a teacher can build a
sheet from Claude Desktop, ChatGPT, Gemini or another MCP host:
`search_exercises`, `select_exercises`, `save_sheet`, `export_sheet`,
`export_answer_key` and `add_generated_exercises`. It is a plain tool server:
no model client, no agent loop, no AI provider key and no bank-editing tools.
The web app must be running at `--base-url` to serve the saved sheets, answer
keys and images; its pages are behind the admin login.

To add new exercises over MCP, the host's model writes them (using bank examples
it reads through the tools) and passes them to `add_generated_exercises`. The
server validates them, adds them to the current sheet selection and never saves
them to the bank.

Start the web app and then the MCP server over stdio (default):

```
uv run python -m culegere.webapp --bank bank
uv run python -m culegere.mcp --bank bank --base-url http://127.0.0.1:8000
```

For a remote/browser MCP client use the HTTP/SSE transport on its own port:

```
uv run python -m culegere.mcp --transport sse --host 0.0.0.0 --port 8100 \
  --bank bank --base-url http://127.0.0.1:8000
```

For modern chat app connectors that add a server **by URL**, use the Streamable
HTTP transport and point the connector at the single URL
`http://127.0.0.1:8100/mcp`:

```
uv run python -m culegere.mcp --transport streamable-http --host 0.0.0.0 \
  --port 8100 --bank bank --base-url http://127.0.0.1:8000
```

The path defaults to `/mcp`; override it with `--streamable-http-path` (for
example `.../mcp-alt`). The host and port are shared with the SSE transport and
default to `127.0.0.1` and `8100`.

The Streamable HTTP transport is gated by one shared static API key sent as
`Authorization: Bearer <key>`. The key is read from `CULEGERE_MCP_API_KEY` or
`secrets/mcp_api_key.txt` (startup fails closed without one); generate a fresh
key with `uv run python -m culegere.mcp --generate-key`. Unauthenticated
requests get 401. SSE and stdio stay ungated.

Suggested Claude Desktop configuration (replace the paths with your checkout):

```json
{
  "mcpServers": {
    "culegere": {
      "command": "uv",
      "args": [
        "run", "--directory", "/path/to/maths-problem-creator",
        "python", "-m", "culegere.mcp",
        "--bank", "/path/to/maths-problem-creator/bank"
      ]
    }
  }
}
```

Saved MCP sheets are stored as standalone JSON snapshots in
`bank/mcp_sheets/{sheet_id}.json` and served by the web app at
`/sheets/mcp/{sheet_id}` (and its answer key at `/sheets/mcp/{sheet_id}/barem`),
both behind the admin login like every other web route. `--base-url` (or
`CULEGERE_MCP_BASE_URL`) sets the URL prefix, default
`http://127.0.0.1:8000`; `--max-sheet-age-days` (default 30, 0 disables) prunes
old snapshots on save.

## Step 0 experiments

Each part is runnable on its own and accepts paths as arguments:

```
uv run python -m experiments.step0.split [PDF ...] [--out out/step0/split]
uv run python -m experiments.step0.export [--split-dir ...] [--out ...]
uv run python -m experiments.step0.ai_trial --dry-run
uv run python -m experiments.step0.ai_trial   # needs OPENROUTER_API_KEY
uv run python -m experiments.step0.classify_trial [SOURCE ...]
```

Outputs go to `out/step0/` (not committed). The Step 0 export experiment
needs KaTeX assets separately (set `CULEGERE_KATEX_DIR`) and a Chromium browser,
installed with `uv run playwright install chromium`. Playwright is a
dependency of `uv sync`, so it is only needed for this experiment — the web app
exports sheets through the browser's own print dialog, not Playwright.

## Working with an agent

`AGENTS.md` holds the project rules, for both OpenCode and Claude Code
(`CLAUDE.md` imports it). Skills are in `.claude/skills/`:

- `implement-step`: build an approved spec
- `review-step`: check the changes against it
