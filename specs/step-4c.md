# Step 4c: Personalised sheets by topic

Status: Implemented

## Goal

Add a topic-based worksheet builder to the web app: a teacher picks topics
(from the taxonomy, not exam subject/number), chooses from the matching
exercises, and gets a print-ready sheet for a student.

## Context

Steps 4a and 4b put the grade 8 manual exercises into the bank, tagged by
topic (AI enrichment and/or `--topic`). The web app already has Evaluare
Națională sheets (pick subject + exercise number). This step adds personalised
sheets selected by topic instead.

## Scope

Included:

- Core read operation to find non-hidden exercises matching any of several
  topic IDs, deduplicated and in bank order.
- Web page `/sheets/personalised`:
  1. Pick topics: all taxonomy topics, grouped by grade (5–8) and unit, with
     checkboxes (multi-select).
  2. Review matches: list of matching non-hidden exercises (deduplicated) with
     thumbnails, topic badges, source/section labels and checkboxes
     (preselected).
  3. Sheet: print-ready HTML page with the chosen exercises in one column,
     crop images (all parts), source label below each exercise, "Tipărește"
     button, print CSS hiding the picker/header; usable from the browser's
     print-to-PDF.
- Header navigation link (Romanian, e.g. "Fișe personalizate").
- Tests and README updates.

Out of scope / deferred:

- Saving sheets / worksheet history (issue #12), reopening old sheets.
- PDF file export (browser print only), answer keys, AI-generated exercises,
  difficulty, notes.
- Editing/hiding/re-cropping exercises from the sheet view; login/users.
- Search/filter UI in the bank; EN sheets stay unchanged.
- Changes to the CLI (the web app is the user path for this step).

## Design

### Core select

- Extend the core read API with a multi-topic query, e.g.
  `core.list_exercises_by_topics(actor, bank_dir, topic_ids, include_hidden=False)`
  (or an optional `topic_ids` parameter on `search_exercises`).
  - Matches exercises that have at least one of the given topic IDs (OR).
  - Excludes hidden exercises unless requested; deduplicates; orders by source
    import order (`source_id`) then `position`.
  - Unknown topic ID raises `ValueError`; empty topic list returns `[]`.
  - All SQL stays in `db.py`; the web app calls only the core read path.
- Web validation of exercise IDs uses core reads (`read_exercise` /
  `list_exercises`) — unknown or hidden IDs are ignored when building the
  sheet.

### Web flow (server-rendered, no login)

- `GET /sheets/personalised`: shows the topic picker (checkboxes named
  `topics`, values like `T56`, grouped by grade and unit with grade headings).
  If `topics` are given, also shows the matching exercises list with
  checkboxes named `exercises` (values exercise IDs), all preselected, each
  entry showing thumbnail(s), topic names, and a label (source filename plus
  section/part and printed number when present).
- The picker form submits to `GET /sheets/personalised` (topics in the query
  string). The match list submits to `GET /sheets/personalised/sheet` with the
  chosen exercise IDs (e.g. `exercises=4&exercises=7`).
- `GET /sheets/personalised/sheet`:
  - renders the chosen exercises in bank order, once each; silently skips
    unknown or hidden IDs;
  - each entry: all crop images (each part stacked vertically), source label
    below (`matematica-8-2025.pdf · 1.1 Probleme propuse` for manual exercises
    with a section label, `matematica-8-2025.pdf` for exams);
  - "Tipărește" button (`window.print()`), and the picker/nav hidden in
    `@media print`; `page-break-inside: avoid` per exercise;
  - empty/no-match/unknown selections show a friendly Romanian message and a
    link back to the picker.
- `GET /sheets/personalised` with no topics selected shows the picker and a
  short hint; no matches shows a friendly message.
- All pages extend `base.html`, Romanian with correct diacritics, KaTeX assets
  remain local as before (sheet images are crops; transcription is not printed
  on the sheet).
- No new database tables or columns.

## Acceptance criteria

1. Core multi-topic query: given topic IDs `[T56, T10]`, returns every
   non-hidden exercise with either topic, each once, ordered by source then
   position; hidden exercises are excluded by default; empty list returns
   `[]`; an unknown topic ID raises `ValueError`.
2. `GET /sheets/personalised` (no parameters) returns 200 and shows all 74
   taxonomy topics grouped by grade and unit with checkboxes, plus a hint and
   no exercise list.
3. `GET /sheets/personalised?topics=T56&topics=T10` lists the matching
   non-hidden exercises once each (deduplicated across topics) with
   preselected checkboxes, thumbnails, topic badges and labels; hidden
   exercises are absent; no-match selects show a friendly message.
4. Submitting chosen exercise IDs renders `/sheets/personalised/sheet` with
   exactly those exercises once each in bank order, all crop images, and the
   source label under each (manual entries show filename + section/part);
   unknown/hidden IDs are skipped; empty or unknown selection shows a friendly
   message.
5. Sheet page is print-ready: has the "Tipărește" button, print CSS hides
   navigation/pickers, and `page-break-inside: avoid` is present.
6. The header navigation includes the personalised-sheets link on all pages.
7. Existing EN sheets, browse pages and all existing tests keep passing;
   `uv run pytest`, `uv run ruff check` and `uv run ruff format --check` are
   clean; sample-dependent tests skip when `samples/` is absent.
8. Manual check: a personalised sheet generated from topic-selected exercises
   (including manual 1.1 exercises) has a correct browser print preview and
   prints as A4 pages. No student trial is required.

## Open questions (confirm or change before implementation)

| Question | Proposed default |
| --- | --- |
| Flow: two-step (pick topics → tick/untick exercises → sheet) or one-step (pick topics → sheet with all matches)? | Two-step; all matches preselected. |
| Sheet order | Bank order (source import order, then position), not the order checkboxes were ticked. |
| Source label on sheet for manual exercises | `matematica-8-2025.pdf · 1.1 Probleme propuse`; exams just the filename. |
| Saving / history | Deferred to issue #12; sheet is printed directly from the browser. |
| Grade filter on the picker | No separate filter; topics are grouped under grade headings. |

## Dependencies

- Step 4b (`manual` format, `number_label`, tagged manual exercises) — done in
  the same worktree branch; implementation continues in the existing worktree
  (`pbi-4-manual-preview`) because 4a/4b changes are not committed/merged to
  `main`.
- Taxonomy (`specs/taxonomy.json`), existing core read path, FastAPI/Jinja
  templates, base print CSS.
