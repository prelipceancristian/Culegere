# Step 11: Readable exercise browsing

Status: Implemented

## Goal

Make exercises legible while browsing a source or a personalised match list by
replacing the small fixed-size thumbnail card with a full-width, one-per-row
feed that renders the transcription inline (KaTeX) when present and otherwise
shows a larger, row-width crop image, with the whole row linking to the full
exercise page.

## Context

- Backlog card: issue "Readable exercise browsing". This is the next sequential
  spec file; it does not collide with roadmap numbering (roadmap rows are
  unrelated names).
- Builds on the transcription-first rendering already established on sheets in
  `specs/step-9.md` (transcription when present, image otherwise) and, like it,
  is a content-rendering change only — not a visual redesign (that is backlog
  #11, a UI overhaul, and #15, mobile) and not a data change.
- Existing pieces to build on: the exercise dict already carries
  `transcription_latex`; KaTeX assets are served locally at `/static/katex/` and
  auto-render is wired globally in `base.html` (delimiters `$$…$$`, `\[…\]`,
  `$…$`, `\(…\)`, `throwOnError: false`); the `format_generated_text` Jinja
  filter is registered in `webapp.py` and turns literal `\\` outside maths into
  real line breaks; the detail page (`exercise.html`) already shows the full
  crop images and a "Transcriere" block.
- Today the two browse/list views render the fixed-size thumbnail card:
  `source.html` uses `.exercise` (image capped at 260×160 via `.exercise img`),
  and `personalised_form.html` uses `.match` (image capped at 200×120 via
  `.match img`). Neither renders a transcription when the exercise *also* has a
  crop image (each currently shows the transcription only in the no-image
  branch).

## Decisions (was: open questions)

| Topic | Decision |
| --- | --- |
| Layout shape | **Full-width feed, one exercise per row, not a grid.** Each exercise is a single horizontal/stacked row that spans the content width; the existing two-column thumbnail layout is dropped. |
| Transcription vs image | **Transcription-first, image fallback.** When `transcription_latex` is a non-blank string it is rendered inline (auto-rendered by the existing KaTeX setup) and the crop image is **not** shown in the row. When there is no transcription the row shows the crop image, scaled up to the row width (no 260×160 / 200×120 cap) so it is actually readable. |
| Which image when several | **The first part image only** (`exercise.images[0]`), matching the current single-thumbnail behaviour; the ratio (aspect) of that crop is preserved. The detail page continues to show all parts. |
| Whole-row click | The entire row is clickable to the detail page (`/sources/{source_id}/exercises/{id}`), not just the image/meta link, so the feed is one tap/click away from the full view. |
| Crop image on the detail page | **Unchanged.** The detail page keeps showing all crop images (and the transcription block), so the crop stays available for verification. |
| Which views change | **Both current list views:** `source.html` (source exercise list) and `personalised_form.html` (topic match list). The two-page **sources** index and sheet outputs are unchanged. |
| Choices in the list | **Not shown.** The match/source list renders the statement only (transcription or image), not `choices_json`; that mirrors the current thumbnails and keeps the feed scannable. |
| Retention of existing chrome | The per-exercise metadata (number/section label, `ascuns`/`editat` badges, topic badges, answer summary in `source.html`, and the checkbox in `personalised_form.html`) stays, relocated into the full-width row; nothing is removed except the thumbnail size caps and the redundant two-column split. |
| Line-break handling | Transcriptions on the browse/list views are run through `format_generated_text`, exactly as sheets do, so literal `\\` outside maths become real line breaks and maths spans stay intact. |
| Typeface / typography | Reuse the existing `.transcription { white-space: pre-wrap; … }` style (with `format_generated_text` applied), so text and maths reflow within the row; no new fonts or sizes beyond removing the image caps. |

## Scope

Included:

- `base.html`: change `.exercise`/`.match` from a two-column thumbnail layout to
  a full-width, stacked row (one exercise per row, full content width); remove
  the fixed image caps (`.exercise img { max-width: 260px; max-height: 160px }`
  and `.match img { max-width: 200px; max-height: 120px }`) and instead let a
  fallback crop image scale to the row width while preserving its aspect ratio
  (e.g. `max-width: 100%; height: auto`); keep the image border for clarity.
- `source.html`: for each exercise, render `transcription_latex` (run through
  `format_generated_text`) in a `.transcription` block when present, keeping the
  existing number/section label, badges, answer summary and the link to the
  detail page; otherwise render the (larger) crop image. The whole row links to
  the detail page. The image link is dropped when a transcription is present
  (no dual-link).
- `personalised_form.html`: same transcription-or-image switch per matched
  exercise, keeping the checkbox, the number/section label, the source filename
  and the topic badges; the whole row links to the detail page (the checkbox and
  its label remain interactive — see "Design").
- Make the whole row clickable on both views while preserving any in-row
  control (the checkbox in the match list) as usable.
- Tests (update the existing web tests that assert on list markup) and README
  updates.

Out of scope / deferred:

- Any bank-schema change; `transcription_latex` already exists and no migration
  is needed.
- The full UI overhaul (backlog #11), mobile/responsive work (backlog #15), and
  the visual redesign of the detail page.
- A lightbox; the "full-size view" is the existing detail page
  (`exercise.html`), which already exists and satisfies "without losing
  context" via its "← {source filename}" back-link.
- Sheet outputs, the Evaluare Națională sheet, chat/MCP views, `sources.html`
  (the source index), enrichment, CLI, and choices rendering in the list.
- Displaying the crop image alongside a transcription, or showing all image
  parts in the list.
- A per-view toggle for transcription vs image (always transcription-first).

## Design

### Feed layout

- `.exercise` and `.match` become a full-width container (no fixed two-column
  flex of image + meta): a vertical stack spanning the content width, with one
  exercise per row separated by the existing bottom border. The meta (label,
  badges, source filename, answer summary) sits above or below the statement as
  a compact header/footer of the row, not in a fixed-width side column.
- List semantics are preserved: `source.html` keeps its `groups` / headings;
  `personalised_form.html` keeps its `ul.match-list`.

### Row rendering branch (both views)

Where today the template shows the thumbnail:

- If `exercise.transcription_latex` is a non-blank string: render
  `<a class="exercise-row" href="…">` wrapping a `.transcription` block with
  `{{ exercise.transcription_latex | format_generated_text }}`, and do **not**
  render the crop image. The transcription is auto-rendered by the existing
  global KaTeX hook (no new wiring).
- Otherwise (no transcription, or blank): render the same clickable row wrapping
  the crop image `<img src="/{{ exercise.images[0].filename }}" …>` scaled to
  the row width (aspect preserved, no fixed cap), with a readable `alt`.
- The existing `{% if not exercise.images and exercise.transcription_latex %}`
  transcription-only special case in `source.html` is folded into the single
  transcription-first branch above, so there is exactly one rendering rule.

### Whole-row click and the checkbox

- `source.html`: the already-linking image/meta become a single wrap so the
  entire row (label + statement/image + answer summary) is one link to
  `/sources/{source_id}/exercises/{id}`. No nested anchors: image and text links
  are merged into the one row link.
- `personalised_form.html`: the match list is a `<form>` whose `exercises`
  checkboxes drive the sheet, so a whole-row link would conflict with the
  form. Instead of wrapping the whole row in an `<a>` (invalid alongside the
  form's checkbox), the row is made clickable with the same pattern already in
  use elsewhere in the app: keep the `<input type="checkbox">` functional and
  give the statement/label their own link to the detail page, while the
  checkbox and its label remain a separate, non-navigating control. The
  filename and badges also link. (This preserves "the whole row is clickable to
  the detail page" without breaking the selection form.)

### CSS changes (all in `base.html`)

- Remove `.exercise img { max-width: 260px; max-height: 160px; … }` and
  `.match img { max-width: 200px; max-height: 120px; … }`.
- Add a rule so the fallback crop image fills the row width while keeping its
  aspect ratio, e.g. `.exercise img, .match img { max-width: 100%; height: auto;
  border: 1px solid #ddd; }`.
- `.exercise` and `.match` become stacked (block) rows rather than a flex of a
  separate image column; the `.meta` becomes a normal block inside the row.
- Reuse `.transcription { white-space: pre-wrap; }` so transcription text wraps
  and reflows; maths spans are rendered by KaTeX and left as-is by
  `format_generated_text`.
- Print behaviour is not a concern for these two browse views (they are
  `no-print` where relevant — the match list is inside a `no-print` form, and
  the source list is a screen view), so no `@media print` changes are required.

### No data change

- No schema, no query, no handler change is required for the data itself; the
  exercise dict already includes `transcription_latex` and `images`. Only
  templates and CSS change, plus tests.

## Acceptance criteria

1. On a source page (`/sources/{id}`) with an exercise that has a non-empty
   `transcription_latex`, the exercise renders its transcription inline as one
   full-width row — KaTeX-rendered maths and correct Romanian diacritics — and
   **no** crop image is shown for that exercise; the row (label, statement,
   answer summary) links to the exercise's detail page.
2. On the same source page, an exercise **without** a transcription renders its
   crop image scaled to the row width (no 260×160 / 200×120 thumbnail cap,
   aspect ratio preserved) and still links to the detail page.
3. On a personalised match list (`/sheets/personalised?topics=…`) the same
   transcription-first, image-fallback rule holds per exercise, with the
   checkbox, number/section label, source filename and topic badges preserved
   and the statement/label linking to the detail page while the checkbox
   remains a working, non-navigating control (submitting still passes the
   selected `exercises` ids unchanged).
4. The layout is a full-width feed, one exercise per row spanning the content
   width — not a two-column thumbnail grid — on both views. Assert the rendered
   HTML/CSS no longer contains the fixed image caps and that each exercise is a
   full-width row.
5. Transcription on the browse/list views is run through `format_generated_text`
   (assert a transcription with a literal `\\` outside maths and a `$…$` span
   renders the `\\` as a real line break and leaves the maths span intact).
6. The detail page (`exercise.html`) is unchanged: it still shows all crop
   images and its "Transcriere" block, so the crop remains available for
   verification.
7. No database schema change; purely template and CSS changes (plus tests).
8. `uv run pytest`, `uv run ruff check` and `uv run ruff format --check` are
   clean; existing web tests pass (updated only where list markup changed);
   sample-dependent tests skip when `samples/` is absent.
9. Manual check with the local bank: open a source containing transcribed and
   un-transcribed exercises and a personalised match list, confirm transcribed
   exercises are readable as text without opening them, un-transcribed
   exercises show a legible full-width crop, and clicking any row opens the
   detail page; confirm the match-list checkbox still selects/deselects and
   builds the sheet correctly.

## Dependencies

- Existing `transcription_latex` (and `images`) fields on exercise dicts; no
  schema work.
- Existing KaTeX local assets and the global auto-render hook in `base.html`,
  and the `format_generated_text` filter registered in `webapp.py`.
- The template/CSS knowledge established in `specs/step-9.md` and
  `specs/step-10.md` (shared transcription-first rendering and layout work on
  the `autonomous-develop` branch), which this step reuses per view rather than
  duplicating.
- No dependency on the UI-overhaul (#11) or mobile (#15) cards, which build on
  top of this legible feed; this step deliberately stays minimal.