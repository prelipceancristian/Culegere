# Roadmap

Detailed specs are written one step at a time.

| Step | Build                                                                                        | Done when                                                      | Status                                                                              |
| ---- | -------------------------------------------------------------------------------------------- | -------------------------------------------------------------- | ----------------------------------------------------------------------------------- |
| 0    | Test the risky parts (split, export, AI)                                                     | See `step-0.md`                                                | Done — crops accepted; Haiku 5.5 chosen; hybrid and taxonomy kept; grouping skipped |
| 1    | Core, database, roles, import of digital current-format exams with answer keys where present | The digital sample exams appear correctly in the bank          | Done — core, db, splitter, CLI; three samples imported with images and answers      |
| 2    | Web app: browse and Evaluare Națională sheets (login, editing, tags deferred)                | The teacher prints a sheet by subject and exercise number      | Done — browse demo promoted, Evaluare Națională sheets (print-ready HTML)           |
| 3    | AI ingestion (scans, old format, typed), transcription, classification                       | Scans and typed exercises are searchable by topic              | Done — AI segmentation, enrichment, typed import, search, web topics             |
| 4    | Grade 8 manual and personalised sheets                                                       | A generated sheet is used with a student                       | Not started                                                                         |
| 5    | Google Forms                                                                                 | A quiz grades itself correctly                                 | Not started                                                                         |
| 6    | Website sync                                                                                 | One click brings in only new tests                             | Not started                                                                         |
| 7    | Grades 5-7 and other sources                                                                 | Each is added and searchable                                   | Not started                                                                         |
| 8    | MCP server or built-in agent                                                                 | A plain-language request produces a sheet                      | Not started                                                                         |
| 9    | Usage limits, invitations, hosting                                                           | An invited teacher generates a sheet online within their limit | Not started                                                                         |

Step 0 is complete; see `specs/step-0-results.md`.
Step 1 is complete; see `specs/step-1.md`.
Step 2 is complete; see `specs/step-2.md`. Run the web app with
`uv run python -m culegere.webapp --bank bank`. Items deferred from the web app
(login/users, editing, tags/taxonomy, source metadata) are tracked in
`specs/initial_plan.md` and `specs/decisions.md`.
Step 3 is complete; see `specs/step-3.md`. Duplicate detection remains deferred.
Next: Step 4 (Grade 8 manual and personalised sheets).
Before step 4 (manual): test extraction on one manual chapter.
