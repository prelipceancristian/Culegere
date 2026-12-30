# Step 10: Worksheet layout and working space

Status: Implemented

## Goal

Give every printed worksheet a deliberate layout in which each exercise is
followed by a reserved blank area for the student's written work, exercises
never split across a page, and the answer key is never included.

## Context

- Backlog card: issue "Worksheet layout and working space" (Blocks #29). Numbering
  note: this is the next sequential spec file; the "Step 10" file name does not
  collide with a roadmap row by name (roadmap row 9 is unrelated).
- Depends on the just-implemented #29 ("Use transcribed text in worksheets",
  `specs/step-9.md`, branch `autonomous-develop`), whose outcome is that the
  shared `_sheet_entries.html` partial renders every bank exercise from its
  `transcription_latex` (with `choices_json` where present), falling back to
  crop images only when no transcription exists, and that the Evaluare
  Națională sheet (`en_sheet.html`) is rerouted through that same partial.
- Existing pieces to build on: the single `_sheet_entries.html` partial shared
  by the personalised, chat and MCP sheets (and — after step 9 — the EN sheet);
  the print CSS in `base.html` with `@page { margin: 0 }`,
  `page-break-inside: avoid` on `.sheet-exercise`, and `body { padding: 1.5cm }`;
  and the rule (unchanged here) that sheets render statements and choices only,
  never answers.
- Today exercises are stacked with no reserved writing room; the only relevant
  CSS is `page-break-inside: avoid` on `.sheet-exercise` and per-exercise
  bottom padding (`padding: .5rem 0 1.5rem` in `@media print`), which is not a
  deliberate working space.

## Decisions (was: open questions)

| Topic | Decision |
| --- | --- |
| Working space per exercise | Every sheet exercise is followed by a blank working area of a **fixed default height** (see "Design"), identical for every exercise. The issue's open question was answered in the description: same default space for now; revisit later. |
| Variation by type/difficulty | **None.** No per-type, per-difficulty or per-sheet control in this step. The fixed default applies to all exercises on all sheet types. |
| Where the space lives | A `.workspace` block rendered **inside** each `.sheet-exercise`, after the exercise body and source label, so the space is visually grouped with its exercise and the per-exercise `page-break-inside: avoid` keeps the exercise statement (and at least a minimum sliver of space) together. |
| How the space breaks across pages | The `.workspace` block is **allowed to break**: only the exercise statement (and a small minimum of working space) is protected by `page-break-inside: avoid`; the remaining working space flows onto the next page. This guarantees "no exercise cut in half" without forcing the next exercise onto a new page. |
| No answer key | Unchanged and now enforced by this step's checks: sheets render statement + choices + working space only. Answers (whether `answer` fields or answer-key images) are never rendered on any sheet. |
| Which sheets change | **All worksheet outputs** — personalised, chat, MCP and Evaluare Națională — via `_sheet_entries.html` (and `en_sheet.html` after step 9). The bank browse/exercise pages are unchanged. |
| Print vs screen | The working space shows in both screen and print layouts, sized with `min-height` so a fixed printed height is guaranteed without absolute positioning. |
| Unit | Working-space height is set in **cm** (print-oriented), matching the existing `cm`-based print margins. |

## Scope

Included:

- A blank working area after each exercise on every worksheet (personalised,
  chat, MCP, Evaluare Națională), rendered from the shared sheet partial so all
  sheet types get it identically.
- A fixed default working-space height per exercise, expressed as CSS
  `min-height` so it is robust across fonts and scaling; the value is a single
  constant in `base.html` CSS.
- Print CSS that protects the exercise statement from being split (keeps the
  existing `page-break-inside: avoid` on `.sheet-exercise`) while letting the
  working area flex and break across the page boundary, so no exercise is cut
  in half and the finished page is not mostly blank.
- Explicit confirmation (via tests) that no answer key is rendered on any sheet.
- Tests and README updates.

Out of scope / deferred:

- Per-type or per-difficulty working-space sizes (decided: single default).
- A per-sheet or per-exercise toggle for working space.
- Any bank-schema change; answers are neither stored differently nor rendered.
- Changing the bank browse/exercise pages, enrichment, or CLI.
- Answer keys on sheets (remains a deferred item; this step only *asserts* they
  are absent).
- Persistent sheet history (issue #12), login/limits (Step 9), Google Forms.

## Design

### Working space markup

- `_sheet_entries.html` adds, as the last child of each `.sheet-exercise`
  (after the transcription/image branch, source label and "Deschide exercițiul"
  link), an empty `<div class="workspace"></div>` (or an equivalent empty
  container) for every entry — bank and generated alike.
- The container carries no text; it is pure reserved space. It is
  `aria-hidden`, since it has no content.
- Because `en_sheet.html` is rerouted through the same partial in step 9, the
  EN sheet inherits the same working space; the spec does not add a second
  insertion point. (If `en_sheet.html` still rendered inline in a
  non-step-9 baseline, the same `.workspace` div is added to that inline loop
  instead — but the target is the shared partial.)

### Print and screen CSS

- In `base.html`:
  - `.sheet-exercise { page-break-inside: avoid; break-inside: avoid; }` stays,
    protecting the exercise statement **and** a minimum of following space from
    being split (see `.workspace` below).
  - `.workspace { min-height: 3cm; }` gives each exercise a fixed default of
    blank writing room (the chosen default; a plain constant, easy to change).
  - `@media print` keeps `.workspace { min-height: 3cm; }`; the print rule for
    `.sheet-exercise` continues to drop the border and reduce statement padding
    but must not otherwise override the working space.
- The default `3cm` is a judgement call: enough for a short written solution to
  a grade 5–8 exercise while keeping several exercises per page; it is recorded
  as the single constant to adjust later.
- Because only `.sheet-exercise` is `avoid` and `.workspace` is *not*, when a
  page fills the browser/print engine lets the tail of the (empty) working area
  break onto the next page rather than pushing the whole exercise. The exercise
  statement itself never splits.

### No answer key

- Sheets already render only statement + choices + source label. This step's
  tests assert the rendered sheet HTML contains no answer content (no answer-key
  image block, no `answer` field text) for exercises that have an answer in the
  bank, confirming the existing behaviour holds after the layout change.

### No data change

- No schema or data change; the working space is purely presentational CSS + a
  single markup line in the shared template.

## Acceptance criteria

1. Every sheet type (personalised, chat, MCP and Evaluare Națională) renders a
   blank working area after **each** exercise, including generated entries, via
   the shared `_sheet_entries.html` partial. Assert on the rendered HTML: each
   `.sheet-exercise` contains a `.workspace` element.
2. The working space has a single fixed default height (CSS `min-height`), the
   same for every exercise and sheet type; no per-type, per-difficulty or
   per-sheet variation exists anywhere in the code.
3. An exercise statement is never cut across a page: `.sheet-exercise` retains
   `page-break-inside: avoid`, so the exercise body (and its reserved work
   space) is kept together, while `.workspace` itself is breakable so a
   partially-filled page still breaks cleanly to the next exercise rather than
   leaving a mostly-blank page.
4. The answer key is not rendered: for a sheet containing an exercise that has
   an answer in the bank, the printed HTML contains no answer text and no
   answer-key image. (Answers are never added by this step either.)
5. The working-space change is applied only to sheet templates; the bank browse
   and exercise pages are unchanged, and no database schema change occurs.
6. Screen and print layouts both show the reserved space; the print preview on
   A4 shows each exercise followed by blank room and no exercise split at the
   page edge.
7. `uv run pytest`, `uv run ruff check` and `uv run ruff format --check` are
   clean; existing sheet tests pass (updated only where the sheet markup gained
   the `.workspace` element); sample-dependent tests skip when `samples/` is
   absent.
8. Manual check with the local bank: print a personalised (or chat) sheet and an
   Evaluare Națională sheet containing several exercises, confirm each exercise
   is followed by sufficient blank space, that no exercise is cut in half at a
   page boundary, that the answer key is absent, and that the layout uses pages
   without large trailing blanks.

## Dependencies

- #29 (`specs/step-9.md`, branch `autonomous-develop`): the transcription-first
  shared partial and the EN sheet rerouted through it. The working space is
  inserted in that same partial so all sheet types inherit it.
- Existing `_sheet_entries.html` partial, `base.html` print CSS, and the sheet
  routes/tests for personalised, chat, MCP and EN sheets.
- No dependency on the bank schema, on answers being present, on issue #12
  history, or on login/limits (Step 9).