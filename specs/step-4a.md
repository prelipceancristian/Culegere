# Step 4a: Grade 8 manual extraction preview

Status: Implemented

## Goal

Add a deterministic parser for digital maths manuals and a dry-run command that
writes the planned exercise crops plus a contact sheet for a manual section
(section 1.1 of the grade 8 manual), without touching the bank.

## Findings from the section 1.1 test (2026-12-24)

Sample: `samples/manuals/matematica-8-2025.pdf` — Matematică, Clasa a VIII-a
(2025), 228 pages, digital PDF with an embedded text layer.

Section 1.1 is printed pages 10–14 (PDF pages 12–16):

- p. 10–12: lesson opening (`Lecția 1: Mulțimi definite printr-o proprietate
  comună a elementelor lor`), theory, `Exemple`.
- p. 12: `Investigație` group activity.
- p. 13: `Probleme rezolvate` 1–5 (each with `Rezolvare`), then `Probleme
  propuse` 1.
- p. 14: `Probleme propuse` 2–10, then `Autoevaluare` 1–3.

There are 13 suitable problems (10 `Probleme propuse`, 3 `Autoevaluare`) and no
figures in them. `Probleme propuse` continues from p. 13 to p. 14 without
repeating its heading.

Extraction tests run on those 5 pages:

- **Existing exam AI prompt**: wrong selection (it returned `Exemple` and
  `Probleme rezolvate` as exercises), no section labels, and bounding boxes
  that clipped lines (systematically too short).
- **Manual-specific AI prompt** (only `Probleme propuse` + `Autoevaluare`):
  right selection, but boxes still clipped sub-item lines and overflow formulas
  on some problems (e.g. `Probleme propuse` 4 and 5, `Autoevaluare` 2).
- **Deterministic text-layer prototype**: line boxes reconstructed from
  pypdfium2 character boxes; found all 13 problems in order with exact line
  boxes. Edge cases: formula fragments can extend above the numbered line of
  their problem (item boundaries must be placed in the whitespace gaps, not at
  the next number's line top), section state must carry across page breaks
  without a heading, and sidebar icons/labels near the left margin must be
  excluded.

Conclusion: use deterministic text-layer segmentation for digital manuals.
Scanned manuals (no text layer) are out of scope.

## Scope

Included:

- Deterministic manual parser module (`manual.py` or similar): finds a section
  by its printed marker, finds `Probleme propuse` and `Autoevaluare` parts,
  splits numbered problems into planned exercises with exact image crops and
  metadata.
- CLI `import-manual` in dry-run mode: writes crop PNGs plus an `index.html`
  contact sheet for visual review; no bank writes and no AI calls.
- Tests and docs for the parser and dry run.

Out of scope (later steps):

- Bank schema changes, committing exercises, enrichment, search, browse, and
  `--enrich`/`--topic` flags (Step 4b).
- Personalised sheets (Step 4c).
- Scanned manuals / AI segmentation of manual pages.
- Figures in later sections — section 1.1's selected problems have no figures.
- Manual solutions/answers.

## Design

New module (e.g. `manual.py`) builds a list of planned exercises without
touching the bank:

1. **Find the section's pages.** Read the running section marker printed at a
   top corner of each page (e.g. `1.1`) from the text layer. `--section 1.1`
   takes the contiguous run of pages whose header marker is `1.1` (PDF pages
   12–16 for the sample). If the section is not found or the pages have no
   text layer, fail with a clear error before writing anything.
2. **Walk lines with state.** Build text lines (text + bbox) from pypdfium2
   character boxes. Drop page headers, page numbers and left-edge sidebar
   material from the content region.
3. **Track parts across pages.** Recognised headings switch the active part:
   `Probleme propuse` and `Autoevaluare` are included; theory/other headings
   (`Cuvinte-cheie`, `Utilitate`, `Situație problemă`, `De reținut`,
   `Observații`, `Exemple`, `Investigație`, `Probleme rezolvate`, etc.) end
   inclusion. The active part carries over page breaks, so `Probleme propuse`
   2–10 on p. 14 belong to that part even though its heading is only on p. 13.
4. **Find problems.** Inside included parts, a problem starts at a line
   beginning with `^\d+\.` at the content x position; its printed label is its
   number. Sub-items `a.`, `b.`, `c.`, `d.` and formulas stay inside the same
   problem. A problem ends before the next problem's start, before the next
   heading, or at the end of the section. If a problem continues across a page
   break, its pieces become multiple images of the same exercise.
5. **Crop boxes.** Use the union of the text-line boxes that belong to the
   problem, with a small padding (about 3 pt). Place boundaries in the
   whitespace gap between adjacent problems, so an overflow formula of the next
   problem is not pulled into the previous crop and the previous crop does not
   cut its own last line. Exclude sidebars/icons by clamping to the problem's
   content columns.
6. **Planned metadata.** Each planned exercise has: section/part label
   (`"1.1 Probleme propuse"`, `"1.1 Autoevaluare"`), printed problem number
   (e.g. `"4"`), running order (`position`), page number(s), crop box(es) and
   rendered crop image(s).

### CLI (dry run)

```
uv run python -m culegere.cli import-manual PDF --section 1.1 --dry-run
    [--out DIR] [--scale S]
```

- `--section` is required; `--dry-run` is required in this step (without it
  the command exits with a clear message that bank import arrives in Step 4b).
- Writes one PNG per planned image plus `index.html` (crop, section/part,
  printed number, page) to `--out DIR` (default `out/manual-<section>`) and
  prints the counts. Default `--scale 3.0`.
- Does not create or modify a bank, does not call AI, needs no API key.

## Acceptance criteria

1. Parser unit test on `samples/manuals/matematica-8-2025.pdf` section 1.1
   (skipped if `samples/` is absent): returns 13 planned exercises in order —
   `Probleme propuse` 1–10, then `Autoevaluare` 1–3 — with labels `"1.1
   Probleme propuse"` / `"1.1 Autoevaluare"` and printed numbers 1–10 / 1–3;
   no `Exemple`, `Probleme rezolvate` or `Investigație` items.
2. Crop accuracy on known edge cases: each item's box contains all of its own
   text lines (including sub-items a)–d) and overflow formulas) and does not
   overlap the next item's lines; checked explicitly for `Probleme propuse` 4
   and 5 and `Autoevaluare` 2. Boxes exclude page headers, page numbers and
   sidebars (tests assert against text-line boxes; contact sheet allows visual
   inspection).
3. Multi-part problems stay one exercise; a problem continuing across a page
   break yields one exercise with multiple image parts (covered by a synthetic
   fixture).
4. CLI `import-manual ... --section 1.1 --dry-run --out <tmp>` writes one PNG
   per planned image plus an `index.html` contact sheet listing all 13
   exercises, and does not create or modify a bank directory. Unknown section
   or a PDF without a text layer fails with a clear error before writing.
5. `uv run pytest` passes and `uv run ruff check` is clean; existing tests keep
   passing.

## Open questions

None blocking. (The personalised-sheet open questions belong to Step 4c.)

## Dependencies

- Sample manual: `samples/manuals/matematica-8-2025.pdf` (present; not in Git).
- No AI calls and no API key in this step.
