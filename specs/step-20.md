# Step 20: Taxonomy v2 — file-first taxonomy with leaf grades, schema migration and app surfaces

Status: Spec written

## Goal

Replace the seeded grade-based `T01`–`T74` taxonomy with a file-first,
six-level taxonomy loaded at runtime from `specs/taxonomy-v2.json` (203 leaf
topics keyed by the teacher's dot codes), add a single taught-grade to every
leaf, migrate the database off the taxonomy tables, and adapt every consumer
(search, roll-up, grade filters, prompt catalog, picker/labels, chat/MCP/CLI/
generation) to leaf IDs computed by tree traversal.

## Context

- This is part 2 of issue #77, split into three cards. Part 1 (#80, the
  transcribe/classify split) is merged as `85bad5c`; current `main` has the
  split pipeline and `SCHEMA_VERSION = 6`. Part 3 (validation experiment,
  batch-size calibration, real re-enrichment) is the next card.
- Today the app seeds `specs/taxonomy.json` (`T01`–`T74`) into `units` +
  `topics` SQLite tables at bank creation (fresh bank `version == 0` calls
  `_seed_taxonomy()`), reads taxonomy back from `db.list_taxonomy()`, and
  carries `grade` as a `topics` column plus a filter in
  `core.search_exercises`/`search_sheet_exercises`, the chat/MCP
  `search_exercises` tool, CLI `search --grade`, and the web personalised
  picker. `db.get_topic()` / `db.get_exercise_topics()` return topic dicts
  joined through `topics`; `exercise_topics` has a FK to `topics(id)`.
- The teacher returned his classification already committed on `main` as
  `specs/taxonomy-v2.json`: two areas (A = Algebră, G = Geometrie), 13
  domains, 36 subdomains, 79 micro-topics, 168 sub-items (20 with `details`),
  55 details, 203 leaf topics. IDs are the teacher's dot codes, e.g.
  `A1.2.b.1.1`. A leaf is a sub-item with no `details` OR a `detail`; generic
  nodes also carry their codes (`A1`, `A1.2`, `A1.2.b`, `A1.2.b.1`).
- The comparison files `specs/taxonomy-v2-comparison.md` / `.csv` were removed
  earlier and are NOT on `main`; this step must not reintroduce them. The grade
  draft and uncertain leaves are recorded in the appendix of this spec instead.

## Scope

Included:

- New module `src/culegere/taxonomy.py` that loads
  `specs/taxonomy-v2.json` (cached) and exposes `nodes()` / `by_id()` /
  `children()` / `leaves()` / `leaf_ids()` / `descendant_leaf_ids()` /
  `is_node()` / `is_leaf()` / `leaf_grade()` / `grade_range()` /
  `leaf_ids_for_grade()`; every `level`, `position`, `is_leaf` and grade
  roll-up is **computed by walking the JSON tree**, never by string-parsing
  the dot codes.
- Leaf grades added to `specs/taxonomy-v2.json` (every leaf gets `"grade"` 5–8);
  the proposed mapping is in the appendix and stored in the JSON.
- Deletion of `specs/taxonomy.json` and removal of `db.TAXONOMY_PATH`,
  `_seed_taxonomy`, `db.list_taxonomy`, `db.get_topic` and the `units` /
  `topics` tables (and their seed step) from `db.py`.
- DB schema migration 6→7: drop `units` and `topics`, rebuild `exercise_topics`
  as `(exercise_id, topic_id)` with no FK to any taxonomy table and empty it
  (old `T01`–`T74` links are invalid), preserve every other table/row, bump
  `PRAGMA user_version`; fresh banks create at v7 with no taxonomy tables. `db`
  returns topic IDs as plain strings (`get_exercise_topics` → `list[str]`;
  exercise dicts carry `topic_ids`); every read resolves names via
  `taxonomy.by_id()` and renders the raw code for a stale/unknown ID without
  crashing.
- Core adaptation: `core.list_taxonomy(actor, bank_dir)` keeps its signature
  and returns `taxonomy.nodes()`; `search_exercises` / `search_sheet_exercises`
  / `list_exercises_by_topics` accept generic or leaf IDs (expand to descendant
  leaves), keep the `grade` parameter by expanding `leaf_ids_for_grade(grade)`,
  validate node IDs (unknown raises `ValueError` on writes / no-match on reads);
  `save_enrichment`, `replace_exercise_topics` callers (`import_manual
  --topic`, imports), and `generation` topic resolution expand generic IDs to
  leaves and store only leaf IDs.
- Prompt catalog: `ai.build_taxonomy_catalog` rewritten as a compact grouped
  hierarchy (area/domain/subdomain/micro-topic/sub-item headers + leaf lines
  `- {id} | {name}`), leaf IDs only (~3.5 k tokens); `_validate_topic_ids`
  validates against `taxonomy.leaf_ids()`, rejecting `T01`/generic/unknown IDs.
- ChatGPT/MCP/CLI/web consumers updated: chat `search_exercises` `grade` arg +
  JSON schema and system-prompt catalog; CLI `search --grade` and
  `import-manual --topic`; `/sheets/personalised` picker grouped by the new
  hierarchy with leaf + generic selection (generic expands to descendants) and
  grade display/filter from leaf grades; labels/badges resolved via
  `taxonomy.by_id()` with raw-code fallback for stale IDs.
- Tests migrated off `T01`–`T74` and `specs/taxonomy.json`; new tests for
  `taxonomy.py`, catalog format/size, migration, picker/labels, grade filters,
  search roll-up, write validation, stale-ID rendering, enrichment classify
  with new leaf IDs; `specs/roadmap.md`, `specs/decisions.md`, README updated.

Out of scope:

- The validation experiment script, batch-size calibration, and the real
  re-enrichment run (next card, #77 part 3).
- Re-importing sources; a teacher-facing taxonomy editing UI.
- The "topics up to grade N" (`grade <= N`) filter (recorded in
  `specs/decisions.md` as a future consumer option on the same leaf grades).
- Preserving old IDs or any old→new `T01`–`T74` mapping.
- The UI-overhaul branch `pbi-11-ui-overhaul` (#11, PR #76) — do not touch it.

## Decisions

| Topic | Decision |
| --- | --- |
| Single source of truth | `specs/taxonomy-v2.json` loaded at runtime by `culegere/taxonomy.py` (`TAXONOMY_PATH = Path(__file__).resolve().parents[2] / "specs" / "taxonomy-v2.json"`), cached. No taxonomy tables, no seeding. |
| Node shape | Each node dict: `id`, `name`, `parent_id` (None for the two areas), `level` (1–6: area 1, domain 2, subdomain 3, micro-topic 4, sub-item 5, detail 6), `position` (sibling order in JSON), `is_leaf` (no children), `grade` (leaf only, else None), `grades` (min, max of descendant leaf grades on non-leaves, None on leaves). |
| Tree-first | `level`, `position`, `is_leaf`, `descendant_leaf_ids`, `grade_range` and roll-ups are derived by walking the JSON tree; dot-code string slicing/prefix parsing is forbidden for hierarchy logic (`by_id`/`is_node`/`is_leaf` may treat the ID as an opaque key). |
| API semantics | `nodes()` full ordered list; `by_id()` dict-or-None; `children(id)`; `leaves()`/`leaf_ids()`; `descendant_leaf_ids(id)` (leaf → `[id]`; unknown → `[]` on read paths, `ValueError` on write validation); `is_node(id)`/`is_leaf(id)`; `leaf_grade(id)`; `grade_range(id)`; `leaf_ids_for_grade(g)`. |
| IDs | Exercises are labelled ONLY with leaf IDs. A generic node (area/domain/subdomain/micro-topic/sub-item-with-details) used for choosing/filtering/generating is a roll-up = union of its descendant leaves (tree traversal). |
| Leaf grades | Single integer 5–8 per leaf (a topic is taught once; no multi-grade). Stored in the JSON; group grades derived from descendants. Draft mapping from the old `specs/taxonomy.json` grade bands (T01–T09 = 5, T10–T29 = 6, T30–T55 = 7, T56–T74 = 8) and the 2017 programme; see appendix. |
| Migration | `SCHEMA_VERSION = 7`. `_migrate_v6_to_v7` drops `units` and `topics`, recreates `exercise_topics` (no FK, empty PK `(exercise_id, topic_id)`), preserves `sources`/`exercises`/`exercise_images`/`users`/`ai_calls`. v1 still rejected; `version > SCHEMA_VERSION` rejected; chain v2→…→v7. Fresh bank creates at v7 with no taxonomy tables and no `_seed_taxonomy`. |
| DB topic shape | `db.get_exercise_topics` → `list[str]`; exercise dicts carry `topic_ids` (and no `topics` list of dicts); `replace_exercise_topics(exercise_id, topic_ids: list[str])` stores leaf strings. Consumers (`chat._exercise_summary`, `enrichment._topic_ids`, CLI, webapp, templates) resolve `name`/`grade` via `taxonomy.by_id()`. |
| Write validation | `save_enrichment`, `import_manual` (`--topic`), imports, `generation` topic resolution, and any `replace_exercise_topics` caller expand each ID to leaves via `descendant_leaf_ids` (raising `ValueError` on an unknown node) and store only the leaf set. Search filters validate node IDs and treat unknown as no-match on read. `taxonomy.leaf_ids()` is the valid-ID set for AI validation. |
| Prompt catalog | Grouped hierarchy, headers first, then `- {id} | {name}` leaf lines under their sub-item; sub-item header emitted only when it has `details`; leaf IDs only; model told to copy IDs exactly. Used by the `classify` prompt and the chat/MCP system prompt. |
| Grade filters | `core.search_exercises` / `core.search_sheet_exercises` keep `grade`, chat/MCP `search_exercises` keeps `grade` arg + `{"type":"integer","minimum":5,"maximum":8}`, CLI `search --grade`, and the web picker grade filter all expand `leaf_ids_for_grade(grade)` and match exercises carrying any of those leaf topics. |
| Picker/labels | `/sheets/personalised` groups by area → domain → subdomain → micro-topic → sub-item → detail; leaves and generic levels selectable, generic expands to descendant leaves on submit; grade display/filter from leaf grades. Badges/labels show leaf names via `taxonomy.by_id()`, raw code fallback for stale IDs. |
| Stale IDs | Reading an exercise with an unknown/stale stored `topic_id` never crashes: render the raw code, ignore in searches/matches. |

## Design

### `taxonomy.py`

- Load `specs/taxonomy-v2.json` once (module-level `@lru_cache` or a `load()`
  function cached behind `TAXONOMY_PATH`), then flatten the tree into an
  ordered node list in document order, attaching `parent_id`, `level`,
  `position` (index among siblings), and `is_leaf` (a sub-item with no
  `details`, or a `detail`). `grade` is read from the JSON on leaves; `grades`
  is computed bottom-up as `(min, max)` of descendant leaf grades (a leaf has
  `grades = None`; an area/domain/… has the range of its leaves).
- Public functions return the flattened `list[dict]` / lookups above; unknown
  IDs return `None`/`[]` from the read helpers, and `leaf_grade`/`grade_range`/
  `descendant_leaf_ids` on a write path raise `ValueError`. Exactly 203 leaf
  IDs, unique, are guaranteed by construction (the module may assert this on
  load with a clear message).

### `db.py`

- Remove `TAXONOMY_PATH`, `_seed_taxonomy`, the `units` and `topics` table
  definitions in `SCHEMA`, `db.list_taxonomy`, `db.get_topic`, and the
  `topics`/`units` join inside `get_exercise_topics`/`search_exercises`/
  `search_sheet_exercises`.
- `SCHEMA` (fresh banks, version 7) defines `exercise_topics(exercise_id,
  topic_id TEXT NOT NULL, PRIMARY KEY (exercise_id, topic_id))` with only the
  `exercise_id` FK to `exercises` (`ON DELETE CASCADE`), no FK to any taxonomy
  table.
- `_migrate_v6_to_v7`: `PRAGMA foreign_keys = OFF`, drop `units` and `topics`,
  create the new `exercise_topics` (empty), `PRAGMA user_version = 7`. Update
  `_migrate` so `version == 6` runs it and every older branch (v2…v5) chains
  through to v7; the `version == 0` branch creates `SCHEMA` directly and no
  longer seeds.
- `get_exercise_topics(exercise_id) -> list[str]` (ordered, e.g. `ORDER BY
  topic_id`), `replace_exercise_topics(exercise_id, topic_ids: list[str])`.
- Search helpers (`list_exercises_by_topics`, `search_sheet_exercises`,
  `search_exercises`) take leaf-id lists / a leaf-id string and no longer join
  `topics` for grade — the grade filter now matches `et.topic_id IN
  (?:leaf_ids)` expanded by the caller (core), keeping SQL in `db.py`.

### `core.py`

- `list_taxonomy` keeps its signature, drops the DB round-trip, returns
  `taxonomy.nodes()`. `_check_actor(actor)` still runs.
- `search_exercises(actor, bank_dir, topic_id=None, grade=None,
  source_format=None, include_hidden=False)` and
  `search_sheet_exercises(..., topic_ids=None, grade=None, ...)`: expand each
  supplied node ID to `descendant_leaf_ids` (union, dedup, order preserved),
  expand `grade` to `leaf_ids_for_grade(grade)`, validate (unknown node →
  `ValueError`), and pass leaf IDs to the db search. `list_exercises_by_topics`
  expands the same way.
- `save_enrichment`, import paths (incl. `_commit_manual_plan`'s `--topic`
  validation and union), and `generation` topic resolution all resolve each ID
  to descendant leaves and store only leaves; unknown nodes raise `ValueError`
  before any write.
- Exercise dicts from db now carry `topic_ids: list[str]`; core may optionally
  attach resolved `topics`/`topic_names` where callers need names, but the
  canonical stored field is `topic_ids`.

### `ai.py`

- `build_taxonomy_catalog(taxonomy: list[dict]) -> str` rewritten to the
  compact grouped hierarchy using `level`/`position`/`is_leaf` from the node
  dicts (headers for area/domain/subdomain/micro-topic and a sub-item header
  only when it has `details`, then `- {id} | {name}` for each leaf). Exactly
  203 leaf lines, unique, leaf IDs only.
- `classify_batch_prompt` keeps its shape but consumes the grouped catalog and
  the leaf-only ID set; the "use the IDs / copy exactly" instruction is
  strengthened for `A1.2.b.1.1`-style IDs.
- `_validate_topic_ids(topic_ids, valid_topic_ids)` unchanged in signature but
  its callers pass `taxonomy.leaf_ids()` (a set), so `T01` and generic node IDs
  are rejected as unknown.

### `enrichment.py`

- Replace `taxonomy = core.list_taxonomy(...)`; `valid_topic_ids =
  taxonomy.leaf_ids()` (a set). `_topic_ids(exercise)` reads `exercise["topic_ids"]`
  (plain strings). The manual union rule and the transcribe/classify phases are
  otherwise untouched.

### `generation.py` / `chat.py` / `mcp.py` / `cli.py`

- Generation `topic_ids` resolution uses `taxonomy.by_id()` and expands generic
  IDs to descendant leaves (theme names come from `by_id(id)["name"]`); unknown
  IDs raise.
- Chat `search_exercises` keeps the `grade` arg and JSON-schema property (5–8),
  and its `topic_ids` validation goes through `core` (which now expands generic
  IDs). The system prompt uses the grouped leaf-only catalog.
- MCP tools reuse `chat.py` handlers unchanged (no direct taxonomy code needed);
  verify the `search_exercises` schema still advertises `grade`.
- CLI `search --grade` works through `core`; `import-manual --topic` help text
  updates the example ID (e.g. `A1.2.b.1.1`) and validation expands generic IDs.

### `webapp.py` / templates

- `_topic_groups` is replaced by a hierarchy builder over
  `core.list_taxonomy(VIEWER, bank_dir)` nodes (area → domain → subdomain →
  micro-topic → sub-item → detail), each level carrying `id`, `name`, `level`,
  `is_leaf`, `grade`/`grades`. Leaves and generic levels are selectable; on
  submit generic IDs expand to descendant leaves (via `core` search). Grade
  display uses `leaf_grade`/`grade_range`.
- Topic badges/labels on source/exercise/match pages resolve `topic_ids` via
  `taxonomy.by_id()`, rendering the name (raw code when unknown). Romanian UI
  text keeps diacritics; no route/label regressions.

## Acceptance criteria

1. **File-first, tree-derived taxonomy.** `uv run pytest` has tests proving
   `taxonomy.py` loads `specs/taxonomy-v2.json` and that `level`/`position`/
   `is_leaf`/`grade_range` are derived from the JSON tree (a test refactors a
   node's ID string to a non-prefix form and asserts the computed hierarchy is
   unchanged); there are exactly 203 unique `leaf_ids()`; `db.TAXONOMY_PATH`,
   `_seed_taxonomy`, `db.list_taxonomy`, `db.get_topic` are gone; no
   `topic_nodes`/`units`/`topics` tables and no seeding; `specs/taxonomy.json`
   is deleted.

2. **Roll-up and validation semantics.** `descendant_leaf_ids("A1.2.b")`
   returns the leaves under it (`A1.2.b.1.1` … `A1.2.b.2.3`);
   `descendant_leaf_ids("A1.2.b.1.1")` returns `["A1.2.b.1.1"]`;
   `descendant_leaf_ids` on an unknown ID returns `[]` on read and raises
   `ValueError` on write paths; search/picker accept generic node IDs and match
   descendant leaves; no ID string slicing anywhere.

3. **Leaf grades.** Every leaf in `specs/taxonomy-v2.json` has `"grade"` 5–8;
   `leaf_ids_for_grade(n)` works for 5–8; group `grade_range` is correct; the
   existing exact-grade filters in `core.search_exercises`, `core.search_sheet_
   exercises`, chat/MCP `search_exercises` (`grade` arg + JSON schema), CLI
   `search --grade`, and the web picker all still work via leaf grades.

4. **Migration.** A fresh bank is created at version 7 with no taxonomy tables;
   a v6 (and v2…v5) bank migrates in place to v7 preserving
   `sources`/`exercises`/`exercise_images`/`users`/`ai_calls` and
   emptying/recreating `exercise_topics` without an FK to `topics`; v1 and
   `version > 7` are rejected as before.

5. **Prompt catalog.** `build_taxonomy_catalog` produces a compact grouped
   hierarchy with exactly 203 `- {id} | {name}` leaf lines (leaf IDs only,
   unique) and no full-path-per-line repetition; `classify_batch_prompt` and the
   chat system prompt use it; `_validate_topic_ids` accepts leaf IDs only and
   rejects `T01`, generic IDs and unknown IDs.

6. **Write validation.** `save_enrichment`, imports, `generation` (topic path),
   and `import_manual --topic` expand generic IDs to leaves and reject unknown
   IDs with `ValueError` before any write; stored `exercise_topics.topic_id`
   rows are leaf IDs only; a stale/unknown stored ID never crashes a read or
   search and renders as the raw code.

7. **Picker and labels.** `/sheets/personalised` renders the new hierarchy with
   leaf + generic selection, grade display/filter, and returns the union of
   descendant leaves when a generic level is selected; badge/label rendering
   shows the new leaf names with a raw-code fallback for unknown IDs.

8. **Quality gates.** `uv run pytest`, `uv run ruff check`, and
   `uv run ruff format --check` are clean; all tests referencing `T01`–`T74` or
   `specs/taxonomy.json` are migrated (grep for `T0`/`T1`–`T7` codes is empty
   in tests); sample-dependent tests skip when `samples/` is absent; roadmap,
   decisions and README are updated.

## Dependencies

- #80 (enrichment split) already merged (`85bad5c`); this card builds on the
  `classify` pipeline and adds migration 6→7 on top of v6.
- Inputs on `main`: `specs/taxonomy-v2.json` (the proposed taxonomy). The old
  `specs/taxonomy.json` is read for the grade draft and then deleted.
- `src/culegere/{db,ai,enrichment,core,generation,chat,cli,webapp,mcp}.py`,
  `templates/personalised_form.html`, and the test files (
  `test_step3.py`, `test_step4b.py`, `test_step4c.py`, `test_step5.py`,
  `test_step7.py`, `test_step8.py`, `test_step13.py`, `test_step17.py`,
  `test_step19.py`, others grep-matching `T0`–`T7` / `taxonomy`).
- Local `samples/`, `bank/`, `secrets/` stay ignored; tests never need them or
  the network.

## Appendix: proposed leaf → grade mapping (draft for teacher review)

Grades are assigned per micro-topic from the old `specs/taxonomy.json` grade
bands (T01–T09 = 5, T10–T29 = 6, T30–T55 = 7, T56–T74 = 8) and the 2017
Romanian maths programme; every leaf under a micro-topic inherits that grade
unless a leaf-level override is listed. "Uncertain" flags mark micro-topics (or
leaves) where the programme grade is debatable or the topic revisits an earlier
grade — these need the teacher's confirmation.

### Algebră (A)

| Micro-topic | Grade | Notes |
| --- | --- | --- |
| A1.1.a Operații cu mulțimi finite | 5 | |
| A1.1.b Clasificarea numerelor | 5 | |
| A1.1.c Intervale de numere | 8 | intervals are grade 8 (T56–T58) |
| A1.2.a Criterii de divizibilitate | 5 | |
| A1.2.b C.m.m.d.c. și c.m.m.m.c. | 6 | |
| A1.3.a.1 Operații cu numere întregi | 6 | integers are grade 6 (T15–T16) |
| A1.3.a.2 Operații cu fracții ordinare | 5 | |
| A1.3.a.3 Fracții zecimale | 5 | |
| A1.3.b.1 Puteri cu exponent natural și întreg | 6 | negative exponent revisits grade 7 — **uncertain** |
| A1.3.b.2 Calcul cu puteri | 6 | **uncertain** (slopes into grade 7 real powers) |
| A1.4.a–e Radicali, aproximări și medii | 7 | |
| A1.5.a Modulul numerelor reale | 7 | |
| A2.1.a–c Proporții și mărimi proporționale | 6 | |
| A2.2.a–d Procente | 7 | percentages in grade 7 — **uncertain** (some grade 6) |
| A3.1–A3.3 Calcul algebric | 8 | |
| A4.1 Ecuații liniare și speciale | 7 | |
| A4.2 Ecuații de gradul al doilea | 8 | |
| A4.3 Inecuații liniare | 8 | |
| A4.4 Sisteme de ecuații liniare | 7 | |
| A5.1 Puncte, coordonate și grafice | 7 | cartesian product is grade 7 (T39) |
| A5.2 Funcția liniară | 8 | |
| A6.1 Tabele și diagrame | 5 | **uncertain** (statistics revisions run 5→8) |
| A6.2 Probabilități simple | 6 | |
| A7.1.a Probleme cu sumă și diferență | 5 | |
| A7.1.b Vârste, mișcare, prețuri | 7 | **uncertain** (motion/prețuri are grade 6–7) |
| A7.1.c Financiare și concentrații | 8 | **uncertain** |
| A7.2.a Raționament și justificare | 6 | **uncertain** |

### Geometrie (G)

| Micro-topic | Grade | Notes |
| --- | --- | --- |
| G1.1 Puncte, drepte și segmente | 5 | |
| G1.2 Unghiuri și drepte paralele | 5 | parallel lines also grade 6 (T23) — **uncertain** |
| G2.1 Unghiuri și linii importante în triunghi | 6 | |
| G2.2 Triunghiuri particulare | 6 | |
| G2.3.a Teorema lui Pitagora | 6 | **uncertain** (T29 grade 6, T53 grade 7) |
| G2.3.b Relații metrice | 7 | |
| G2.3.c Trigonometrie în triunghiul dreptunghic | 7 | |
| G2.4.a Congruența triunghiurilor | 6 | |
| G2.4.b Asemănarea triunghiurilor | 7 | |
| G3.1–G3.3 Patrulatere și poligoane | 7 | |
| G4.1 Unghiuri, coarde și tangente | 7 | basic circle is grade 6 (T24) — **uncertain** |
| G4.2 Lungimi și arii în cerc | 7 | |
| G5.1 Drepte, plane și unghiuri în spațiu | 8 | |
| G5.2 Poliedre | 8 | |
| G5.3 Corpuri de revoluție | 8 | |
| G6.1 Probleme aplicate | 8 | |
| G6.2 Demonstrații și trasee minime | 8 | |

### Uncertain leaves for the teacher

The following need explicit confirmation (proposed default in parentheses):

- A1.3.b Puteri (natural vs negative exponent boundary) → 6 (negative-exponent
  leaves `A1.3.b.1.2`, `A1.3.b.1.3` may be better at 7).
- A2.2 Procente (grade 6 vs 7) → proposed 7.
- A6.1 Tabele și diagrame (spans 5–8; pick the taught-first grade) → proposed 5.
- A7.1.b / A7.1.c word problems (vârste/mișcare/prețuri and financiare/
  concentrații — each may sit at 6, 7 or 8) → proposed 7 and 8.
- A7.2.a Raționament și justificare → proposed 6.
- G1.2 drepte paralele (grade 5 vs 6) → proposed 5.
- G2.3.a Teorema lui Pitagora (grade 6 vs 7) → proposed 6.
- G4.1 cerc (grade 6 basics vs grade 7 inscribed angles) → proposed 7.

The implementer stores the proposed `"grade"` value from the tables above in
`specs/taxonomy-v2.json` on every leaf (leaf overrides where noted), so
implementation proceeds with a complete, valid file while the teacher reviews
only the flagged rows.
