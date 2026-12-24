# Step 2: web app — browse and Evaluare Națională sheets

Status: Implemented

## Goal

Turn the read-only browse demo into the first slice of the web app, and add the
first real deliverable: **Evaluare Națională sheets** — printable worksheets that gather a given
subject and exercise number across every imported sample. No login, no editing,
no tags; those are deferred (see below).

## Terminology

- **Evaluare Națională sheet** — a worksheet that takes a subject (I, II or III) and an exercise
  number (1–6) and collects that exercise from every source, listed vertically in
  one printable sheet. Each exercise is labelled with its source filename below
  it.

## Scope

Included:

- Browse: source list → source's exercises by subject → single exercise (reused
  from the demo).
- Evaluare Națională sheets: pick subject + exercise number; render a print-ready sheet.

Explicitly deferred (out of this step):

- Login, users, sessions, password handling.
- Editing, hiding/reshowing, delete, re-crop, retag, merge, search.
- Tags and the taxonomy (unități/topics) — these stay with AI classification in
  Step 3. Manual tag editing is a future need, not built now.
- Answer keys on sheets.
- Origin metadata such as year, session or scope inferred from the PDF contents
  — AI will do this later; for now the filename is the source label.
- PDF file export and KaTeX rendering.

## Behaviour

### Browse

Reuse the existing read-only routes from `src/culegere/webapp.py` (source list,
source view grouped by subject, exercise view, image serving). No changes beyond
wiring them into the app's home page.

### Evaluare Națională sheet

- Entry point: pick a subject (I/II/III) and an exercise number (1–6).
- The sheet collects the exercise with that `(subject, exercise_number)` from
  every non-hidden exercise in the bank, one exercise per source, ordered by
  source (import order).
- Each entry shows the exercise's crop image(s) with the source filename printed
  below it.
- Exercises with `hidden = 1` are skipped.
- No answer key on the sheet in this step.
- The page is print-ready: one column, exercises stacked vertically with sensible
  page breaks (CSS `@media print`), usable from the browser's print-to-PDF.
- Uses only the core read path (`core.list_exercises` filtered by subject and
  number), never the database layer directly. Rendered server-side; no login.

## Data model

None. No new tables or columns this step. `sources.filename` is used directly as
the sheet's source label.

## Interface language

Romanian with correct diacritics.

## Tests

- Evaluare Națională sheet route returns the expected exercises for a subject/number, in source
  order, skipping hidden exercises, with filenames present.
- Empty / no-match cases render a friendly message.
- Existing demo browse tests keep passing.

## Docs

- `README.md`: add Evaluare Națională sheet usage.
- `specs/roadmap.md`: mark Step 2 done when it ships.
- `specs/decisions.md`: record the deferrals and the EN-sheet definition.
