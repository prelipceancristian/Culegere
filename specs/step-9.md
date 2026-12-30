# Step 9: Use transcribed text in worksheets

Status: Spec written

## Goal

Make every worksheet render exercises from their transcribed LaTeX text when a
transcription exists, falling back to the crop images only when one is missing,
so sheets are searchable, reflowable and print crisply.

## Context

- Backlog card: issue "Use transcribed text in worksheets" (Blocks #30). This is
  the next sequential spec file; roadmap row 9 ("Usage limits, invitations,
  hosting") is unrelated and its numbering only collides by name.
- Existing pieces to build on: the exercise dict already carries
  `transcription_latex` (and `choices_json`), the shared `_sheet_entries.html`
  partial (used by personalised, chat and MCP sheets) already renders LaTeX for
  *generated* entries, KaTeX assets are served locally at `/static/katex/` and
  auto-render is wired globally in `base.html`, and snapshots are standalone
  copies of the full exercise dict so a transcription is already frozen into a
  saved sheet.
- Today non-generated (bank) entries render only their crop images; the
  Evaluare Națională sheet has its own inline image loop and renders no
  transcription. The AI transcription in the bank is unused on sheets.

## Decisions (was: open questions)

| Topic | Decision |
| --- | --- |
| Crop image alongside transcription | **Dropped** when a transcription exists. When `transcription_latex` is present it is the sole rendition of the statement; the crop images are not shown for that exercise. |
| Always-on vs per-sheet choice | **Always on.** No toggle, flag or per-sheet setting. A transcription, when present, is always rendered instead of images. Exercises without one keep their images, so un-enriched files still print. |
| Which sheets change | **All worksheet outputs:** personalised, chat and MCP sheets (via `_sheet_entries.html`) and the Evaluare Națională sheet (`en_sheet.html`). The bank exercise/source browse pages are unchanged — they keep showing crops and the existing "Transcriere" block. |
| Choices | When an exercise has `choices_json` it is rendered as a choices list beneath the transcription, mirroring what generated entries already do. |
| Line-break handling | Transcriptions are run through the existing `format_generated_text` filter so literal `\\` outside math become real line breaks, matching generated entries and keeping math spans intact. |
| Exercise numbering on sheets | Unchanged: the sheet keeps its existing label/source layout. The transcription replaces the image block, not the source label or the "Deschide exercițiul" link. |
| Fallback granularity | Per exercise, not per part. A transcription covers the whole exercise; presence/absence decides image vs text for the entire entry. |
| Answer keys | Still not rendered on any sheet (existing deferred item); unchanged. |

## Scope

Included:

- Non-generated (bank) sheet entries render their `transcription_latex`
  (LaTeX, auto-rendered by the existing KaTeX setup) and, when present, a
  choices list from `choices_json`, in place of the crop images.
- When `transcription_latex` is absent or blank, the entry falls back to the
  existing crop-image rendering (unchanged), and keeps its source label and
  "Deschide exercițiul" link.
- The Evaluare Națională sheet (`en_sheet.html`) switches from its inline image
  loop to the same transcription-then-image fallback, reusing the shared
  partial where that keeps its existing source-label and layout the same.
- Transcriptions on sheets are run through `format_generated_text` so line
  breaks and maths render the same way generated entries already do.
- Tests and README updates.

Out of scope / deferred:

- Any bank-schema change; `transcription_latex` and `choices_json` already exist.
- Changing the bank browse/exercise pages, enrichment, or CLI.
- A per-sheet or global toggle for transcription rendering (decided always-on).
- Showing the crop image alongside a transcription.
- Answer keys, item-type enums, and difficulty/notes on sheets (existing
  deferred items).
- Google Forms, persistent sheet history (issue #12), login/limits (Step 9).

## Design

### Sheet entry rendering

- `_sheet_entries.html` gains a branch for bank entries: when
  `exercise.transcription_latex` is a non-blank string, render a
  `.transcription` block with `{{ exercise.transcription_latex | format_generated_text }}`
  and, if `exercise.choices_json` parses to a non-empty list of choices, a
  `<ul class="choices">` list, exactly as generated entries do. The crop-image
  block is not rendered in this case.
- When `transcription_latex` is missing or blank, the existing image block
  (images + source label + "Deschide exercițiul" link) is rendered unchanged.
- The source label and "Deschide exercițiul" link stay for *both* branches; only
  the image `<img>` loop vs the transcription `<div>` switch based on
  transcription presence. (Generated entries keep their current behaviour of
  showing no source label and no link — unchanged.)
- KaTeX auto-render in `base.html` already typesets the `$…$` / `$$…$$` /
  `\(…\)` / `\[…\]` delimiters, so no new KaTeX wiring is needed. Romanian
  diacritics pass through as UTF-8 text outside math.

### Choices

- `choices_json` is already stored as JSON text. The template needs the parsed
  list; expose it either by parsing in the entry-building code (preferred) or by
  a small Jinja global/filter. Prefer building a ready `choices` list on the
  entry in the same place `_selection_entries` and the EN/personalised handlers
  build entries, so templates stay logic-free. For snapshots this is already
  covered because the full exercise dict (including `transcription_latex` and
  `choices_json`) is copied into the snapshot.

### Evaluare Națională sheet

- `en_sheet.html` currently loops images inline and never renders text. Replace
  that entry body with the same transcription-then-image logic. The EN sheet
  keeps its own heading/form and "Sursa: …" label; only the exercise body
  (text vs image) changes, by routing it through the shared `_sheet_entries.html`
  partial or an equivalent inline branch with identical markup.

### No data change

- No database migration, no new columns, no change to how transcriptions are
  produced or stored. Rendering only.

## Acceptance criteria

1. A bank exercise with a non-empty `transcription_latex` renders on a
   personalised, chat and MCP sheet as typeset LaTeX text (KaTeX-rendered maths,
   correct Romanian diacritics) with its choices list when `choices_json` has
   choices, and **no** crop image for that exercise. Its source label and
   "Deschide exercițiul" link are still present.
2. A bank exercise without a transcription (or with a blank one) renders its
   crop images exactly as today, with source label and "Deschide exercițiul"
   link; the sheet continues to print correctly for un-enriched files.
3. In a single sheet mixing transcribed and non-transcribed exercises, each
   exercise follows its own branch (text where transcribed, image otherwise),
   and both print together on A4 without errors; `page-break-inside: avoid` is
   preserved.
4. The Evaluare Națională sheet renders transcription text (with choices where
   present) instead of images for transcribed exercises and images for the rest,
   keeping its "Sursa: …" label and subject/number form.
5. Generated entries are unchanged: they still render LaTeX + choices, no source
   label, no "Deschide exercițiul" link.
6. `format_generated_text` is applied to transcriptions so literal `\\` outside
   maths become real line breaks and maths spans are left intact (assert on the
   rendered HTML for a transcription containing a `\\` and a `$…$` span).
7. The bank browse/exercise pages are unchanged: exercises still show their crop
   images and the existing "Transcriere" block; no schema change (schema stays
   v3).
8. `uv run pytest`, `uv run ruff check` and `uv run ruff format --check` are
   clean; existing browse/EN/personalised/chat/MCP tests pass (updated only
   where sheet markup changed); sample-dependent tests skip when `samples/` is
   absent.
9. Manual check with the local bank: open a personalised, an Evaluare Națională
   and a chat sheet containing transcribed exercises, confirm maths and
   diacritics render crisply on screen and in print preview (A4), confirm an
   un-transcribed exercise in the same sheet still prints its crop image, and
   verify the printed output no longer shows crop images for transcribed
   exercises.

## Dependencies

- Existing `transcription_latex` and `choices_json` columns and their presence
  on exercise dicts (no schema work needed).
- Shared `_sheet_entries.html` partial, `base.html` KaTeX auto-render and local
  `/static/katex/` assets, and the `format_generated_text` filter.
- No dependency on #30 (blocked item) for the rendering itself; the feature is
  useful as soon as transcriptions exist in the bank.