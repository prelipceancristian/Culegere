# Step 4b: Grade 8 manual import, tagging and search

Status: Implemented

## Goal

Import a manual section parsed by Step 4a into the bank as real exercises
(schema version 3, `manual` source format, printed problem number), enrich
them by topic with AI using lesson context, and make them searchable and
browsable like any other exercises.

## Context

Step 4a delivered the deterministic dry-run parser
(`src/culegere/manual.py`, `import-manual --dry-run`) and verified it on
sections 1.1, 1.2, 2.1 and 3.1. This step turns the parsed plan into bank data.

Decisions already agreed:

- Manuals may be sent to the AI provider; sample manual at
  `samples/manuals/matematica-8-2025.pdf`.
- Problems come from `Probleme propuse` and `Autoevaluare` only.
- Boxed side elements (tables with a background box) become an extra image
  part of the problem that references them; free-standing figures and scanned
  manuals are deferred (not yet a board card).

## Scope

Included:

- Schema version 3: `sources.format` accepts `manual`; `exercises.number_label`
  stores the printed problem number. In-place migration from v2.
- Core manual import operation (admin only): build an import plan from the
  parser, validate it, commit or merge in one transaction.
- Re-import and merge rules: one manual source per PDF; importing another
  section appends exercises to the same source; re-importing a section matches
  by `(section_label, number_label)` and follows existing rules (skip
  `edited_by_user`, keep orphans).
- CLI `import-manual` real import with `--bank`, `--enrich`, `--topic`,
  `--max-cost`, `--scale` (plus existing `--dry-run` / `--out`).
- Enrichment: lesson context (section code + lesson title read from the
  section's opening page) added to the enrichment prompt for manual exercises;
  manual topic tags survive enrichment.
- Search and browse for `manual` sources: `search --format manual`, CLI `list`,
  web source/exercise pages showing section/part and printed problem number.

Out of scope:

- Personalised sheets (Step 4c).
- Figures without a background box and scanned manuals (not yet a board card).
- Manual solutions/answers; answer keys on manual problems.
- Manual tag-editing UI, search UI, sheet saving (later PBIs).
- Changes to exam imports (`current`, `ai_pdf`, `typed`) beyond the shared
  schema/enrichment additions.

## Design

### Schema v3

- `SCHEMA_VERSION = 3`.
- `sources.format` CHECK becomes `('current', 'ai_pdf', 'typed', 'manual')`.
- `exercises.number_label TEXT` nullable (printed problem number, e.g. `"4"`);
  NULL for all other formats.
- Migration from v2 in place: rebuild `sources` with the new CHECK, add
  `exercises.number_label`, keep all existing rows (sources, exercises, images,
  topics, taxonomy, AI calls) and set `user_version = 3`. Fresh banks are
  created directly as v3. Version 1 is still rejected; versions newer than 3
  are rejected.
- Manual exercises keep `subject`/`exercise_number` NULL; `position` is the
  running order in the source; `section_label` is `"<section> <part>"` (e.g.
  `"1.1 Probleme propuse"`, `"1.1 Autoevaluare"`).

### Importing a manual section

- `manual.py` keeps reading the PDF (no bank access). The core operation
  `import_manual(actor, bank_dir, pdf_path, section, ...)` checks admin
  permission, converts the parser result into an `ImportPlan` with
  `format="manual"` (same plan → validate → commit shape as the other imports),
  and writes everything in one transaction.
- `PlannedExercise` gains `number_label: str | None = None`; plan validation
  accepts the `manual` format; `number_label` is stored on insert.
- Identity: one source row per manual PDF (SHA-256). Within a manual source an
  exercise is identified by `(section_label, number_label)`.
  - First import of a section: exercises are created with positions `1..N`.
  - Importing another section of the same PDF later: new exercises are appended
    with positions after the existing maximum; existing exercises are not
    touched.
  - Re-importing the same section: match existing exercises by
    `(section_label, number_label)`; skip `edited_by_user` (keep its images),
    otherwise replace its images; keep exercises not matched by the plan
    (orphans) and count them in the summary.
- The original PDF is copied to `bank/originals/<sha256>.pdf` (like the other
  formats). Crop images use the existing `images/<source_id>/` layout.
- No answers are stored for manual exercises (`answer_kind` stays NULL).

### CLI

```
uv run python -m culegere.cli import-manual PDF --section 1.1 --bank bank
    [--enrich] [--max-cost USD] [--scale S]
    [--dry-run] [--out DIR] [--topic T56 ...]
```

- `--dry-run` keeps the Step 4a behaviour (crops + contact sheet, no bank).
- Without `--dry-run`: real import; with `--enrich` the API key is verified
  before any bank write (same as other commands); missing key, unknown section
  or PDF without text layer fail with a clear error before writing.
- `--topic` is repeatable: every imported exercise of this command gets the
  given topic IDs, validated against the taxonomy before any write; an unknown
  topic ID fails before any write.
- Summary prints the source, section, created/updated/kept counts and, with
  `--enrich`, the enrichment cost summary.
- `search --format` also accepts `manual`.

### Enrichment with lesson context

- Extract the lesson title from the section's opening page with the same text
  layer (e.g. `Lecția 1: Mulțimi definite printr-o proprietate comună a
  elementelor lor`). A helper in `manual.py` returns `(section, title)` or just
  the section code when the title cannot be found.
- `ai.enrichment_prompt(taxonomy, context: str | None = None)` appends a short
  context line when provided.
- In `enrichment.enrich_exercises`, for exercises of a `manual` source, build
  the context from the exercise's section (section code + lesson title read
  from the source's original PDF) and pass it to the prompt. The title is
  cached per section during a run. Verified in the Step 4a experiment: lesson
  context makes the AI include the lesson topic (T56 for 1.1) alongside content
  topics.
- For manual exercises, enrichment unions AI topic IDs with any existing topic
  IDs instead of replacing them, so explicit `--topic` tags (and lesson tags)
  survive `--enrich` and `enrich --force`. Other formats keep the Step 3
  behaviour.

### Search and display

- `core.search_exercises` accepts `source_format="manual"`; `--topic` and
  `--grade` work through `exercise_topics` as for other sources.
- CLI `list` and `search` show the manual section label and printed number
  (e.g. `1.1 Probleme propuse nr. 4`) instead of a subject/number.
- Web: manual sources have no subjects, so the existing no-subject grouping
  applies. Source and exercise pages show the section label and the printed
  number (`number_label`) instead of the running position when it exists;
  images (all parts), topic badges and KaTeX-rendered transcriptions render as
  for other sources. No new web pages.

## Acceptance criteria

1. Schema v3: a fresh bank has `user_version = 3`, accepts `format='manual'`
   and stores `number_label`; a v2 bank opens and migrates to v3 with all
   existing sources, exercises, images, topics, taxonomy and AI calls
   preserved; v1 is still rejected.
2. `import-manual ... --section 1.1 --bank <tmp>` without AI creates one
   `manual` source with 13 exercises, each with the right `section_label`,
   `number_label`, saved crop image(s), no answers and the original PDF copied
   into `bank/originals/`; the summary reports 13 created.
3. Re-running the same import does not duplicate exercises (updates images for
   non-edited exercises, keeps `edited_by_user` exercises and their images,
   keeps orphans). Importing section 1.2 afterwards adds its 17 exercises to
   the same source with positions after 1.1's, leaving 1.1's exercises and
   images unchanged.
4. `--topic T56` attaches T56 to every imported exercise; an unknown topic ID
   fails before any write. With `--enrich` (and later `enrich --source --force`)
   the explicit `--topic` tags are kept, merged with the AI topics.
5. `--enrich` with a fake AI client fills transcription and topics for the 13
   exercises, logs cost, and the prompt contains the lesson context
   (`Lecția 1` / section `1.1` title). Budget cap, missing-key failure before
   any write, and `enrich --source ID` for a manual source behave as in Step 3.
6. `search --format manual --topic T56` finds the manual exercises; `--grade 8`
   matches through their topics; hidden exercises stay excluded by default;
   CLI list/search show the manual section label and printed number.
7. Web: the manual source page lists the 13 exercises without subject grouping,
   showing `1.1 Probleme propuse` and the printed number (e.g. 4); the exercise
   page shows all crop images, topic badges and KaTeX-rendered transcription;
   existing web tests keep passing.
8. `--dry-run` behaviour and output from Step 4a are unchanged and write no
   bank data.
9. `uv run pytest` passes, `uv run ruff check` and `uv run ruff format --check`
   are clean, and existing tests keep passing.

## Open questions (confirm or change before implementation)

| Question | Proposed default |
| --- | --- |
| `--topic` flag: repeatable, attaches given topics to every exercise of the import; kept as union with AI topics in enrichment | Yes |
| Re-import identity for manual exercises = `(section_label, number_label)`; importing another section appends with continuing positions | Yes |
| Display for manual exercises: `1.1 Probleme propuse · Exercițiul 4` (printed number) in CLI/web | Yes |
| Lesson context: lesson title parsed from the section opening page; section code only if not found | Yes |

## Dependencies

- Step 4a parser (`src/culegere/manual.py`) — done in the same worktree branch;
  implementation continues in the existing worktree because Step 4a's changes
  are not committed/merged to `main` yet.
- Existing plan/commit, enrichment, taxonomy, search and web browse from
  Steps 1–3.
- AI provider permission for manuals: agreed; API key present for real runs;
  tests use a fake client.
