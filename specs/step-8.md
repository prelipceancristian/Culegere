# Step 8: Generate new exercises from examples

Status: Implemented

## Goal

Let a teacher ask for new exercises on the same theme as one or more existing
bank exercises, and use them in a worksheet. The generated exercises are
first-class worksheet entries (they select, save, export and print like bank
exercises) but are **never written to the bank**.

## Context

- Backlog card: issue #31 "Generate new exercises from examples". This is a new
  capability on top of the built-in chat (`specs/step-5.md`, branch
  `chat-sheets`) and the external MCP server (`specs/step-7.md`, branch
  `mcp-server`).
- Existing pieces to build on: the four read-only sheet tools and their
  validation in `src/culegere/chat.py`, the standalone snapshot model
  (`_selection_entries` → `{"exercise": {...}, "source": {...}}`), the
  `SnapshotBackend` seam (in-memory for chat, `SheetStore` for MCP), the
  print-ready `_sheet_entries.html` partial, the OpenRouter client
  (`ai.OpenRouterClient.chat`), and the KaTeX auto-render already wired into
  `base.html`.
- The issue's "Done when" bullets:
  1. Given one or more example exercises and a request (how many, how they
     should differ), the tool generates new exercises on the same theme.
  2. Generated exercises can be added to a worksheet and print/export like bank
     exercises.
  3. Generated exercises are never saved to the bank.

## Decisions settled during spec review

| Topic | Decision |
| --- | --- |
| Integration | Generated exercises are **first-class selection entries** that flow through the existing `select_exercises` / `save_sheet` / `export_sheet` tools and snapshot rendering. No parallel list, no new sheet type. |
| Exposure | The generation tool is added to **both** the built-in web chat and the external MCP server. |
| Bank writes | Generation is a pure read + AI call that returns data. It never inserts, edits, hides or deletes bank rows, and never writes image files. |
| Item types | Deferred to a separate backlog issue. This step generates the same textual shape the bank already stores: a LaTeX statement plus optional `choices`, with no item-type enum and no answers. |
| AI key | Generation uses the **chat key** (`ai.get_chat_api_key`), the same key the chat agent already uses, so generation cost is monitored separately from import/enrichment. |
| Model | The model selected in the chat UI (or the MCP host's model) is passed through to the generation call, exactly as the chat agent does today. |
| Cost/logging | No `ai_calls` row and no per-call cost cap for generation in this step (consistent with the chat's current behaviour). |
| MCP generation path | The MCP server stays a key-free, model-free tool host. The external host's model writes the new exercises and passes them to an `add_generated_exercises` tool; the MCP server only validates and stores them. The built-in chat uses a single `generate_exercises` tool that calls the model through its injected client. |

## Scope

Included:

- A core generation function that reads example exercises, builds a prompt from
  their transcription/choices, calls the AI, and returns validated generated
  exercises. It never touches the bank.
- A new tool `generate_exercises` in the chat tool list, which:
  - takes example exercise IDs (or a theme/topic), a count, and optional
    variation instructions;
  - calls the core generator;
  - adds the generated exercises to the current selection as generated entries.
- A new tool `add_generated_exercises` in the MCP tool list, which takes
  already-written generated exercises (produced by the external host's model)
  and adds them to the current selection as generated entries. The MCP server
  itself never calls a model.
- Rendering of generated entries in the print-ready sheet (LaTeX text + choices
  instead of a crop image), reusing the existing KaTeX auto-render.
- The system prompt updated to describe the new tool and its rules.
- Tests and README updates.

Out of scope / deferred:

- Saving generated exercises to the bank (explicitly forbidden by the issue).
- Item types (starting with single choice, multiple choice, true/false and
  written, with room to add more later) and answer keys for generated or bank
  exercises — tracked as a separate backlog issue. This step generates only the
  existing textual shape: `text_latex` + optional `choices`.
- Extending the bank schema for item types or answers.
- Answer keys on sheets, difficulty/notes, and AI double-checking of generated
  answers (existing deferred items).
- Persistent sheet history (issue #12), login/limits (Step 9), Google Forms.

## Design

### Generated exercise shape

A generated exercise is a plain dict, never a bank row, mirroring the textual
shape the bank already stores (`transcription_latex` + `choices_json`):

```
{
  "generated": true,
  "text_latex": "…",              # the exercise statement, LaTeX + Romanian diacritics
  "choices": ["a) …", "b) …"],    # optional; present when the examples/request call for them
  "label": "Exercițiul generat 1" # display label
}
```

No item-type enum and no answer field in this step; sheets have no answer key.

### Core generation function

Add `core.generate_exercises(actor, bank_dir, *, example_ids, count,
instructions, client)` (or a sibling `generation.py` module if it grows). It:

1. Reads each example exercise with `read_exercise` (non-admin actor is fine;
   this is a read). Rejects hidden/unknown IDs.
2. Builds a prompt from the examples' `transcription_latex` (falling back to a
   note that the example is image-only) and `choices_json`, plus the requested
   `count` and `instructions`.
3. Calls `client.chat(...)` (the same OpenRouter client the chat uses) and
   parses/validates the JSON response into generated-exercise dicts.
4. Returns the list. It performs **no** bank write and no image write.

The prompt and validator live in `ai.py` alongside the existing
`enrichment_prompt` / `validate_enrichment` helpers, so they are unit-testable
with a fake client and no network.

### The `generate_exercises` tool (built-in chat)

- New tool name added to `chat.TOOL_NAMES` and `chat.tool_definitions()`.
- Arguments:
  - `example_ids` (optional list of ints) — example exercises to imitate;
  - `topic_ids` (optional list of strings) — alternative to `example_ids`: pick
    the theme from topics and let the model generate from the topic alone;
  - `count` (int, 1–10, default 1);
  - `instructions` (optional string) — how the new exercises should differ
    (e.g. "numere mai mari", "alt context", "mai dificile").
  - Exactly one of `example_ids` / `topic_ids` is required.
- Behaviour:
  - If `example_ids` is given, validate them (non-hidden, existing) and pass
    them to the core generator.
  - If `topic_ids` is given, validate them against the taxonomy and pass the
    topic names to the generator as the theme.
  - The returned generated exercises are appended to the current selection as
    generated entries (not bank IDs), and the tool returns their summaries plus
    the updated selection.

### The `add_generated_exercises` tool (MCP)

- The MCP server exposes `add_generated_exercises` instead of
  `generate_exercises`, because it has no model client. The external host's
  model writes the exercises and passes them to this tool.
- Arguments:
  - `exercises` (list of generated-exercise dicts, each with `text_latex` and
    optional `choices`).
- Behaviour: validate each dict (non-empty LaTeX, choices is a list of strings
  when present), append them to the current selection as generated entries, and
  return their summaries plus the updated selection. No model call, no bank
  write.

### Shared selection handling

- Generated entries are held in the `SessionState` alongside the bank-ID
  selection. `_selection_entries` is extended so a generated entry produces
  `{"exercise": <generated dict>}` (no source metadata), so `save_sheet` /
  `export_sheet` and the snapshot backend work unchanged.

### Rendering

- `_sheet_entries.html` gains a branch: when `entry.exercise.generated` is
  truthy, render the LaTeX statement and choices (a `<div class="transcription">`
  plus a choices list) instead of crop images; generated exercises do not show
  a source label at all. KaTeX auto-render in `base.html` already typesets the
  LaTeX.
- The generated entry has no `id`/`source_id`, so the "Deschide exercițiul" link
  is omitted for generated entries.

### System prompt and MCP

- `build_system_prompt` describes `generate_exercises` and the rule that
  generated exercises are worksheet-only and never saved to the bank.
- The MCP server registers `add_generated_exercises` (not `generate_exercises`)
  and remains a tool host with no model client and no API key. The external
  host's model writes the exercises; the tool only validates and stores them.

## Acceptance criteria

1. `core.generate_exercises` (or equivalent) reads example exercises, calls an
   injected fake client, and returns validated generated-exercise dicts; it
   performs no bank write (assertable: bank exercise count/content unchanged,
   no new image files).
2. `generate_exercises` tool: with `example_ids`, it validates the IDs and
   generates `count` exercises; with `topic_ids`, it validates the topics and
   generates from the theme; exactly one of the two is required; `count` is
   1–10; unknown/hidden example IDs and unknown topic IDs are rejected
   atomically.
3. Generated exercises become selection entries: after `generate_exercises`,
   `save_sheet` freezes a snapshot containing the generated entries, and
   `export_sheet` returns them; the print page renders their LaTeX statement and
   choices when present (no crop image, no "Deschide exercițiul" link) and
   typesets the maths via KaTeX.
4. Generated exercises are never in the bank: after a full
   generate → select → save → export flow, the bank's exercise count and content
   are unchanged and no `images/` files were created.
5. The built-in chat tool list contains the five tools (the four existing plus
   `generate_exercises`); the MCP server tool list contains the four existing
   tools plus `add_generated_exercises` (not `generate_exercises`). The MCP
   server still has no model client, no API key, and no bank-editing tools.
6. `uv run pytest`, `uv run ruff check` and `uv run ruff format --check` are
   clean; existing chat/MCP/webapp tests pass unchanged; sample-dependent tests
   skip when `samples/` is absent.

## Open questions (confirm or change before implementation)

| Question | Proposed default |
| --- | --- |
| Generation module location | `core.generate_exercises` with prompt/validator in `ai.py`; split into `generation.py` only if it grows. |
| `topic_ids`-only generation | Allow generating from a topic alone (no example) as a convenience; default yes. |
| `count` bounds | 1–10, default 1. |
| Item types | Separate backlog issue, with an extensible type set (initial: single choice, multiple choice, true/false, written); this step generates `text_latex` + optional `choices` only. |

## Dependencies

- Existing core reads (`read_exercise`, `list_taxonomy`), the chat tool
  handlers/validation and `SnapshotBackend` seam, the `_sheet_entries.html`
  partial and KaTeX auto-render, and the OpenRouter chat client + chat key.
- No dependency on the bank schema, on `culegere.ai`'s enrichment key, on
  issue #12 history, or on login/limits (Step 9).