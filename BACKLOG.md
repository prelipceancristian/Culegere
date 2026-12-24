# Backlog

All PBIs and ideas for Culegere. The dev-loop agent picks the highest-priority
"not-started" item and works through them one at a time.

Statuses: `not-started` → `spec-written` → `approved` → `in-progress` → `done`
Blocked items use `**Status:** blocked` with a `**Blocked by:** <reason>` line.

---

## 🔴 High Priority

### PBI-4: Grade 8 manual extraction preview
**Status:** done | **Spec:** specs/step-4a.md

Deterministic text-layer parser for a grade 8 manual section and a dry-run
command that writes the planned exercise crops plus a contact sheet. No bank
writes, no AI.

**Notes:** sample manual at `samples/manuals/matematica-8-2025.pdf`; start
with section 1.1 (printed pages 10–14, PDF pages 12–16). Extraction findings
are in `specs/step-4a.md`.

---

### PBI-14: Grade 8 manual import, tagging and search
**Status:** done | **Spec:** specs/step-4b.md

Import a manual section from the step-4a parser into the bank as exercises
(schema v3, `manual` source format, printed problem number), enrich them by
topic with AI using lesson context, and make them searchable and browsable.

**Depends on:** PBI-4 (step 4a parser).
**Notes:** split from the original PBI-4 (manual and personalised sheets).

---

### PBI-15: Personalised sheets by topic
**Status:** done | **Spec:** specs/step-4c.md

Web app worksheet builder where teachers select topics (not exam subject and
number), choose matching exercises and get a print-ready sheet.

**Depends on:** PBI-14 (tagged manual exercises).
**Notes:** split from the original PBI-4.

---

### PBI-7: Grades 5–7 and other sources
**Status:** not-started | **Spec:** not yet written

Expand the exercise bank beyond grade 8. Import exams, manuals, and workbooks
for grades 5, 6, and 7. Also cover "other sources" — olympiad problems, contest
papers, auxiliary worksheets, anything beyond standard exam PDFs.

**Goal:** make the bank useful for all middle-school teachers, not just 8th
grade.

---

### PBI-8: Natural language sheets (MCP server)
**Status:** not-started | **Spec:** not yet written

Let teachers request a sheet in plain Romanian: "17 mai 2023, subiectul II,
exercițiul 4" → a print-ready sheet. The MCP server offers selecting, saving,
and exporting but cannot edit or delete exercises.

---

## 🟡 Medium Priority

### PBI-5: Google Forms export
**Status:** not-started | **Spec:** not yet written

Create self-grading quizzes from multiple-choice exercises and export them to
Google Forms. Quizzes belong to the admin's Google account.

**Open question:** should images be included in the forms?

---

### PBI-10: Clean and intuitive UI overhaul
**Status:** not-started | **Spec:** not yet written

Polish the web app interface: consistent visual design, clear navigation,
Romanian-first UX. Make it feel professional and easy for teachers to use.

---

### PBI-13: Worksheet history
**Status:** not-started | **Spec:** not yet written

Save every generated worksheet with its prompt, content, and metadata. Let
teachers browse and reuse past worksheets instead of recreating them.

---

## 🟢 Low Priority

### PBI-6: Website sync
**Status:** not-started | **Spec:** not yet written

One-click pull of new exams from a source website. Auto-detect and import only
exams not already in the bank.

**Depends on:** Sorin Borodi's page address (open question in decisions.md).

---

### PBI-9: Hosting, logins, usage limits, invitations
**Status:** not-started | **Spec:** not yet written

Multi-user access: host the app, add login/password reset, role-based
permissions (admin vs. invited teacher), usage limits per teacher, and
invitation flow.

---

### PBI-11: Mobile-friendly interface
**Status:** not-started | **Spec:** not yet written

Responsive design so teachers can browse the bank, preview sheets, and print
from phones and tablets.

---

### PBI-12: User management (full)
**Status:** not-started | **Spec:** not yet written

Complete user system: registration, login, password reset, role management
(admin vs. invited teacher), permissions. Overlaps with PBI-9 but scoped to the
user entity and auth flows specifically.

---

## ⚪ Ideas / Icebox

Rough ideas, not yet fleshed out into full PBIs. Anyone can promote an item by
giving it a PBI number, priority, and description.

- **Source detection** — AI infers exam origin (year, session, county/school)
  from the exercise content.
- **"Edit in bank" and "Re-crop" from sheets** — quick-action buttons on each
  exercise in a sheet view.
- **AI answer validation** — double-check answer keys for correctness.
- **Duplicate detection** — find and merge duplicate exercises across sources.
- **Backups** — database + images + originals, with an off-machine copy.
- **Answer key pairing** — auto-pair an exam PDF with its answer key by year
  and session.
- **Student data / progress tracking** — deferred per decisions.md.
- **Images in Google Forms** — decide whether exercise images render in forms
  (open question tied to PBI-5).
- **Parser corrections and overrides** — when a new section or manual parses
  wrongly: reproduce with `import-manual --dry-run`, inspect the contact sheet,
  fix the deterministic parser with a regression test on that section; if a
  layout is too irregular for rules, add per-section overrides (skip items,
  adjust boxes) or an AI segmentation fallback with review.
