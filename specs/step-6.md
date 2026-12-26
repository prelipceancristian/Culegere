# Step 6: Generate new exercises from examples

Status: Proposed

## Goal

Given one or more example exercises already in the bank and a request (how many
new exercises, and how they should differ), generate new exercises on the same
theme with AI, without ever writing them to the bank, and print them through a
CLI-produced printable sheet.

## Context

- Backlog card: issue #31 "Generate new exercises from examples" (Priority
  High). Blog card #38 "Generate exercises from the chat" depends on this step
  and is deliberately out of scope here.
- Numbering note: this is the next sequential spec file (`step-6.md`) because
  the board's priority puts this card ahead of the Google Forms / Website sync /
  Grades 5–7 roadmap rows. `specs/roadmap.md` row "6 | Website sync" is a legacy
  row unrelated to this file's number; the board is the source of truth.
- Existing pieces to build on: the enrichment module (`enrichment.py`) for the
  injectable-client / cost-budget / `record_ai_call` pattern, `ai.py` for the
  OpenRouter client + prompt/validator conventions, the 74-topic taxonomy, and
  the vendored KaTeX assets already used by the web app.

## Scope

Included:

- New AI prompt and validator in `ai.py` that turns examples + a count + a prose
  request into a JSON list of generated exercises (non-empty LaTeX transcription
  + topic IDs only).
- New module `src/culegere/generation.py` with a `generate_exercises(...)`
  entry point that:
  - reads the example exercises through the core layer (admin role),
  - builds the prompt from each example's transcription (preferred) or crop
    images (fallback), plus the examples' topic union,
  - makes one AI call per request returning all requested exercises,
  - validates the response in code (never trusts the model), and
  - records the AI call and cost through `record_ai_call`, like enrichment.
- Generated exercises are **never** written to the bank: the module has no
  write path, and the result is returned as plain transient objects (LaTeX +
  topics), reused later by the chat step (#38).
- New CLI command `generate` that runs generation from
  one or more example IDs, prints the results to stdout, and optionally writes a
  printable HTML sheet.

Out of scope / deferred:

- Chat integration (`generate_exercises` chat tool, ticking generated exercises
  into a chat sheet) — that is #38.
- Saving generated exercises to the bank (see icebox idea #40). Explicitly
  impossible in this step.
- Rendering bank exercises from transcription on sheets — that is #29, and is
  not implemented here; only the *generated* (image-less) exercises are rendered
  from LaTeX on the new CLI sheet.
- Answers / answer keys for generated exercises.
- Structured ("different numbers") / difficulty knobs beyond the prose request.
- Multiple-choice generation and Google Forms export of generated exercises.

## Design

### AI prompt and validator (`ai.py`)

- `generation_prompt(taxonomy, examples, count, request) -> str` lists, for each
  example, its label, its topic names (or IDs), and either its transcription
  text or a marker like "vezi imaginea atașată #k". The prompt then asks for
  exactly `count` new exercises on the same theme, each different in the way
  described by `request`, using only topics from a closed set (see validator),
  Romanian, correct diacritics, LaTeX. Returns JSON only.
- `validate_generation(payload, valid_topic_ids, allowed_topic_ids, count)`
  requires an `exercises` list of **exactly** `count` items, each with a
  non-empty `transcription_latex` string and a non-empty `topic_ids` list whose
  IDs are all in `allowed_topic_ids` (a subset of `valid_topic_ids`). Any other
  shape raises `AIValidationError`. Topics are deduplicated per exercise.
- `allowed_topic_ids` is the union of the example exercises' topic IDs, so the
  model cannot drift to an unrelated theme.

### Generation module (`generation.py`)

- Dataclasses:
  - `GeneratedExercise` (`transcription_latex: str`, `topic_ids: list[str]`,
    `label: str`).
  - `GenerationSummary` (`examples: int`, `generated: int`, `failed: int`,
    `cost_usd: float`, `stopped_at_cost_limit: bool`).
- `generate_exercises(actor, bank_dir, example_ids, count, request, *,
  max_cost=0.25, budget=None, client=None) ->
  tuple[GenerationSummary, list[GeneratedExercise]]`:
  - requires `actor.role == "admin"` (same as enrichment);
  - loads each example with `read_exercise` (unknown / hidden → error), keeps
    bank order, deduplicates;
  - requires at least one example to be tagged, so a theme is defined; the
    `allowed_topic_ids` union must be non-empty and a subset of the taxonomy;
  - builds example content: transcription if present, else combined crop-image
    bytes (reusing the `enrichment._exercise_image_bytes` helper), else an error
    "exemplul N nu are transcriere sau imagine";
  - sends one `client.complete(prompt, images=[...])` with the image-only
    examples' bytes (in order), tracks cost via a shared `CostBudget`
    (default cap $0.25), and records the call with `operation="generate_exercises"`;
  - validates with `validate_generation`; on failure records an error and does
    not return partial results (`generated` counts only fully valid batches);
  - returns one `GeneratedExercise` per validated item, with labels
    "Exercițiu generat 1..N".
- Uses the shared import/enrichment key (not the chat key); chat (#38) will use
  the separate chat key.

### CLI (`cli.py`)

- Subcommand `generate`:
  - `--from` (int, repeatable / nargs+, required) — example exercise IDs;
  - `--count` (int, required) — how many new exercises (1..20);
  - `--request` (str, required) — how they should differ (Romanian prose);
  - `--bank` (default `bank`);
  - `--max-cost` (default 0.25);
  - `--out FILE.html` (optional) — write a printable HTML sheet;
  - `--json` (optional) — print the raw generated JSON to stdout instead of the
    human-readable listing.
- Human-readable stdout lists each generated exercise with its label, LaTeX and
  topic names; prints the cost and a note that exercises were not saved.
- `--out` writes a **self-contained** print-ready HTML file: LaTeX rendered
  with the vendored KaTeX assets (the three `static/katex/*` files are copied
  next to the output so it works offline via `file://`), with the same print CSS
  conventions as the web sheets (`page-break-inside: avoid`, A4-friendly print
  margins, source-less entries since there is no bank source).

## Acceptance criteria

1. `uv run pytest` passes (new tests use an injected `FakeClient`, never the
   network or a real key); `uv run ruff check` and
   `uv run ruff format --check` are clean; existing tests keep passing,
   sample-dependent tests still skip when `samples/` is absent.
2. `generate_exercises` with a fake client returning a valid batch returns
   exactly `count` `GeneratedExercise` objects, each with a non-empty
   `transcription_latex` and `topic_ids` ⊆ the examples' topic union; the bank's
   exercise count and content are unchanged before and after (nothing written).
3. Validation rejects: wrong number of exercises, empty transcription, empty or
   off-theme topic IDs, and unknown topic IDs — each produced as a recorded
   error with `generated == 0`, without partial results.
4. Examples with no transcription are sent as crop images (fake client records
   `images`); an example with neither transcription nor images is an error;
   unknown or hidden example IDs are an error; no tagged example is an error.
5. The module requires an admin actor; a non-admin actor raises
   `PermissionDenied`.
6. The `generate` CLI parses `--from`, `--count`, `--request`, `--bank`,
   `--max-cost`, `--out`, `--json`; with a fake client it prints the generated
   exercises (and, with `--json`, valid JSON) and exits 0.
7. `--out sheet.html` writes an HTML file that renders each generated exercise's
   LaTeX (vendored KaTeX assets copied alongside, offline), and visually follows
   the web sheets' print styling.
8. Cost tracking: the `GenerationSummary.cost_usd` reflects the fake client's
   cost and `stopped_at_cost_limit` is set when the budget is exhausted before a
   call; one `ai_calls` row exists per request with `operation =
   "generate_exercises"`.

## Open questions (confirm or change before implementation)

| Question | Proposed default |
| --- | --- |
| Entry point for this step | CLI `generate` only; chat wiring is #38. |
| Print/export path | `--out` self-contained HTML (vendored KaTeX copied alongside, opens via `file://`). Alternative: a small read-only web route reusing the chat snapshot pattern. |
| AI call granularity | One call per request returning all `count` exercises (shared example context, fewer round trips). |
| Example content | Transcription when available, else crop images; error if an example has neither. |
| Theme constraint | Generated topics restricted to the examples' topic union; at least one example must be tagged. |
| Count semantics | Exactly `count`; a batch of any other size is a validation error (no partial output). |
| Key and cost | Shared import/enrichment key, `record_ai_call` logging, `--max-cost` default $0.25 — same as enrichment. |
| Answers on generated exercises | None in this step (answers are optional project-wide). |

## Dependencies

- Existing core reads, taxonomy (`specs/taxonomy.json`), the OpenRouter client
  and the enrichment cost/record pattern.
- A bank with tagged exercises for the manual check; tests use injected fakes.
- No dependency on #29, #38, or a Google Forms integration under the proposed
  defaults.