# Step 3: AI ingestion, transcription and classification

Status: Implemented

## Goal

Use AI to import old-format/scanned exams and typed exercises, and to add
transcriptions and taxonomy topics to any exercise. When this step is done,
scans and typed exercises are in the bank and searchable by topic, and the
existing digital exercises can be enriched too.

## Decisions settled during spec review

| Topic | Decision |
|-------|----------|
| AI budget | Per-command cap, default **$0.25**. Stops before the next call once logged spend reaches the cap; the final call may overshoot slightly. Override with `--max-cost USD`. |
| Taxonomy | Use the draft `specs/taxonomy.json` as-is. Topic IDs (`T01`–`T74`) are embedded in the taxonomy file so seeding is deterministic and stable across edits. |
| Enrichment | Explicit opt-in via `--enrich` on `import` and `import-typed`. Never automatic. If the API key is missing or invalid, the command fails before any write. |
| Duplicate detection | Deferred. Not in Step 3. |
| Partial imports | Per file, all pages valid or nothing is saved to the bank. |
| Import UX | One `import` command handles current, old and scanned PDFs. Deterministic splitter runs first; AI segmentation is the fallback. The user does not choose a path. |
| Agent readiness | The import plan is structured data with a `needs_review` flag. Structured exams auto-commit; unstructured inputs stop for review. No interactive terminal prompts. |
| Manuals | The "may manuals be sent to an AI provider?" open question moves to Step 4. |

## Open questions and assumptions

- **Taxonomy review**: `specs/taxonomy.json` is still the draft pending teacher
  review. This step uses it as-is. If the taxonomy changes later, exercises can
  be reclassified.
- **Sending documents to AI**: only exam PDFs (current/old/scanned) and typed
  exercises are sent in this step. Manuals/books are Step 4.
- **Model/provider**: OpenRouter, `anthropic/claude-haiku-5.5` (decided in Step
  0). API key from `OPENROUTER_API_KEY` or `secrets/openrouter_api_key.txt`.
- **Answers for old/scanned exams**: answer columns stay empty (no AI-generated
  answers). Answers are filled only through existing deterministic rules when a
  key page is present.

## Scope

Included:

- AI segmentation of old-format and scanned exam PDFs into exercise crops,
  through a plan → validate → commit pipeline.
- AI transcription and topic classification for any exercise with images and
  for typed exercises, opt-in via `--enrich`.
- Typed-exercise import (text/LaTeX) from a JSON file, with optional
  classification via `--enrich`.
- Taxonomy units/topics stored in the database; exercises can have several
  topics. Topic IDs embedded in `specs/taxonomy.json`.
- Search exercises by topic, grade and source format (core + CLI).
- Show topics and transcriptions in the existing read-only web pages.
- AI call log with model, tokens and cost (`ai_calls` table).
- Per-page caching so a retry only pays for failed pages.
- Structured plan output with `needs_review` flag for future agent use.

Deferred/out of scope:

- Duplicate detection and merging.
- Manual tag editing, tag review UI, bank editing UI, search/filter UI.
- Manuals/books ingestion, Google Forms, personalised sheets, PDF export.
- AI-generated answers or answer checking.
- Background job queue; commands run synchronously.
- Interactive terminal prompts; only structured output.
- `--dry-run` / contact-sheet review (arrives in Step 4 for manuals).

## Import plan mechanism

Every import (deterministic or AI) produces an **import plan** — a pure-data
structure that describes what was found. The plan is validated and then
committed to the bank in one transaction. AI never writes to the bank directly.

### Plan structure (internal, not a file format)

```
Plan:
  source_hash, page_count, format ("current" | "ai_pdf" | "typed")
  needs_review: bool
  exercises: [
    {
      position, section_label (nullable),
      subject (nullable), exercise_number (nullable),
      images: [{page, bbox, continuation_of_previous}],
      answer: {kind, letter, image} | null
    }
  ]
```

### Flow

1. **Plan**: the splitter (deterministic or AI) returns a plan. AI pages are
   cached individually by file hash + page + prompt version, so retrying a
   failed page does not pay again for already-completed pages.
2. **Validate**: code checks every bbox is inside page bounds, non-empty, and
   continuation markers only follow a previous exercise. A failed page
   invalidates the whole plan — nothing is written to the bank.
3. **Commit**: all images are cropped and saved to the bank directory, then the
   source, exercises and image rows are written in one database transaction.
4. **Re-import**: SHA-256 is checked before any AI call. Identical files are
   skipped. Existing rules (never overwrite `edited_by_user`, keep orphans)
   still apply.

### `needs_review`

- `false` for structured exams (current, old, scanned) — the plan is
  auto-committed after validation.
- `true` for unstructured inputs (photos, book pages, handwritten) — the plan
  is returned as structured data but not committed. The caller (CLI, web app,
  MCP agent) decides what to do.
- In Step 3, only exams are imported, so `needs_review` is always `false` in
  practice. The flag exists in the data model so Step 4 and the MCP server can
  use it without changes.

## Database changes (schema version 2)

The schema is written directly for version 2 — no migration. An existing bank
with `user_version = 1` is not migrated; because the project is still in
demo, the bank is simply recreated from scratch (delete the `bank/` directory
and re-import). There is no data worth preserving.

- **`sources.format`** allows `current`, `ai_pdf`, `typed`. `ai_pdf` covers
  old-format and scanned PDFs segmented by AI. Existing rows stay `current`.
- **`exercises`** becomes general enough for old-format and typed exercises:
  - `subject` and `exercise_number` become nullable.
  - Add `position` (integer, order within the source) and `section_label`
    (nullable text, e.g. "Partea I").
  - The old unique constraint on `(source_id, subject, exercise_number)`
    becomes a partial unique index where both are not null.
  - `position` is an ordering column, not unique (orphaned exercises on
    re-import can leave gaps). Current-format rows get `position` filled as
    `(subject - 1) * 6 + number`.
  - EN sheets continue to use subject + number; other sources sort by
    `position`.
- **Taxonomy** seeded from `specs/taxonomy.json` (topics carry stable `T01`–`T74`
  IDs embedded in the file):
  - `units`: `id`, `grade` (5–8), `domain`, `name`, unique by grade + name.
  - `topics`: `id` (stable code from the taxonomy file), `unit_id`, `grade`,
    `name`, `position`.
  - `exercise_topics`: `exercise_id`, `topic_id`, composite primary key,
    foreign key to both tables.
- **`ai_calls`**: `id`, `at`, `operation` (`segment_page`,
  `enrich_exercise`, `classify_typed`), `model`, `source_id` (nullable),
  `exercise_id` (nullable), `page` (nullable), `prompt_tokens`,
  `completion_tokens`, `cost_usd`, `status` (`ok`/`error`), `error` (nullable).
  Source/exercise foreign keys are nullable so failed segmentation calls (no
  source yet) can still be logged.
- All SQL stays in `db.py`; seeding/reading taxonomy goes through db functions.
  Seeding runs on database creation and is idempotent (re-opening the bank does
  not re-seed).

## AI module layout

- **`src/culegere/ai.py`** — provider client independent of the bank:
  - OpenRouter HTTP call with JSON mode, 3 retries on transient network/5xx/429
    errors, no retry on 4xx auth/validation errors.
  - JSON fence stripping; token/cost estimate from response usage and hardcoded
    pricing for `anthropic/claude-haiku-5.5`.
  - Prompts and response validators for segmentation, enrichment and typed
    classification.
  - Pluggable/injectable client so tests never hit the network.
- **`src/culegere/ingestion.py`** — plan → validate → commit pipeline:
  - `plan_pdf(actor, bank_dir, pdf_path, scale, max_cost)` → returns a `Plan`
    with `needs_review: false` for exam PDFs.
  - `commit_plan(actor, bank_dir, plan)` → validates, crops images, writes the
    bank transaction.
  - `plan_typed(actor, bank_dir, json_path, max_cost)` → returns a `Plan` for a
    typed-exercise batch.
  - Caches successful AI page responses on disk keyed by file hash + page +
    prompt version.
- **`src/culegere/enrichment.py`** — orchestrates enrichment:
  - Reads exercises via core, calls `ai.py`, validates, writes results through
    core.
  - Core stays free of AI imports. New core write operations are admin-only:
    - `save_enrichment(actor, bank_dir, exercise_id, transcription_latex,
      choices, topic_ids)` — refuses to overwrite `edited_by_user=1`, replaces
      topic links in a transaction.
    - `commit_plan(...)` — writes a validated plan to the bank.
    - `record_ai_call(...)` — logs an AI call.
    - `search_exercises(...)` — search by topic/grade/format.
- Every AI response is validated before any write: unknown topic IDs, missing
  fields, bad JSON or out-of-bounds boxes are failures. They are logged in
  `ai_calls` with status `error` and leave the exercise/source unchanged.
  Failed enrichment of one exercise does not affect others.

## Ingestion pipelines

### Old-format / scanned PDFs (`ai_pdf`)

1. `import` tries the deterministic current-format splitter first. If it raises
   `UnsupportedFormat`, the PDF goes to the AI segmentation path. Other errors
   (`InvalidPDF`, corrupt files) are still reported as errors and are never
   sent to AI.
2. `core.import_pdf` stays deterministic and continues to raise
   `UnsupportedFormat`. The AI fallback lives in `ingestion.py` and is called
   by the CLI (and later the web app / MCP server).
3. SHA-256 is checked before any AI call. An already-imported file is skipped.
4. Each page is rendered to an image and sent to AI asking for exercises with
   normalised bboxes (0..1, origin top-left), `section_label`, printed number
   if any, and a continuation flag.
5. Validate: boxes inside page bounds, non-empty, sensible count. A single
   invalid page fails the whole source — nothing reaches the bank. The CLI
   reports the error with the page number.
6. Code crops each bbox from the high-resolution rendered page, saves images
   under `bank/images/<source-id>/`, and creates exercises with null
   subject/number, sequence `position`, `section_label`, and empty answers.
   Continuation crops are added as extra image parts of the same exercise.
7. Successful per-page AI responses are cached. Retrying a failed import only
   calls AI for pages not yet cached.
8. If `--enrich` is passed, enrichment runs after a successful import (one
   request per exercise). Without `--enrich`, the exercises are imported with
   no transcription or topics.

### Cost control

- Every AI command accepts `--max-cost USD` (default `0.25`).
- Before each AI call, the command sums `cost_usd` from `ai_calls` logged in
  the current process. If the sum plus an estimate for the next call would
  exceed the cap, the command stops with a message and non-zero exit code.
- The final call may overshoot the cap because actual cost is known only after
  the response.
- The cap covers segmentation pages + enrichment calls together across all
  files in one `import` invocation.
- Retries of the same logical call (network errors) are logged as one
  `ai_calls` row; only the successful attempt's usage is recorded.
- If the API key is missing when AI is needed, the command fails before any
  write with a clear error message.

### Enrichment (transcription + classification)

- Explicit opt-in: `import --enrich`, `import-typed --enrich`, or the separate
  `enrich` command.
- Applies to any exercise with images (current, `ai_pdf`) and to typed
  exercises (no image; text prompt).
- One exercise per AI request; multi-part exercises combine all part images
  vertically into one request (same approach as `classify_trial.py`).
- Prompt includes the taxonomy catalog with topic IDs and returns JSON with
  `transcription_latex`, `choices` (list or empty), and `topic_ids`.
- Validate: non-empty transcription; `topic_ids` is a non-empty list and every
  ID exists in the seeded taxonomy; `choices` is a list of strings.
- Store transcription in `transcription_latex`, choices in `choices_json`, and
  topic links in `exercise_topics`.
- Never overwrites exercises with `edited_by_user=1`. Skips hidden exercises
  by default. Skips exercises that already have transcription and topics unless
  `--force` is given (force still respects `edited_by_user`).
- `enrich` command: `uv run python -m culegere.cli enrich --bank bank
  [--source ID] [--force] [--max-cost USD]`. Resumable by skipping completed
  exercises.
- Every call, success or error, is recorded in `ai_calls`; the command prints a
  cost summary at the end.

### Typed exercises (`typed`)

- Core operation `add_typed_source(actor, bank_dir, json_path)` copies the
  JSON file to `bank/originals/`, creates a `typed` source, and inserts
  exercises with `text_latex` as their transcription (no images).
- CLI: `uv run python -m culegere.cli import-typed FILE.json --bank bank
  [--enrich] [--max-cost USD]`.
- The JSON file is a list of objects with `text_latex` (required, non-empty),
  optional `choices` (list of strings), optional `section_label`.
- The file is validated before any database write (must be valid JSON, must be
  a non-empty list, every `text_latex` must be a non-empty string).
- If `--enrich` is passed, AI classification fills `topic_ids`; the supplied
  text is already the transcription so no transcription rewrite is needed.
- Without `--enrich`, the exercises are imported with no topics.
- Re-importing the same JSON file (matching SHA-256) is skipped.
- Typed exercises are visible in browse/exercise pages by their text.

## Search and display

- `core.search_exercises(actor, bank_dir, topic_id=None, grade=None,
  source_format=None)` returns exercises with topic lists, filtering by any
  combination. `grade` filters to exercises that have at least one topic of
  that grade. Hidden exercises are excluded by default; pass
  `include_hidden=True` to include them.
- CLI: `uv run python -m culegere.cli search --bank bank [--topic T01]
  [--grade 5] [--format current|ai_pdf|typed] [--include-hidden]`. Output
  includes source filename, exercise label (section/number or position), topic
  names and a short transcription preview.
- Read-only web pages show assigned topic names on the exercise page and a
  KaTeX-rendered transcription block (with local static assets; no internet
  access needed). Source pages show topic badges per exercise. The web app can
  be shared on the local network with `--lan`.
- Sources with no subjects (`ai_pdf`, `typed`) list exercises by `position`
  and `section_label` instead of grouping by subject. The exercise page shows
  `section_label` and `position` instead of "Subiectul I/II/III".
- No search/edit UI in this step.

## CLI summary

- `import PATH ... [--bank DIR] [--scale S] [--enrich] [--max-cost USD]` —
  current PDFs via deterministic splitter; old/scanned PDFs via AI
  segmentation. Identical files skipped by SHA-256.
- `enrich [--bank DIR] [--source ID] [--force] [--max-cost USD]` — add
  transcriptions and topics to existing exercises.
- `import-typed FILE.json [--bank DIR] [--enrich] [--max-cost USD]` — import
  typed exercises from a JSON file.
- `search [--bank DIR] [--topic T01] [--grade N] [--format
  current|ai_pdf|typed] [--include-hidden]` — list exercises matching filters.
- `list [--bank DIR] [--source ID]` — unchanged; shows topics and
  transcription status for each exercise.

Existing commands keep working; existing tests for deterministic import must
not need an API key or network. Commands that need AI fail with a clear error
when no API key is available, before any write.

## Tests

- The schema is written directly as version 2. A bank created by an earlier
  step (version 1) is rejected with a clear message telling the user to delete
  `bank/` and re-import; opening a fresh or existing version 2 bank is
  idempotent. No data migration.
- Taxonomy seeding produces stable topic IDs matching those in
  `specs/taxonomy.json`; lookup and exercise-topic links work correctly.
  Seeding is idempotent.
- AI client: fake responses for valid JSON, fenced JSON, malformed JSON,
  unknown topic ID, 4xx (no retry), 429/5xx/network (retry); cost calculation
  from usage.
- Plan mechanism: plan from AI segmentation is validated (boxes in bounds,
  non-empty, sensible count); invalid page fails the whole plan with no partial
  source; continuation parts are grouped; crops are saved to the correct paths.
- Plan caching: successful pages are reused on retry; only failed pages are
  re-sent to AI.
- Enrichment: stores transcription/choices/topics and logs cost; refuses to
  overwrite `edited_by_user`; skips hidden/completed unless `--force`; handles
  typed exercises (text prompt). Failed enrichment does not affect other
  exercises.
- Typed import: validates the JSON file before any write; creates source and
  exercises; classifies when `--enrich` is given; skips already-imported files.
- Search: filters by topic, grade, format and hidden status; empty results are
  handled.
- Cost control: `--max-cost` stops before exceeding the cap; missing API key
  fails before any write; cost summary is printed after enrichment.
- CLI tests for new commands; `--enrich` and `--max-cost` flags; tests needing
  `samples/` or a real API key are skipped when absent.
- Existing tests (70 from earlier steps) keep passing. Import tests that expect
  `UnsupportedFormat` are unchanged — the AI fallback is in the CLI, not in
  `core.import_pdf`.
- Web tests: source pages for `ai_pdf` and `typed` sources render without
  subject grouping; exercise pages show `position` and `section_label`; topic
  badges appear when present; missing topics/transcription render gracefully.

## Docs

- README: new commands, API key setup, `--max-cost`, `--enrich`, taxonomy
  note, per-page caching behaviour.
- `specs/roadmap.md`: mark Step 3 done when it ships.
- `specs/decisions.md`: record schema/format decisions, cost cap ($0.25),
  enrichment opt-in, duplicate detection deferral. Move the manuals AI question
  from Step 3 to Step 4.
- `specs/taxonomy.json`: embed stable topic IDs (`T01`–`T74`).
- `specs/step-3.md`: mark implemented when done.
