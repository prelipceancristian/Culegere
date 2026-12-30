# Step 14: Exercise types and correct answers

Status: Spec written

## Goal

Give every exercise an explicit, extensible type — initially single choice,
multiple choice, true/false and written solution — record which answers are
correct, let generated exercises be requested with a type and correct answer,
and show the type (and, on answer keys, the correct answers) on sheets and in
the web app.

## Context

- Backlog card: "Exercise types". This depends on #31 "Generate new exercises
  from examples" (`specs/step-8.md`, branch `generate-exercises`), which already
  produces generated exercises as `{text_latex, choices}` dicts and deferred
  "item types and answers" to this card.
- Today an exercise has a statement (`transcription_latex`), optional
  `choices_json`, and an optional exam answer key captured as `answer_kind`
  (`letter`/`image`) + `answer_letter` + `answer_image_file`. There is **no
  type field** and **no general way to mark which choice(s) are correct** or to
  record a true/false or written answer. `answer_kind` only models the
  letter/image answer of a current-format exam; `answer_letter` is a single
  letter (subjects I/II only), not "which choices are correct".
- Sheets never render answers (decided in `specs/decisions.md`, 2026-12-26
  "Worksheet working space": "Sheets never render answers"). The web app shows
  the answer only on the exercise detail page and the source list.
- Existing pieces to build on: the `exercises` table and its
  `update_exercise_fields` / `EXERCISE_FIELDS` / `EDITABLE_FIELDS` plumbing
  (`db.py`, `core.py`), `core.edit_exercise` and `core.save_enrichment`, the
  typed import path (`validate_typed_json` → `plan_typed`, which currently keeps
  only `text_latex`, `choices`, `section_label`), the generation path
  (`generation.generate_exercises`, `ai.generation_prompt`, `ai.validate_generation`,
  `chat._tool_generate` / `_tool_add_generated` / `_normalize_generated`), the
  sheet rendering partial `_sheet_entries.html`, and the exercise/source
  templates.
- The issue's "Done when" bullets:
  1. Exercises have an explicit type from an extensible set: initially single
     choice, multiple choice, true/false and written solution.
  2. Choice and true/false exercises can record which answers are correct.
  3. Generated exercises can be requested with a chosen type and an answer.
  4. Sheets and the web app show the type correctly, and answer keys can include
     the correct answers.

## Decisions (was: open questions)

| Topic | Decision |
| --- | --- |
| Type vocabulary | Four stable string codes, extensible: `single_choice`, `multiple_choice`, `true_false`, `written`. The vocabulary lives in one constant (e.g. `EXERCISE_TYPES`) so adding a type later is a one-line extension, not a schema change. |
| Where the type lives | A new nullable `item_type TEXT` column on `exercises` holding one of the four codes. **Nullable with no default**, so existing imported exercises stay "untyped" and the current exam flows (which never set a type) are unaffected. There is no CHECK constraint, because the set is meant to grow; validation against `EXERCISE_TYPES` happens in code at the write boundaries. |
| Existing `answer_*` fields | Left as-is. They keep modelling the exam answer key (letter/image) for current-format exams. This step adds a **separate, type-agnostic** answer representation for the typed feature and does not migrate or reinterpret the old fields. |
| General "correct answer" shape | One new nullable `answer_json TEXT` column holding a JSON object keyed by the exercise type: `single_choice` → `{"letter": "b"}`; `multiple_choice` → `{"letters": ["a", "c"]}`; `true_false` → `{"value": true}`; `written` → `{"text": "..."}` (the model answer, optional). `answer_json` is `NULL` when there is no answer (answers stay optional, per the "Answers" decision). |
| Why JSON, not columns | One `answer_json` column keeps the schema stable as types and their answer shapes grow, avoiding a proliferation of `answer_*` columns. Code validates the object against the exercise's `item_type` at write time and again at read time (leniently, so a corrupt value renders as "no answer" rather than crashing). |
| Choice letters | Single/multiple choice answers reference choices by their `a)`/`b)`/`c)` letter. The letter is parsed from the leading `^([a-z])\\)` of each choice string (the existing convention in `choices_json`); an answer letter that does not match any choice is rejected at write time. |
| `answer_json` vs exam answers for choice/tf | For a typed single/multiple/true-false exercise, `answer_json` is the single source of correct answers used in answer keys. The old `answer_letter` remains valid for current-format exams but is **not** merged into `answer_json` automatically (no ambiguity about which representation wins). |
| Schema version | Bumped to v4 with a forward migration from v3 (`ALTER TABLE exercises ADD COLUMN item_type TEXT` and `ADD COLUMN answer_json TEXT`). Both new columns are nullable so the migration is cheap and preserves every existing row and its `edited_by_user` flag. |
| Typed import | `validate_typed_json` / `plan_typed` accept optional `item_type` and `answer` on each item, validated against `EXERCISE_TYPES`, and carry them into the plan. The typed JSON answer uses the same `answer_json` shapes (a `letter`, `letters`, `value`, or `text` depending on type). |
| Editable fields | `item_type` and `answer_json` join `EXERCISE_FIELDS` (so `db.update_exercise_fields` admits them) and `EDITABLE_FIELDS` (so `core.edit_exercise` accepts them). Editing a type/answer still sets `edited_by_user = 1`. |
| Generation pick the type | `chat.generate_exercises` (and the core generator) gain an optional `item_type` argument (one of `EXERCISE_TYPES`) plus an optional `answer` for the generated set; the prompt is extended so the model returns each exercise with an explicit `item_type` and, when requested, an `answer`. Generated exercises asked **without** a type keep the current free-form behaviour (type omitted), so step-8 behaviour is preserved when the caller does not care. |
| Generated answer validation | `ai.validate_generation` returns `item_type` (when present) and `answer` (when present), validated against `EXERCISE_TYPES` and the type's answer shape. `chat._normalize_generated` / `_append_generated` carry `item_type` and `answer` onto the generated entry dict so they reach the sheet snapshot. |
| MCP path | `add_generated_exercises` accepts optional `item_type` and `answer` per exercise (same shapes), validated in `_normalize_generated`. The MCP server stays a key-free, model-free tool host; the external host's model writes the type/answer. |
| Answer keys on sheets | A new, separate answer-key rendering path (opt-in, never on the exercise sheet itself). Details in Design; the exercise sheet stays "never render answers". |
| Answer-key output for choice/tf | On an answer key, a single/multiple/true-false exercise shows its correct answer as resolved text ("Răspuns corect: b)" / "a), c)" / "Adevărat"), and a written exercise shows its `text` answer. An untyped exercise or one with no answer shows "—". |
| Roman interface labels | Type names in the UI: `single_choice` → "alegere unică", `multiple_choice` → "alegere multiplă", `true_false` → "adevărat/fals", `written` → "rezolvare scrisă". |

## Scope

Included:

- A new extensible type vocabulary (`single_choice`, `multiple_choice`,
  `true_false`, `written`) and a type-agnostic `answer_json` representation, both
  stored on the bank `exercises` row (schema v4 migration).
- Validation helpers for `item_type` and for `answer_json` against the type, used
  at every write boundary (typed import, `core.edit_exercise`, enrichment if it
  ever produces type/answer — see out of scope —, and generation).
- Typed import (`validate_typed_json` / `plan_typed`) extended to carry
  `item_type` and `answer`.
- `core.edit_exercise` able to set `item_type` and `answer_json`; `read_exercise`
  returns them (already automatic via `SELECT *`).
- `generate_exercises` (built-in chat and core generator) and
  `add_generated_exercises` (MCP) extended so a caller can request a type and
  answer, and so generated entries carry them into selection snapshots.
- Web app display of the type (Roman label + a small badge) on the exercise
  detail page and, where a row is rendered, on the source exercise list.
- A way to produce an **answer key** (Roman: "barem") containing the correct
  answers for a sheet's selection, covering choice/true-false answers and
  written answers, without changing the exercise sheet itself.

Out of scope / deferred:

- Auto-deriving a type or answer from the existing `answer_kind` / `answer_letter`
  / `answer_image_file` exam fields. Existing exams stay untyped in `item_type`;
  nothing is backfilled.
- AI inferring the type or answer during enrichment/classification. Enrichment
  (`save_enrichment`) continues to write only transcription + choices + topics;
  it does not set `item_type` or `answer_json` in this step.
- Marking individual choices correct within `choices_json` (the correct letters
  live only in `answer_json`); a visual per-choice highlight in the web UI.
- Google Forms self-grading changes, AI double-checking of answers, and student
  data.
- Rendering any answer on the exercise sheet itself (still forbidden by the
  "Sheets never render answers" decision).
- New types beyond the four initial codes; the vocabulary constant makes adding
  them a small follow-up without a schema change.

## Design

### Schema (v4)

Two nullable columns on `exercises`, added by a v3→v4 migration (both `ALTER
TABLE ... ADD COLUMN`, and `SCHEMA_VERSION = 4`):

```
item_type TEXT      -- one of EXERCISE_TYPES, or NULL (untyped)
answer_json TEXT    -- JSON object keyed by type, or NULL (no answer)
```

`EXERCISE_TYPES = {"single_choice", "multiple_choice", "true_false", "written"}`
lives in one module-level constant (in `core.py`, imported by `db.py`-free
validators and by `generation.py`/`ai.py` as needed). There is deliberately no
SQL CHECK constraint.

The answer JSON shapes, validated in code:

- `single_choice` → `{"letter": "b"}`
- `multiple_choice` → `{"letters": ["a", "c"]}` (non-empty, deduplicated)
- `true_false` → `{"value": true}` or `{"value": false}`
- `written` → `{"text": "..."}` (string; empty string is treated as no answer)

If `answer_json` is present, its shape must match `item_type`; an `answer_json`
without a matching `item_type` is rejected at write time. A missing
(`NULL`) `answer_json` is always allowed (answers are optional).

Choice letters are resolved against the exercise's `choices_json`: each choice
is expected to start with a letter like `a)`. A single/multiple-choice answer
letter that does not match a parsed choice letter is rejected at write time
with a clear `ValueError`.

### Validation helpers

New `core.validate_item_type(value)` and `core.validate_answer(item_type,
answer)` (the latter returns a normalized answer dict or `None`), plus a
`core.parse_choice_letters(choices_json)` helper. These are pure functions so
they are unit-testable without a database, and are called from:

- `validate_typed_json` (each typed item's optional `item_type`/`answer`),
- `edit_exercise` (before writing `item_type`/`answer_json`),
- `generation.generate_exercises` and `chat._normalize_generated`.

`db.update_exercise_fields` admits the two new names by adding them to
`EXERCISE_FIELDS`; `core.EDITABLE_FIELDS` gains them too.

### Typed import

`validate_typed_json` keeps reading `text_latex`, `choices`, `section_label` and
additionally optional `item_type` (string, in `EXERCISE_TYPES` or absent) and
`answer` (object matching the type, or absent). `plan_typed` maps them onto the
`PlannedExercise` (new `item_type`/`answer_json` fields) so `commit_plan` stores
them (via a widened `db.insert_exercise` signature). Existing typed files without
these keys keep importing exactly as before.

### Generation

- `generation.generate_exercises` gains `item_type` and `answer` keyword
  arguments (both optional). They are validated up front and threaded into the
  prompt.
- `ai.generation_prompt` describes the requested type and answer shape so the
  model returns, per exercise, an `item_type` (one of the four codes) and, when
  an answer is requested, an `answer` matching that type (single letter, list of
  letters, true/false, or written text).
- `ai.validate_generation` returns `item_type` (or `None`) and `answer` (or
  `None`) alongside `text_latex` and `choices`, validating them with the shared
  helpers.
- `chat._tool_generate` accepts an optional `item_type` (must be in
  `EXERCISE_TYPES`) and optional `answer`; it passes them to the generator and
  the returned entries carry the type/answer. When `item_type` is omitted the
  generated entries simply have no type (the current behaviour).
- `chat._normalize_generated` / `_append_generated` and
  `_generated_summary`/`_generated_summary` extend the generated dict with
  optional `item_type` and `answer`, so they flow through
  `_selection_entries` into saved snapshots unchanged. `_sheet_entries.html` only
  needs a type-aware branch if the type is rendered there (see below).

### Web app display

- `exercise.html`: after the answer block (or next to the topic badges), show a
  type badge with the Romanian label when `item_type` is not `None`
  (e.g. `<span class="badge">alegere multiplă</span>`); untyped exercises show
  nothing. Preserve the existing "Răspuns" block (it still reflects the exam
  `answer_kind`, untouched).
- `source.html`: add the type label to the exercise row's meta badges so a
  teacher scanning a source sees each exercise's type.

### Answer key ("barem")

A new, separate output that lists the correct answers for a sheet's selection,
so a teacher can print it alongside the sheet. It must **not** alter the
exercise sheet itself (which stays answer-free).

- A new template `_answer_key.html` (or a mode on `_sheet_entries.html` guarded
  by a flag, e.g. `answer_key=true`) renders, for each sheet entry in order,
  the exercise number and its answer:
  - `single_choice` → the correct letter ("Răspuns corect: b)"),
  - `multiple_choice` → the correct letters ("Răspuns corect: a), c)"),
  - `true_false` → "Adevărat" / "Fals",
  - `written` → the written answer `text`, if present,
  - untyped / no answer → "—" (a missing answer is normal, not an error).
- The answer key is surfaced as a new opt-in export action in the built-in chat
  (`export_answer_key`, read-only, producing a separate `/sheets/chat/{id}/barem`
  or equivalent) and over MCP (`export_answer_key` with the same backend); it is
  deferred-free and does not change `save_sheet` / `export_sheet` payloads except
  where explicitly noted. (If a lighter first cut is preferred, the answer key
  can be a `answer_key=true` query flag on the existing sheet print route; the
  acceptance criteria below hold either way.) The exercise sheet keeps rendering
  no answers; the answer key is a separate printed page.

For bank exercises the answer is read from `answer_json`; for generated entries
from their `answer` field. A bank exercise with only the old `answer_letter`
(and no `answer_json`) does **not** have its letter shown on the answer key in
this step — only `answer_json` is used, keeping the typed feature self-contained.

## Acceptance criteria

1. **Schema v4.** A fresh bank opens at schema v4 with nullable `item_type` and
   `answer_json` columns on `exercises`; a v3 bank migrates in place with all
   rows, `edited_by_user` flags and old `answer_*` values intact. `EXERCISE_TYPES`
   contains exactly `single_choice`, `multiple_choice`, `true_false`, `written`.

2. **Type and answer validation.** `validate_item_type` and `validate_answer`
   accept every valid shape above and reject: an unknown type; an `answer_json`
   without a matching type; a single/multiple-choice letter that does not match a
   choice letter; a malformed `letters` list; a non-boolean `value`; missing
   fields. `NULL`/absent answers are accepted for any type.

3. **Typed import.** A typed JSON file whose items carry `item_type` and
   `answer` imports those onto the bank rows (assertable via `read_exercise`);
   a file without them imports unchanged and leaves both new columns `NULL`.
   Unknown types or mismatched answers are rejected before any bank write.

4. **Edit and read.** `core.edit_exercise` accepts `item_type` and `answer_json`
   (validated), sets `edited_by_user = 1`, and `read_exercise` returns both
   fields back. `answer_kind`/`answer_letter`/`answer_image_file` behaviour is
   unchanged.

5. **Generated exercises carry a type and answer.** Calling
   `generate_exercises` with `item_type` (and an `answer`) against a fake client
   returns generated dicts with that `item_type` and `answer`, which then appear
   as selection entries and in a `save_sheet`/`export_sheet` snapshot; omitting
   `item_type` still yields the existing type-less `{text_latex, choices}`
   entries (no regression). `add_generated_exercises` accepts and validates
   optional `item_type`/`answer` the same way. Generation still performs no bank
   write (bank count/content unchanged, no new image files).

6. **Web app shows the type.** The exercise detail page renders the Romanian
   type badge for a typed exercise and no badge for an untyped one; the source
   exercise list shows the type label in each row's meta. Interface text uses
   correct Romanian diacritics ("alegere unică", "alegere multiplă",
   "adevărat/fals", "rezolvare scrisă").

7. **Answer key.** A printable answer key for a saved sheet's selection shows,
   per exercise in order, the correct answer for `single_choice` (one letter),
   `multiple_choice` (one or more letters), `true_false` ("Adevărat"/"Fals") and
   `written` (its `text`), and "—" for untyped or unanswered exercises. The
   exercise sheet itself still renders **no** answers.

8. **Quality gates.** `uv run pytest`, `uv run ruff check` and
   `uv run ruff format --check` are clean; existing chat/MCP/webapp/import tests
   pass unchanged, sample-dependent tests skip when `samples/` is absent, and new
   `test_step14.py` tests cover the validation, import, edit, generation and
   answer-key cases above.

## Dependencies

- #31 (`specs/step-8.md`, branch `generate-exercises`): the
  `generation.generate_exercises` core, `ai.generation_prompt` /
  `ai.validate_generation`, and the `generate_exercises` /
  `add_generated_exercises` chat/MCP tools this step extends.
- The `exercises` schema and `db.update_exercise_fields` / `EXERCISE_FIELDS`,
  `core.edit_exercise` / `save_enrichment` / `read_exercise`, the typed import
  path (`validate_typed_json` → `plan_typed` → `commit_plan`), the
  `_sheet_entries.html` partial, and the exercise/source templates.
- No dependency on Google Forms, on `culegere.ai` enrichment for type/answer
  inference, on issue #12 sheet history, or on login/limits (Step 9).