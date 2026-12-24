# Backlog

All PBIs and ideas for Culegere. The dev-loop agent picks the highest-priority
"not-started" item and works through them one at a time.

Statuses: `not-started` → `spec-written` → `approved` → `in-progress` → `done`
Blocked items use `**Status:** blocked` with a `**Blocked by:** <reason>` line.

---

## 🔴 High Priority

### PBI-4: Grade 8 manual and personalised sheets
**Status:** not-started | **Spec:** specs/step-4.md (not yet written)

Import a grade 8 maths manual chapter, split it into exercises, tag by topic,
and build personalised worksheets where teachers select by topic rather than by
exam/subject/number.

**Depends on:** a sample manual chapter from the teacher (open question in
decisions.md).

**Notes:** test extraction on one chapter first. Manuals may need AI for
splitting/segmentation because their layout differs from exams.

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
