# Step 1: core, database, roles and deterministic import

Status: Approved

## Goal

Build the core layer and SQLite bank, and import current-format digital exams
without AI. When this step is done, the three sample exams are in the bank with
their exercise images, metadata and answers where present, ready for the Step 2
web app and later AI enrichment.

## Background from Step 0

- The splitter in `experiments/step0/split.py` already produces the right
  result for the three current-format samples: 18 exercises each, letter answers
  for Subjects I/II, Subject III answer images, and merged continuation parts.
- **Hybrid model:** the cropped image is canonical; Step 3 will add transcription
  and classification. Step 1 must not call AI.
- **AI choice for Step 3:** OpenRouter with `anthropic/claude-haiku-5.5`;
  one exercise per request (grouping skipped).
- **Taxonomy draft:** `specs/taxonomy.json` (units and topics from the
  Programa școlară), pending teacher feedback. The database should be ready to
  store units/topics later without redesign.
- Step 0 verified answer handling: letter answers for I/II, Subject III image
  answers, and files without a key store empty answers without error.
- User accepted the Step 0 crops and contact sheets.

## Data model and database

SQLite database, with all database access in one module. Default bank directory:
`bank/` (not committed). The bank contains the database file, exercise image
files and copies of originals. Paths are stored relative to the bank so the bank
can be moved, and paths use `pathlib` at runtime.

### Tables (minimum)

- **`sources`**
  - `id`, `filename`, `sha256`, `page_count`, `format` (`current`),
    `original_path`, `imported_at`.
  - The original PDF is copied to `bank/originals/` and never modified.
- **`exercises`**
  - `id`, `source_id`, `subject` (1–3), `exercise_number` (1–6),
    `transcription_latex` (nullable, filled in Step 3),
    `choices_json` (nullable), `answer_kind` (`letter`/`image`/null),
    `answer_letter` (nullable), `answer_image_file` (nullable),
    `edited_by_user` (default 0), `hidden` (default 0),
    `created_at`, `updated_at`.
  - Unique constraint on `(source_id, subject, exercise_number)`.
  - `transcription_latex`, `edited_by_user` and `hidden` exist now so later
    enrichment/editing does not require a schema rewrite.
- **`exercise_images`**
  - `id`, `exercise_id`, `part` (1-based), `filename`, `page`, `bbox_x`,
    `bbox_y`, `bbox_width`, `bbox_height`.
  - Image files live under `bank/images/<source-id>/`.
- **Users and roles — deferred**
  - No `users` table, password hashing or login in this step; they arrive with
    the web app in Step 2.
  - Permission checks use a lightweight role-only actor (`admin` or `teacher`)
    passed into core operations. The CLI always acts as an admin.
- Units/topics tables are **not** required in Step 1; they arrive with AI
  enrichment in Step 3. Keep the design compatible (exercise can have several
  topics).

### Database layer

- All SQL lives in one module (for example `src/culegere/db.py`); core and CLI
  call functions from it and never issue SQL themselves.
- Use parameterized queries and explicit transactions for import.
- Database stores image filenames, not absolute paths.
- No student data is stored.

## Core operations and permissions

- Core module (for example `src/culegere/core.py`) exposes the operations used
  later by the web app, CLI and MCP server.
- Core holds permission checks. At minimum:
  - admins can import, list, edit, hide and delete exercises;
  - non-admin future teachers cannot import or edit;
  - permission checks are testable without the web app.
- Core operations needed now:
  - import an exam PDF into the bank;
  - list sources and exercises (with images and answers) for verification;
  - read one exercise with its parts and answer.
- Every operation that changes the bank takes the acting role and checks
  permission before touching the database.

## Import pipeline

Move/refactor the Step 0 splitter logic into `src/culegere/` rather than
importing from `experiments/`. The splitter becomes a core library function
(deterministic, no AI).

Import steps for one PDF:

1. Validate the file is a readable PDF.
2. Copy the original into `bank/originals/`; compute SHA-256.
3. Run the deterministic splitter (reuse Step 0 behaviour and tests).
4. Write `sources`, `exercises`, `exercise_images` rows and image files under
   `bank/images/<source-id>/`.
5. Store the answer: letter for Subjects I/II, image file for Subject III, or
   null when the file has no answer key.
6. Commit the transaction.

Repeat imports:

- Importing the same file again must not duplicate its exercises.
- Re-importing must never overwrite exercises with `edited_by_user = 1`.
- Non-edited exercises may be refreshed from the new split.
- Exercises absent from a re-split are kept, never auto-deleted.
- Keep source originals unchanged.

## CLI

Provide a small CLI for using the core before the web app exists:

```
uv run python -m culegere.cli import samples/Model_EN_2021.pdf [--bank bank]
uv run python -m culegere.cli list [--bank bank]
```

`import` prints sources/exercise counts and answer summary. `list` shows the
contents of the bank clearly enough to verify the import.

## Tests

- Unit tests for the database layer and permissions (no samples needed).
- Integration tests import all three sample files into a temporary bank; skip
  when sample files are absent. Check:
  - 18 exercises per source, 6 per subject;
  - letter answers match the Step 0 expectations;
  - Pitesti has 18 exercises and zero answers, without errors;
  - every image file exists and opens;
  - importing the same file twice does not duplicate exercises;
  - an exercise with `edited_by_user = 1` is not changed by a later import;
  - non-admin role cannot import or edit.
- The original sample files are unchanged after import.
- `uv run pytest`, `uv run ruff check`, `uv run ruff format --check` pass.

## Pass when

- The three current-format digital sample exams are imported into a fresh bank
  with the correct exercises, images and answers.
- `list` shows the three sample exams and their 18 exercises each.
- All Step 1 tests pass.
- No AI call is made during Step 1.
- Original source files are untouched and no `samples/`, `bank/`, outputs or
  secrets are committed.

## Where things go

- Code: `src/culegere/` (database layer, permissions, core, splitter, CLI).
- Tests: `tests/`.
- Bank: `bank/` (not committed).
- Step 0 experiments stay in `experiments/step0/` for reference.

## Not in this step

Web app and login UI, AI transcription/classification, scans and old format,
typed/manual ingestion, worksheet builder and sheets, Google Forms, MCP server,
duplicates/merge.

## Confirmed on approval

1. Step 1 uses no AI; all AI enrichment happens in Step 3.
2. The image remains canonical; transcription and classification are later
   enrichment fields.
3. The Step 0 splitting behaviour and answer rules are reused.
4. Users, login and password handling are deferred to Step 2; this step uses a
   role-only actor for permission checks.
5. Re-imports never remove exercises: an exercise absent from a new split is
   kept, not deleted.

## Feedback demo (after Step 1, before Step 2)

After Step 1 lands, a tiny read-only FastAPI demo shows the bank: pick a source
and browse its exercises with crops and answers. No login, no editing. It seeds
Step 2's browse view and is used to collect teacher feedback before writing the
Step 2 spec.
