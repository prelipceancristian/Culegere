# Step 19: Enrichment — split transcribe / classify and batch the classification

Status: Spec written

## Goal

Split the enrichment pipeline into two operations — **transcribe** (image →
`{transcription_latex, choices}`, no taxonomy catalog) and **classify** (text → `{topic_ids}`,
text-only, batched, catalog once per batch) — so enrichment prefers existing
transcriptions over images, sends the taxonomy catalog once per batch instead of
once per exercise, and keeps all existing guards (`edited_by_user`, hidden,
completed/`--force`, cost budget, manual-source union rule).

## Context

- Backlog card: issue #77 (part 1 of three). This card works against the current
  `T01`–`T74` taxonomy and `ai.build_taxonomy_catalog`; the taxonomy-v2 content
  switch, the file-first taxonomy, and the validation/calibration trial are the
  next two cards and are out of scope here.
- Today `enrichment.enrich_exercises` makes one AI call per exercise. For
  exercises with images it always sends the stacked crop image even when a
  transcription already exists, and it repeats the whole taxonomy catalog (with
  the teacher's 203-leaf taxonomy this is ~3.5 k tokens) inside *every* call,
  including the transcription call that never uses it. A `--force` re-run
  therefore re-transcribes from images unnecessarily.
- `enrichment.py` currently branches on `exercise["images"]`: image exercises go
  through the combined `enrichment_prompt` (transcribe + classify + catalog) and
  `validate_enrichment`; typed exercises go through `classify_typed_prompt` /
  `validate_typed_classification`. Both save via `core.save_enrichment` and log
  via `_record` → `core.record_ai_call`.
- `ai_calls.operation` has CHECK `('segment_page', 'enrich_exercise',
  'classify_typed')` and `SCHEMA_VERSION` is 5 (`sources.format`/manual at v3,
  `item_type`/`answer_json` at v4, `users` login at v5). The migration chain is
  v2→v3→v4→v5; v1 is rejected; `version > SCHEMA_VERSION` is rejected.

## Scope

Included:

- Two AI operations in `enrichment.py`: `transcribe` (one call per exercise, image
  + manual context, **no** catalog) and `classify` (text-only, batched, catalog
  once per batch). New prompts and validators in `ai.py`.
- Orchestration in `enrich_exercises` keeping the existing signature backwards
  compatible and adding `batch_size: int = 5` and `retranscribe: bool = False`.
- `ai_calls` operation names (`transcribe`, `classify`) with legacy values kept,
  a schema migration (v5→v6) that rebuilds `ai_calls` preserving rows and updates
  the CHECK, and the per-batch/per-exercise recording shape.
- CLI flags: `enrich --batch-size N` and `enrich --retranscribe`, new `--force`
  semantics (re-label from existing text, no re-transcription), updated Romanian
  help; `import`/`import-typed`/`import-manual --enrich` keep working with
  defaults.
- Tests migrated to the new call shape and new tests for the split/batching;
  README, `specs/roadmap.md` and `specs/decisions.md` updates.

Out of scope:

- Taxonomy-v2 content/module/schema changes (next card, adds its own migration on
  top of v6), grades, web picker/sheets/UI.
- The validation experiment script and batch-size calibration (third card).
- Running real enrichment against the bank; re-importing sources.
- Any web/chat/MCP enrichment route (enrichment stays CLI-only, admin-only).
- Retry beyond the existing `OpenRouterClient` rules; no per-exercise fallback to
  single-exercise calls in this step.

## Decisions

| Topic | Decision |
| --- | --- |
| Operations | `transcribe` = image → `{transcription_latex, choices}` with no catalog; `classify` = text-only, batched, catalog once per batch. |
| Transcribe trigger | Run only when the exercise has no non-blank `transcription_latex`, or when `retranscribe` is set. Input is the existing `_exercise_image_bytes` stacked JPEG plus `_manual_context` for `manual` sources. Response validated as `{transcription_latex, choices}`. |
| Classify trigger | Run for any exercise with a transcription and `needs_classify` (no topics, `force`, or a successful transcribe in this run). |
| Batch prompt | One `classify` request = catalog once, then one block per exercise with its index and `transcription_latex`. Response `{"results": [{"index": 0, "topic_ids": ["T01"]}, ...]}` mapped back by `index`. |
| Batch validation | Each result validated independently (`index` int in range, not duplicated; `topic_ids` non-empty known IDs via `_validate_topic_ids`, duplicates collapsed). One invalid result fails only that exercise. A wholly malformed response (not JSON / wrong top-level shape / `results` not a list) fails every exercise in the batch. |
| Orchestration | Two phases: transcribe first (per exercise), then classify in batches of `batch_size` (`batch_size >= 1`, last batch may be smaller). |
| Plan rules | Skip `edited_by_user` always; skip exercises with neither images nor transcription; completed (transcription + topics) skipped unless `force`. With `force`, an exercise with existing text is re-labelled from that text and not re-transcribed. `force`+`retranscribe` re-transcribes and re-labels. |
| Budget | Check `budget.reached()` before **each** AI call (each transcribe call and each classify batch); stop and set `stopped_at_cost_limit`; add each call's cost; keep `summary.cost_usd` updated. |
| Manual union | For `source_format == 'manual'`, existing topics are unioned with AI `topic_ids` before saving (existing order, no duplicates) — classification-only keeps existing transcription/choices. |
| Classification-only save | `core.save_enrichment` is called with the existing transcription/choices (not rewritten) and the new `topic_ids`; transcribe phase writes transcription + choices and (for the follow-on classify) its text is reused. |
| Signature | `enrich_exercises(actor, bank_dir, *, source_id=None, force=False, max_cost=0.25, budget=None, client=None, progress=None, batch_size=5, retranscribe=False)`. |
| `batch_size` plumbing | `batch_size` kwarg; `enrich --batch-size N` (default 5), `type=positive_int` (validate `>= 1`); `import`/`import-typed`/`import-manual --enrich` use the default 5. |
| CLI semantics | `--force` re-labels completed exercises from existing text (no transcribe); `--retranscribe` forces a new transcription. `--batch-size` and `--retranscribe` added to `enrich` help (Romanian, diacritics). |
| `ai_calls` operation | CHECK extends to `('segment_page', 'enrich_exercise', 'classify_typed', 'transcribe', 'classify')`; new code writes only `segment_page`, `transcribe`, `classify`. Legacy values kept so old rows/migrations stay valid. |
| Recording shape | `transcribe` ok: one `ok` row, `exercise_id` set, tokens/cost of the call. `classify` batch ok: one `ok` row, `exercise_id = NULL`, tokens/cost of the call. Per-exercise failure in a valid batch: extra `error` row with that `exercise_id`, zero tokens/cost, validation message. Wholly malformed batch: `error` row with `exercise_id = NULL`, carrying the call cost if the call succeeded at transport. Failed transcribe: `error` row with its `exercise_id`. |
| Migration | `SCHEMA_VERSION = 6`; `_migrate_v5_to_v6` rebuilds `ai_calls` preserving rows and updates the CHECK; chain v2→v3→v4→v5→v6; v1 still rejected; fresh banks created at v6. |
| Failure/retry | `OpenRouterClient` rules unchanged (3 retries on transient/5xx/429, none on 4xx). A malformed response is not retried. No per-exercise fallback to single-exercise calls. |
| Taxonomy | No content changes: keep `T01`–`T74`, `core.list_taxonomy`, `_validate_topic_ids`, `build_taxonomy_catalog` format. |

## Design

### ai.py additions (prompts and validators)

- `transcription_prompt(context=None) -> str`: instructions to transcribe one
  Romanian maths exercise into `{transcription_latex, choices}`. **No taxonomy
  catalog.** Accepts an optional `context` line (manual lesson context) formatted
  like today's `Context: …`. Return-shape instruction mirrors the existing
  enrichment prompt without the topic list or `topic_ids` field.
- `validate_transcription(payload) -> dict`: returns `{"transcription_latex",
  "choices"}` with `transcription_latex` a non-empty string and `choices` a list
  of strings (empty allowed), mirroring `validate_enrichment`'s two fields.
- `classify_batch_prompt(taxonomy, items: list[dict], context? ) -> str`: catalog
  once, then one block per exercise `{index}` and its `transcription_latex`; asks
  for `{"results": [{"index": ..., "topic_ids": [...]}]}`. (Manual context is not
  carried into the batch in this step; classify is text-only and content-driven.)
- `validate_classification_batch(payload, valid_topic_ids) -> dict[int, list[str]]`:
  returns a map from `index` → cleaned `topic_ids`. Validates top-level
  `results` list; per-result `index` is a non-negative int within the sent range,
  unique across results, and `topic_ids` via `_validate_topic_ids` (collapsing
  duplicates). A missing `results`/non-list raises (whole batch invalid); a
  single malformed result raises for that index only if the surrounding mapping
  can recover — see batch handling below.

Because one invalid result must fail only that exercise while siblings still
save, the validator distinguishes a wholly-malformed response (non-JSON, wrong
top-level shape, `results` not a list) — which raises once and fails the whole
batch — from per-result problems, which are reported per index without
discarding the other valid results. The implementer may express this either as a
single validator that returns `(results_by_index, {index: error})` or as a
top-level check plus per-result calls to `_validate_topic_ids`; the contract is
the acceptance criteria in this spec (siblings survive a sibling's bad result).

### enrichment.py orchestration

`enrich_exercises` keeps the current guard at the top (admin check, resolve
`client`/`budget`, `start_spent`, `taxonomy`/`valid_topic_ids`,
`core.list_exercises(include_hidden=False)`), then:

1. **Plan over exercises** (single pass, same iteration/progress as today):
   - `examined += 1`; skip `edited_by_user` (`skipped_edited`); skip exercises
     with neither images nor transcription (`skipped_empty`).
   - `needs_transcribe` = no non-blank transcription, or `retranscribe` \
     (only meaningful when there is an image to transcribe: an exercise with no
     images cannot be transcribed, matching today's image-less path).
   - `needs_classify` = no topics, or `force`, or `needs_transcribe`.
   - Completed (transcription + topics) and not `force` and not `needs_transcribe`
     → `skipped_completed`.
   - Collect two lists: `to_transcribe` (exercises with images and
     `needs_transcribe`) and `to_classify` (exercises with a transcription and
     `needs_classify`).
2. **Transcribe phase** (in order). For each exercise: `budget.reached()` → stop
   with `stopped_at_cost_limit`. Build `transcription_prompt(context)`,
   `_exercise_image_bytes`, `client.complete(prompt, images=[image_bytes])`.
   On transport `AIError`: log `error` row (`operation='transcribe'`,
   `exercise_id` set), `failed += 1`, continue (exercise gets no new text and is
   not classified). On success: `budget.add(cost)`, update `summary.cost_usd`,
   `parse_json` + `validate_transcription`; on validation error log `error` row
   (carrying the call), `failed += 1`, continue. On success: `core.save_enrichment`
   with the new transcription + choices (and the exercise's current topics — the
   transcribe call does not change topics), log `ok` row; mark the exercise
   `needs_classify` (a new transcription is always followed by classification).
3. **Classify phase.** Filter the planned `to_classify` list to exercises that
   still have a transcription (a failed transcribe removes its exercise). Chunk
   into batches of `batch_size` (validate `batch_size >= 1`; last batch smaller).
   For each batch: `budget.reached()` → stop. `client.complete(batch_prompt)`
   with **no images**. On transport error: `error` row (`operation='classify'`,
   `exercise_id=None`), `failed += 1` for each member. On success:
   `budget.add(cost)`, update `summary.cost_usd`; `parse_json` + batch validator.
   Wholly-malformed response: one `error` row (`exercise_id=None`, carrying cost),
   `failed += 1` per member. Valid response: for each member, map by its `index`;
   a missing/duplicate-index/invalid-`topic_ids` result → per-exercise `error`
   row (`operation='classify'`, that `exercise_id`, zero tokens/cost, message),
   `failed += 1`; a valid result → apply the manual union rule if
   `source_format == 'manual'`, then `core.save_enrichment` with the existing
   transcription/choices and the new `topic_ids`, log `ok` row, `enriched += 1`.
4. `summary.cost_usd` final, return.

The `_record` helper gains an optional `exercise_id` override so the batch-level
`exercise_id = None` rows and per-exercise error rows can reuse it; otherwise a
small explicit `core.record_ai_call` call is added. Operation names
`enrich_exercise` and `classify_typed` are no longer written by new code.

### db.py migration (v5→v6)

- `SCHEMA_VERSION = 6`. `ai_calls` CHECK becomes
  `('segment_page', 'enrich_exercise', 'classify_typed', 'transcribe', 'classify')`
  in the `SCHEMA` literal (fresh banks) and in `_migrate_v5_to_v6`.
- `_migrate_v5_to_v6` rebuilds `ai_calls` (CREATE new table, INSERT … SELECT
  from old, DROP old, RENAME) to change the CHECK while preserving all rows,
  then `PRAGMA user_version = 6`.
- `_migrate` handles `version == 5` → `_migrate_v5_to_v6`, and the earlier
  branches chain through to v6 (`v2`/`v3`/`v4` each add the v5→v6 step at the
  end). `version > 6` still rejected.

### cli.py changes

- `enrich` parser: add `--batch-size` (`type=positive_int`, default 5) and
  `--retranscribe` (`action="store_true"`); update `--force` help to say it
  re-labels completed exercises from existing text (no re-transcription) and
  point to `--retranscribe`. Add a `positive_int` argparse type (or inline
  validation) that raises on `< 1`.
- `_cmd_enrich` passes `batch_size=args.batch_size`,
  `retranscribe=args.retranscribe` through to `enrich_exercises`.
- `import`/`import-typed`/`import-manual --enrich` keep calling
  `enrich_exercises` without `batch_size`/`retranscribe` (defaults apply):
  missing transcriptions are transcribed, all classification is batched.

## Acceptance criteria

1. **Transcribe has no catalog and is skipped when text exists.** A fake-client
   test inspects the prompt sent for an image exercise with a transcription and
   asserts it contains no topic IDs / no `build_taxonomy_catalog` output; the
   image bytes are sent (and manual context appears for `manual` sources only).
   An exercise with a non-blank transcription is **not** transcribed unless
   `retranscribe` is set. The `{transcription_latex, choices}` response is saved.

2. **Classify is text-only and batched.** `classify` calls send no image bytes to
   the fake client, one request per `batch_size` exercises, the catalog appears
   **once** per batch prompt, each exercise contributes its `transcription_latex`
   and index, and results map back by `index`. One invalid result in a batch
   fails only that exercise (its siblings in the same batch are saved); a
   malformed whole response fails the batch with error rows.

3. **Force / retranscribe / skip semantics.** `--force` re-labels exercises with
   an existing transcription without any transcribe call (assert no transcribe
   call made); `--retranscribe` re-runs transcribe; completed exercises are
   skipped unless `force`; `edited_by_user` and hidden exercises are skipped;
   exercises with neither images nor transcription are skipped; the budget stops
   before the next call (`stopped_at_cost_limit` true) and no call is made after
   reaching it.

4. **Manual union rule preserved.** For `manual` sources, saved topics are the
   union of existing topics and AI `topic_ids` (existing order, no duplicates);
   classification does not rewrite the transcription or choices.

5. **`ai_calls` recording and migration.** The CHECK accepts
   `transcribe`/`classify` and the legacy values; new rows use
   `operation='transcribe'` (per-exercise `ok`/`error`, `exercise_id` set) and
   `operation='classify'` (batch `ok` with `exercise_id = NULL`; per-exercise
   `error` with `exercise_id` set and zero tokens/cost; whole-batch `error` with
   `exercise_id = NULL`). A migration from v5 (and from v2/v3/v4) preserves
   existing `ai_calls` rows; fresh banks create at v6; v1 is still rejected.
   `uv run pytest` passes.

6. **CLI surface.** `enrich --help` shows `--batch-size` and `--retranscribe`
   (Romanian with diacritics); `--batch-size 0` is rejected; `enrich --bank <tmp>
   --batch-size N` works through the injected/fake path as today;
   `import`/`import-typed`/`import-manual --enrich` still work with defaults.

7. **Quality gates.** `uv run pytest`, `uv run ruff check`, and
   `uv run ruff format --check` are clean; existing tests referencing the old
   `enrich_exercise`/`classify_typed` operation names and single-call shape are
   migrated; sample-dependent tests still skip when `samples/` is absent.

8. **Docs.** `specs/roadmap.md`, `specs/decisions.md` and the README enrich
   section are updated for the split and the new flags.

## Dependencies

- `src/culegere/{enrichment,ai,cli,core,db}.py` and the existing enrichment
  tests (`tests/test_step3.py`, `test_step4b.py`, `test_step4c.py`,
  `test_step13.py`); the `FakeClient` in tests.
- No dependency on the other #77 cards. It must land **before** the taxonomy-v2
  card, which builds on the new classify pipeline and adds the next migration on
  top of v6. Independent of taxonomy content (works with `T01`–`T74`).
- Tests use an injected fake AI client and never hit the network; `samples/`,
  `bank/`, `secrets/` stay local and ignored.
