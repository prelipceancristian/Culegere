# Overview

Culegere turns maths PDFs into a tagged exercise bank, then builds worksheets and
Google Forms quizzes from it. It is aimed at Romanian maths, grades 5-8.

## Users

A manager and a teacher, both admins, who edit the bank through the web UI.
Invited teachers with limited rights may be added later.

## Blocks

```
   Ingestion          Bank management      Worksheet builder
 (PDF -> exercises)  (inspect, fix, tag,  (select, review, export)
          \           merge, delete)             /
           \                 |                  /
            +------------- Core ---------------+
              operations, permissions, AI log
                             |
                 Bank (SQLite + image files)

  Used through: web app, and later an MCP server
```

| Block             | Main operations                                                                 |
| ----------------- | ------------------------------------------------------------------------------- |
| Ingestion         | import a file, track progress, resume, list failures                            |
| Bank management   | search, view, edit, retag, re-crop, merge duplicates, hide, delete              |
| Worksheet builder | select by criteria, add, remove, swap, reorder, save, export PDF and answer key |
| Google Forms      | create a self-grading quiz from multiple-choice exercises                       |

The MCP server will offer selecting, saving and exporting. It should not be able
to edit or delete exercises in the bank.

## Technology

| Need                           | Choice                         |
| ------------------------------ | ------------------------------ |
| Language and tooling           | Python 3.13, uv                |
| Web app                        | FastAPI, server-rendered pages |
| Database                       | SQLite with full-text search   |
| Reading and cropping PDFs      | pypdfium2, Pillow              |
| Maths rendering and PDF export | KaTeX, Playwright's Chromium   |
| Tests and lint                 | pytest, ruff                   |

## Source material seen so far

- **Current exam format (2021–present):** 18 exercises (6 + 6 + 6). Subjects I
  and II are multiple choice. Subject III needs written solutions. Evaluare Națională sheets that
  group by subject and number only use exams from 2021 onwards.
- **Old format (about 2012-2013):** 6 short answers, 5 written exercises, and 2
  multi-part problems. These exercises are available for personalised sheets but
  not for EN-style grouping.
- PDFs are either digital or scanned. Text extracted from digital ones can lose
  symbols such as minus signs and roots, so images are what users see.
- One exercise or its figure can continue onto the next page.
- Answer keys, when present, may be at the end of the exam PDF. They can be
  incomplete.
