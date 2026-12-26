# Step 12: Polished, consistent worksheet format and design

Status: Spec written

## Goal

Give every worksheet type (personalised, chat, MCP and Evaluare Națională) one
shared, print-ready layout — a common header with the sheet name, numbered
exercises and page numbers, plus polished A4 typography and spacing — so all
sheets look clean and professional instead of each printing with its own bare
layout.

## Context

- Backlog card: issue "Polished, consistent worksheet format and design for all
  worksheets". This is the next sequential spec file; it does not collide with
  roadmap numbering (roadmap rows are unrelated names).
- Depends on #30 (`specs/step-10.md`, worksheet layout and working space) and
  builds on #29 (`specs/step-9.md`, transcribed text in worksheets). Both are
  implemented: every sheet exercise already renders transcription-first (image
  fallback) through the shared `_sheet_entries.html` partial, and is followed by
  a fixed 3 cm `.workspace` block, with `page-break-inside: avoid` on
  `.sheet-exercise` and `@page { margin: 0 }` / `body { padding: 1.5cm }` in the
  print CSS.
- Existing pieces to build on: the four sheet templates
  (`en_sheet.html`, `personalised_sheet.html`, `chat_sheet.html`,
  `mcp_sheet.html`) each extend `base.html`, each carry their own `<h1>` and a
  `no-print` print button, and each `{% include "_sheet_entries.html" %}` for the
  exercise body. All CSS lives in `base.html`; KaTeX is loaded globally and
  auto-renders `$…$` / `$$…$$` / `\(…\)` / `\[…\]`.
- Today the four sheets differ in their headings ("Evaluare Națională — …",
  "Fișă personalizată", "Fișă generată în chat", "Fișă Culegere"), have no
  exercise numbering, no page numbers, and no shared header markup; the exercise
  body is the only shared piece. This step unifies the chrome around that body.

## Decisions (was: open questions)

| Topic | Decision |
| --- | --- |
| One shared header | **Yes.** A single `_sheet_header.html` partial renders the sheet name, a subtitle line, and the exercise count; all four sheet templates include it instead of their own `<h1>`. The per-sheet name is passed in as a variable, so the partial stays generic. |
| Sheet name per type | Each type keeps its own name, passed to the shared header: EN — "Evaluare Națională — Subiectul {roman}, exercițiul {n}"; personalised — "Fișă personalizată"; chat — "Fișă generată în chat"; MCP — "Fișă Culegere". The names are unchanged from today; only their markup is unified. |
| Exercise numbering | **Sequential 1..N across the whole sheet**, rendered as a bold number before each exercise statement. Numbering is computed in the shared `_sheet_entries.html` partial from the loop index (`loop.index`), so every sheet type gets identical numbering with no per-type code. The EN sheet's existing per-exercise "Sursa: …" label is unchanged; the number is a new, separate element. |
| Page numbers | **CSS-generated page numbers** via `@page` margin boxes (`@bottom-center { content: counter(page) " / " counter(pages); }`), not per-page markup. This is the only reliable way to number pages in a browser print flow without a pagination engine. |
| Where the header repeats | The header (name + subtitle) prints **once at the top of the sheet**, not on every page. Page numbers (via `@page`) are the only per-page element. |
| Print margins | Keep `@page { margin: 0 }` and `body { padding: 1.5cm }` as the print geometry, but add a bottom margin box for the page number so it does not collide with the working space. The page-number box lives in the `@page` margin area, outside the body padding. |
| Typography | A single, deliberate type scale for sheets: a serif body for the statement text (print-friendly), a clear heading size for the sheet name, and consistent spacing between exercises. Reuse the existing system font stack for the app chrome; only the sheet content area gets the print-oriented type. |
| Which views change | **Only the four sheet templates and the shared partials/CSS.** The bank browse, exercise detail, sources index, chat page and forms are unchanged. |
| Answer keys | Unchanged: sheets still render statement + choices + working space only, never answers (asserted by step 10's tests, which must keep passing). |
| Working space | Unchanged: the fixed 3 cm `.workspace` and the `page-break-inside: avoid` behaviour from step 10 are preserved; this step only restyles the chrome around them. |
| Legacy export path | `experiments/step0/export.py` (the old `worksheet_html`/`export_worksheet` path) is **out of scope**; it is a separate, non-web export and is not one of the four worksheet types. |

## Scope

Included:

- A shared `_sheet_header.html` partial rendering the sheet name, a subtitle
  line and the exercise count, included by all four sheet templates in place of
  their individual `<h1>`.
- Sequential exercise numbering (1..N) rendered in the shared
  `_sheet_entries.html` partial, so every sheet type numbers its exercises
  identically.
- CSS page numbers via `@page` margin boxes, so every printed sheet shows
  "page X / Y" at the bottom of each page.
- Polished, print-oriented typography and spacing for the sheet content area
  (heading, statement text, source label, choices, working space) tuned for A4,
  in `base.html`.
- A consistent print button / toolbar treatment across the four sheets (kept
  `no-print`), so the on-screen controls look the same on every sheet.
- Tests asserting the shared header, numbering and page-number CSS are present
  on all four sheet types, and README updates.

Out of scope / deferred:

- Any bank-schema change; this is purely template + CSS.
- Per-sheet or per-exercise layout overrides (one shared layout for all).
- A real pagination engine or per-page header repetition (page numbers are the
  only per-page element, via CSS).
- Changing the bank browse, exercise detail, sources index, chat page or forms.
- Answer keys on sheets (unchanged; still never rendered).
- The legacy `experiments/step0/export.py` worksheet path.
- Persistent sheet history (PBI-13), login/limits (PBI-9), Google Forms.

## Design

### Shared header partial (`_sheet_header.html`)

- A new partial renders, inside a `.sheet-header` block:
  - the sheet name as an `<h1 class="sheet-title">`,
  - a subtitle line (e.g. the exercise count, "N exerciții") as a
    `.sheet-subtitle`,
  - nothing else — the print button stays in each template's `no-print` toolbar.
- Each sheet template sets a `sheet_title` (and optional `sheet_subtitle`)
  variable and includes the partial, replacing its own `<h1>`:
  - `en_sheet.html`: `sheet_title = "Evaluare Națională — Subiectul {roman}, exercițiul {n}"`, subtitle from the subject/number.
  - `personalised_sheet.html`: `sheet_title = "Fișă personalizată"`.
  - `chat_sheet.html`: `sheet_title = "Fișă generată în chat"`.
  - `mcp_sheet.html`: `sheet_title = "Fișă Culegere"`.
- The subtitle is the exercise count ("N exerciții") computed from `entries`
  length, so the header is informative and identical in shape across types.

### Exercise numbering (`_sheet_entries.html`)

- At the top of each `.sheet-exercise`, before the transcription/image branch,
  render a `<span class="sheet-number">{{ loop.index }}.</span>` (bold). The
  number is the sequential position in the sheet, not the bank exercise number,
  so a sheet always reads 1, 2, 3, … regardless of source.
- The number applies to bank and generated entries alike (the loop index covers
  both), so a mixed sheet numbers continuously.
- The existing source label ("Sursa: …") and "Deschide exercițiul" link are
  unchanged; the number is a new leading element.

### Page numbers (CSS)

- In `base.html`'s `@media print` block, add `@page` margin boxes:
  `@page { margin: 0; @bottom-center { content: counter(page) " / " counter(pages); } }`.
  The page number renders in the page margin, below the body's 1.5 cm padding,
  so it never overlaps the working space.
- The page number is print-only; on screen it is not shown (no screen
  equivalent is needed).

### Typography and spacing (CSS in `base.html`)

- Add a sheet-specific type scale scoped to the sheet content (e.g. a
  `.sheet` wrapper or the existing `.sheet-exercise`/`.sheet-header` classes):
  - `.sheet-title`: a clear, larger heading (e.g. 1.5rem, bold, with a bottom
    rule separating it from the exercises).
  - `.sheet-subtitle`: a muted, smaller line under the title.
  - `.sheet-number`: bold, inline, with a small right margin.
  - Statement text: a serif stack for print legibility (e.g.
    `Georgia, "Times New Roman", serif`) applied to the transcription/statement
    area, with comfortable line-height.
  - `.sheet-exercise`: consistent vertical rhythm (padding/margin) so exercises
    are evenly spaced; keep `page-break-inside: avoid`.
  - `.sheet-source` and `.exercise-links`: keep, restyled to a consistent muted
    size.
- The app chrome (header, nav, forms, chat) keeps the existing system-ui stack;
  only the sheet content area gets the print-oriented type.
- The `@media print` block keeps `@page { margin: 0 }`, `body { padding: 1.5cm }`,
  the `.workspace { min-height: 3cm }` rule, and the `page-break-inside: avoid`
  on `.sheet-exercise`; it adds the page-number margin box and any print-only
  spacing tweaks, without overriding the working space.

### No data change

- No schema, query or handler change. The header title/subtitle and the exercise
  count are derived from data already passed to the templates (`entries`,
  `subject`, `number`, `roman`). Only templates and CSS change, plus tests.

## Acceptance criteria

1. All four sheet types (personalised, chat, MCP and Evaluare Națională) render
   the shared `_sheet_header.html` partial: each page contains a single
   `.sheet-header` with a `.sheet-title` (the correct per-type name) and a
   `.sheet-subtitle` showing the exercise count. Assert on the rendered HTML of
   each route.
2. Exercises are numbered sequentially 1..N on every sheet type, including
   generated entries, via the shared `_sheet_entries.html` partial. Assert each
   `.sheet-exercise` begins with a `.sheet-number` whose text is `1.`, `2.`, …
   in order, and that a mixed bank+generated sheet numbers continuously.
3. The print CSS contains a `@page` margin box that renders a page number
   (`counter(page)` / `counter(pages)`), and the page number is print-only (not
   present in the screen layout). Assert the `@page` rule and the
   `@bottom-center` content are present in the served CSS.
4. The sheet content area uses the polished type scale (serif statement text,
   distinct `.sheet-title`/`.sheet-subtitle`/`.sheet-number` styles) while the
   app chrome keeps the existing system-ui stack; assert the relevant CSS rules
   are present and scoped to the sheet content.
5. Step 10's layout guarantees are preserved: `.sheet-exercise` still has
   `page-break-inside: avoid` / `break-inside: avoid`, `.workspace` still has
   `min-height: 3cm` (screen and print), and no answer key is rendered. The
   existing step 10 tests keep passing.
6. The bank browse, exercise detail, sources index, chat page and forms are
   unchanged; no database schema change (schema stays v3).
7. `uv run pytest`, `uv run ruff check` and `uv run ruff format --check` are
   clean; existing sheet tests pass (updated only where sheet markup gained the
   header/number elements); sample-dependent tests skip when `samples/` is
   absent.
8. Manual check with the local bank: print a personalised, a chat, an MCP and an
   Evaluare Națională sheet, confirm each shows the shared header with the
   correct name and exercise count, numbered exercises, a page number on each
   printed page, clean A4 typography and spacing, no exercise split at a page
   boundary, and no answer key.

## Dependencies

- #30 (`specs/step-10.md`): the shared `_sheet_entries.html` partial, the
  `.workspace` block and the print CSS this step restyles around.
- #29 (`specs/step-9.md`): the transcription-first rendering already in the
  shared partial, which the numbering and typography wrap without changing.
- Existing `base.html` CSS, the four sheet templates, and the sheet routes/tests
  for personalised, chat, MCP and EN sheets.
- No dependency on the bank schema, on answers being present, on PBI-13
  history, or on login/limits (PBI-9).