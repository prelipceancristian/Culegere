# Step 18: Clean and intuitive UI overhaul

Status: Spec written

## Goal

Give the web app one consistent, professional look — a single shared stylesheet
and design tokens that every page (including the login screen) uses, clearer
navigation that shows the current page, and uniformly styled controls and page
layout — without changing any route, any Romanian label, or the printed
worksheet output.

## Context

- Backlog card: "Clean and intuitive UI overhaul". This is backlog #11, the
  visual redesign explicitly deferred by `specs/step-11.md` ("this step
  deliberately stays minimal … the full UI overhaul (backlog #11), and #15,
  mobile"). It does **not** collide with roadmap numbering; the roadmap's Step
  rows are unrelated names.
- Today there is **no app stylesheet**. All CSS is an inline `<style>` block in
  `src/culegere/templates/base.html` (lines 8–106): a `system-ui` stack,
  `body { max-width: 900px; margin: 0 auto; padding: 1rem; color: #222 }`, and
  ad-hoc hex colours (`#222`, `#0b5394`, `#a11`, `#eee`, `#ddd`, `#e8f1fb`,
  `#2d6a2d` …) repeated across selectors. The only CSS file served is KaTeX's
  own `/static/katex/katex.min.css`; `src/culegere/static/` contains `katex/`
  only. `login.html` does **not** extend `base.html`: it is a standalone
  document with its own divergent inline `<style>` (a 360px card on
  `#f4f7fb`), so the login screen does not match the rest of the app.
- `base.html` also carries the page chrome and scripts, not just CSS:
  - a `<header>` with the brand link "Culegere" and a flat `<nav>` of text
    links — Chat (`/`), Surse (`/sources`), Evaluare Națională
    (`/sheets/en`), Fișe personalizate (`/sheets/personalised`), and
    Deconectare (`/logout`) only when `authenticated` — with **no active-state
    indication** (no `aria-current`, no `.active`).
  - the local KaTeX + `auto-render` scripts and the global `renderMathInElement`
    hook (delimiters `$$…$$`, `\[…\]`, `$…$`, `\(…\)`, `throwOnError: false`),
    and the client-side `paginateSheets()` A4 pager introduced in
    `specs/step-12.md`.
  - the `@media print` block that hides `header, .no-print, form.picker` and
    all-but-current chat messages, plus `@page { size: A4; margin: 0 }`, the
    `.sheet-page` containers and `.sheet-page-footer`. The sheet content area
    already uses a deliberate serif type scale (`.sheet-title` Georgia 1.5rem
    with bottom rule, `.sheet-exercise .transcription` Georgia/Times) while the
    chrome keeps `system-ui` — this split is a settled decision in
    `specs/step-12.md` and must be preserved.
- Templates: 15 page templates plus 4 partials
  (`_sheet_header.html`, `_sheet_entries.html`, `_answer_key.html`, and
  `base.html`). `source.html` / `personalised_form.html` render the full-width
  transcription-first feed from `specs/step-11.md`; `source.html` /
  `exercise.html` render the Romanian type/topic/`ascuns`/`editat` badges from
  `specs/step-14.md` (`ITEM_TYPE_LABELS` in `core.py:29`:
  "alegere unică", "alegere multiplă", "adevărat/fals", "rezolvare scrisă").
- Routes: `/login`, `/logout`, `/`, `/chat` (POST), `/chat/reset`,
  `/sheets/chat/{id}` (+ `answer_key=true` and `/{id}/barem`),
  `/sheets/mcp/{id}` (+ `/barem`), `/sources`, `/sources/{id}`,
  `/sources/{id}/exercises/{id}`, `/sheets/en`, `/sheets/personalised`,
  `/sheets/personalised/sheet`, `/images/{path}`. All content routes are
  login-gated (`Depends(_require_login)`), per `specs/step-17.md`. `webapp.py`
  renders every page through `Jinja2Templates` with the `_template_context`
  processor (`webapp.py:136`) supplying only `authenticated`; filters and the
  `ITEM_TYPE_LABELS` global are registered at `webapp.py:142-147`. `/static` is
  mounted at `webapp.py:155`, so a new `src/culegere/static/app.css` is served
  with **no route change**.
- Interface text is already Romanian with correct diacritics throughout; this
  step preserves every existing string verbatim (it restyles, it does not
  reword). Buttons are currently unstyled browser-defaults ("Tipărește",
  "Creează fișa", "Trimite", "Conversație nouă", "Arată exercițiile",
  "Conectează-te"), and the 74-topic picker in `personalised_form.html` is a
  flat `fieldset`/checkbox list with no visual structure — these are the main
  rough spots.

## Scope

Included:

- Extract the app CSS out of `base.html` into a single shared stylesheet served
  at `/static/app.css` (the existing `StaticFiles` mount), linked from
  `base.html` **and** `login.html`, so there is one source of truth for
  styling. The KaTeX auto-render / `paginateSheets` scripts stay in `base.html`
  (moving JS is optional; see Open questions).
- Introduce design tokens as CSS custom properties on `:root` (brand/accent
  colour — default the existing `#0b5394` blue, text, muted, background,
  border, error `#a11`, spacing steps, radius, and the `system-ui` / Georgia
  font stacks) and rewrite the rules to reference them, so colours and spacing
  are defined once.
- Make `login.html` share the design system: it becomes a `base.html` child
  (or, if kept standalone, it imports the same `app.css` and brand markup) so
  the login screen looks like the rest of the app; its form and
  success/error behaviour stay exactly as in `specs/step-17.md`.
- Clearer navigation: keep the same four Romanian section links and the
  authenticated "Deconectare", and mark the current page in the nav (an
  `aria-current="page"` and/or a visible `.active` style), driven by the
  server (extend `_template_context` to expose the active nav key per route) so
  it needs no client JS and stays correct on all pages.
- Consistent controls and chrome: style `button`, `input`, `select`,
  `textarea`, the `.badge` (incl. `.badge.topic` / `.badge.type`), `.form.picker`
  / `.chat-form` / `.topics-grade` to one shared look, so every page's
  controls feel like the same app. The topic picker gets light grouping/spacing
  polish (spacing, section headings, hover states) without changing its
  behaviour or the `topics` query parameter.
- A consistent page rhythm: shared `.page-title`/content-container spacing so
  `sources.html`, `source.html`, `exercise.html`, `en_sheet_form.html`,
  `personalised_form.html` and `chat.html` open with the same heading and
  container treatment (the existing `body { max-width: 900px }` container stays
  or becomes a token; content width is not functionally changed).
- A `no-print` print toolbar restyle on the sheet pages (the "Tipărește" /
  "← Alege alte teme" / "Deschide fișa" controls) so the on-screen sheet chrome
  matches the app, with **no** change to the printable sheet content.
- Tests (`tests/test_step18.py`) asserting the shared stylesheet, tokens, active
  nav, and adapted login page, plus README/roadmap/decisions updates.

Out of scope / deferred (deliberately a single step):

- Any new feature, route, or page; any change to `core.py`, `db.py`, `chat.py`,
  `mcp.py`, `sheetstore.py` or the schema (schema stays v5). The only Python
  change is minimal and confined to `webapp.py` (the active-nav context and, if
  applicable, the login template rendering).
- The **print output and sheet content typography**: `.sheet-page`,
  `.sheet-exercise` padding/working space (3 cm), `.sheet-statement`
  `break-inside`, `.sheet-title`/`.sheet-number`/`.sheet-exercise
  .transcription` serif type, source label, choices, numbering, page-number
  footer and the `@page { size: A4; margin: 0 }` rule are **not** restyled
  (they are settled by `specs/step-10.md` and `specs/step-12.md` and their
  tests must keep passing unchanged).
- **Mobile / responsive work** — that is card #15. This step lays the tokens and
  the shared stylesheet that #15 will build its breakpoints on, but adds no
  media queries / small-screen layout of its own (the existing
  `viewport` meta and wrapping forms stay as they are; #15 composes on top of
  this step).
- Rewording any Romanian interface string or touching diacritics; no new
  labels beyond any minimal accessible additions the active-nav / button
  styling needs.
- The exercise **detail page** content blocks or any per-view layout beyond
  harmonising it to the shared system; the full-width feed from #31/`step-11.md`
  keeps its structure.
- Any new font download or web-font dependency; the app must keep working
  offline. Replacing the inline `<script>` in `base.html` with a
  `/static/app.js` is optional and only if trivial.

## Design

### Shared stylesheet and tokens

- New file `src/culegere/static/app.css` containing the whole app chrome style,
  headed by a `:root { … }` block of CSS custom properties:
  `--color-text`, `--color-muted`, `--color-background`, `--color-surface`,
  `--color-border`, `--color-accent` (default `#0b5394`), `--color-accent-soft`
  (the `.badge.topic` background `#e8f1fb`), `--color-success` /
  `--color-success-soft` (the `.badge.type` pair), `--color-error` (`#a11`),
  `--radius`, and spacing steps `--space-1..--space-4`. Selectors are rewritten
  to use `var(--…)` so a future palette change is a token edit, not a per-rule
  edit.
- `base.html` and `login.html` both `{% block %}`/link `app.css` via
  `<link rel="stylesheet" href="/static/app.css">` (alongside the KaTeX link in
  `base.html`). The former inline `<style>` block is removed from `base.html`
  (the `<script>`/KaTeX wiring and the `@media print` block move into `app.css`
  — see "Print safety").
- The print rules (`@media print`, `@page`, `.sheet-page`, `.sheet-exercise`,
  `.sheet-statement`, `.sheet-title`, `.sheet-number`, `.sheet-exercise
  .transcription`, page-number footer CSS) are copied into `app.css`
  **verbatim** or factored only to the extent that the rendered CSS text the
  step-12 tests assert on is unchanged (acceptance criterion 8 pins this).

### Header and active navigation

- The `<header>` keeps the same markup shape (brand + `<nav>`), restyled with
  tokens (accent on hover, active link marked). The active page is computed
  server-side: `_template_context` additionally returns `active_nav` (a key such
  as `"chat"`, `"sources"`, `"en"`, `"personalised"`) mapped from the request
  path, and `base.html` sets `aria-current="page"` (plus class `active`) on the
  matching link; unmatched paths set none. No client JS for navigation.
- The nav labels and link targets are unchanged: Chat (`/`), Surse
  (`/sources`), Evaluare Națională (`/sheets/en`), Fișe personalizate
  (`/sheets/personalised`), Deconectare (`/logout`) when `authenticated`.

### Login page

- `login.html` extends `base.html` (gets the shared `app.css`, the brand
  header, and consistent typography) and keeps its exact fields and texts
  ("Autentificare", "Nume utilizator", "Parolă", "Conectează-te", error
  "Nume de utilizator sau parolă incorecte."). If extending is judged too
  large (it means every `login.html` render supplies the base context), the
  alternative is a standalone page that imports the same `app.css` — decide in
  Open questions; either way its own divergent `<style>` is dropped.

### Controls and page rhythm

- A shared style for `button`, `input[type=text|password]`, `select`,
  `textarea` (padding, radius, border using tokens, focus outline), applied
  globally so "Tipărește" / "Creează fișa" / "Trimite" / "Conversație nouă" /
  "Arată exercițiile" / "Conectează-te" look alike; the existing
  `button:disabled` spinner/chat behaviour is preserved.
- `.badge` (and `.badge.topic` / `.badge.type`) unified on the token radius and
  spacing; `.error`, `.muted` keep their roles but derive from tokens.
- `.page-title`/`h1 h2` rhythm and the content container are aligned across
  pages; the topic-picker `fieldset`/`.topic-unit`/`.topic-option` get spacing
  polish only.

### No functional change

- No schema, query or handler change. No route list change. No store change.
  The KaTeX auto-render hook, `paginateSheets`, and the chat submit/reset
  JavaScript stay exactly as they are. Content context passed to templates is
  unchanged except the added `active_nav`.

## Acceptance criteria

1. **Quality gates.** `uv run pytest`, `uv run ruff check` and
   `uv run ruff format --check` are clean; sample-dependent tests skip when
   `samples/` is absent.

2. **One shared stylesheet.** `src/culegere/static/app.css` exists and is
   served at `/static/app.css` (200 via the `StaticFiles` mount); `base.html`
   and `login.html` both link to it and no longer carry a full divergent
   inline CSS block. Assert the served HTML of `/` and `/login` references
   `/static/app.css` and that `<style>` no longer holds the body/header/forms
   rules.

3. **Design tokens defined once.** The served CSS has a `:root` block of CSS
   custom properties (accent, text, background, border, error, spacing, radius)
   and the rewritten selectors use `var(--…)`; assert the token block and that
   the old literal `#0b5394`/`#a11` occurrences moved into the token
   definitions rather than being repeated per-rule where introduction is
   proportional.

4. **Login matches the app.** `/login` renders with the shared stylesheet and
   brand/header; its fields and texts are intact ("Autentificare", "Nume
   utilizator", "Parolă", "Conectează-te"); a wrong-password POST still
   re-renders 200 with the Romanian error and no cookie, a correct POST still
   303s and sets the `culegere_session` cookie (the step-17 login tests keep
   passing).

5. **Consistent, active navigation.** On `/`, `/sources`, `/sources/{id}`,
   `/sources/{id}/exercises/{id}`, `/sheets/en`, and `/sheets/personalised` the
   nav shows the same four Romanian links plus Deconectare when authenticated,
   and exactly one link is marked active per page (the correct `aria-current`
   and/or `.active` for the route); the sheet sub-pages (`/sheets/chat/{id}`,
   `/sheets/mcp/{id}`, `/sheets/personalised/sheet`) belong to their parent
   section (assert their active key matches the section, not "none"-only).

6. **Styled controls, no browser-default buttons.** The served CSS styles
   `button`/`input`/`select`/`textarea` and the badges; assert a `button`
   rule applying padding/border/radius exists and that no page falls back to an
   entirely unstyled default. The chat submit disable/spinner and form submit
   flows still work (existing chat tests pass with the auth helper).

7. **Content assertions unchanged.** Existing tests in `tests/test_webapp.py`,
   `tests/test_step11.py`, `tests/test_step12.py`, `tests/test_step14.py` and
   `tests/test_step17.py` pass, updated **only** where they assert on the
   inline `<style>` location or on the nav markup structure the new active
   state introduces. No Romanian label, badge text or diacritic changes
   ("Surse", "Evaluare Națională", "Fișe personalizate", "Creează fișa",
   "Nicio sursă importată.", "alegere multiplă", "adevărat/fals", "rezolvare scrisă"…). Route tests for 404/400
   and image traversal stay as-served.

8. **Print output untouched.** The identical `@media print`, `@page { size: A4;
   margin: 0 }`, `.sheet-page`, `.sheet-page-footer`, `.sheet-exercise`
   padding/working space (3 cm), `.sheet-statement` `page-break-inside` /
   `break-inside`, `.sheet-title` Georgia 1.5rem bottom-rule, and scoped
   `.sheet-exercise .transcription` serif rules are present in the served HTML
   after the move to `app.css` — the step-12 assertions
   (`test_page_number_css_is_present_and_print_only`,
   `test_sheet_typography_css_is_present_and_scoped`,
   `test_step10_layout_guarantees_still_hold`) pass **unchanged**, and the
   sheet/chrome font split (serif sheet content, `system-ui` chrome) holds.

9. **No data/schema change.** Schema stays v5; `core.py`/`db.py`/`chat.py`/
   `mcp.py`/`sheetstore.py` are unchanged; the only backend change is the
   `active_nav` context in `webapp.py` (and login rendering if it extends the
   base). `ITEM_TYPE_LABELS` and every filter/global registration are
   untouched.

10. **Manual check.** Open `/login`, `/`, `/sources`, one source, one exercise,
    `/sheets/en`, `/sheets/personalised`, a printed sheet and a barem with the
    local bank: confirm a single consistent look across pages, active nav
    correctly highlighted, controls uniformly styled, images/KaTeX intact, and
    the worksheet print output pixel-identical to before (no changed type,
    margins, numbering, footer or working space).

## Open questions (confirm or change before implementation)

| Question | Proposed default |
| --- | --- |
| **Visual direction / palette.** Keep the current look (system-ui, `#0b5394` accent, light background) and just systematise it into tokens, or introduce a new branded palette/theme? | Keep `#0b5394` as the accent and the `system-ui` chrome; tokenise colours and spacing, no new theme. |
| **How far to go.** Shared stylesheet + tokens + nav + control styling + login only, or a fuller layout rework (sidebar/hero, re-ordered sections, new page structures)? | The narrower scope above: tokens, one stylesheet, active nav, styled controls, login integration, page rhythm. No new layout structures. |
| **Stylesheet mechanics.** A plain `/static/app.css` served by the existing mount (no build step), or anything build-tool based? | Plain CSS, `src/culegere/static/app.css`, no build step; DRY served at runtime. |
| **Login page approach.** Make `login.html` extend `base.html` (true shared chrome), or keep it standalone but link the same `app.css`/brand? | Extend `base.html` if it does not complicate the login context; otherwise standalone + shared `app.css`. Either must look identical to the app. |
| **Sheet on-screen chrome.** Restyle only the `no-print` toolbar/print buttons on sheet pages, leaving all printable sheet content untouched? | Yes — restyle the `no-print` toolbar only; printable content stays byte-identical in its CSS. |
| **Active-nav implementation.** Server-side key in `_template_context` per route, or a few lines of client JS reading `location.pathname`? | Server-side key (extend the existing context processor); no client JS for navigation. |
| **Scripts in `base.html`.** Keep the KaTeX + paginator `<script>` inline, or move them to `/static/app.js` as part of the tidy-up? | Keep inline for this step (moving JS is a risk with no visual payoff); revisit with #15. |
| **Typography.** Any new font faces, or keep `system-ui` (chrome) + Georgia (sheets), both already decided? | Keep both; no web-font download (app must stay offline). |

## Dependencies

- Existing templates and partials (`base.html`, `login.html`, the sheet/source/
  chat/form pages, `_sheet_entries.html`, `_sheet_header.html`,
  `_answer_key.html`), the `/static` mount (`webapp.py:155`) and the
  `_template_context` processor (`webapp.py:136`) to extend with `active_nav`.
- `specs/step-10.md` / `specs/step-12.md` (worksheet layout, working space,
  page numbers, sheet typography) whose CSS and tests act as the "print output
  untouched" invariant.
- `specs/step-11.md` (full-width feed) and `specs/step-14.md` (badges, type
  labels) whose content is restyled but must render unchanged.
- `specs/step-17.md` (login): `login.html`, the `/login` route and the
  "Deconectare" link this step restyles; the login behaviour and tests are the
  regression boundary.
- #15 (mobile): this step is its prerequisite foundation (tokens + shared
  stylesheet); #15 adds breakpoints on top. Not depended on here, and not
  included here.

## Docs

- `README.md`: note the shared stylesheet / tokens (kept brief).
- `specs/roadmap.md`: mark this card (backlog #11) when it ships.
- `specs/decisions.md`: record the settled open questions above (palette kept,
  plain `/static/app.css`, login integrates, active nav server-side, print
  content untouchable) once agreed.
