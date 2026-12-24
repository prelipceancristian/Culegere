# Implementation plan

A local tool that turns math PDFs into a tagged exercise bank, then builds
worksheets and Google Forms from it. Managed by one teacher, with optional
limited users.

## Principles

- AI reads, classifies and writes exercises. Code does everything else.
- The core is separate from the interface, so a web app and a later AI agent use
  the same operations.
- Each source is processed once. Originals are never changed.
- Works on Windows first, with nothing Windows-only. The interface is in
  Romanian.

## Parts

| Part          | What it does                                                                        |
| ------------- | ----------------------------------------------------------------------------------- |
| Ingestion     | Turns sources into tagged exercises                                                 |
| Core          | Holds the bank and offers operations: search, edit, import, make sheet, create Form |
| Web app       | Opens in the browser and requires login                                             |
| Agent (later) | Calls the same operations through MCP, or is built into the app                     |

Code is in Python. The AI model and provider are settings.

## Users and access

| Role         | Can do                                                                            |
| ------------ | --------------------------------------------------------------------------------- |
| Admin        | Everything: ingestion, bank management, sheets, Forms, users and limits           |
| Limited user | Invited teachers: generate sheets only, within limits. No uploads or bank changes |

- The admin creates accounts. There is no self-registration.
- The admin can reset passwords and disable accounts.
- Passwords are stored hashed, using an established authentication library.
- The core checks permissions, so the web app and the agent follow the same
  rules.
- Invited teachers can edit their own sheet, but those edits never change the
  bank.
- The admin pays for AI use. Each teacher gets a monthly number of AI sheets
  and a cap on new exercises per sheet, with one overall spending limit.
- Every AI call is logged with its user and cost. Limits are checked against
  this log.

## Going online (later)

The app starts local and later moves to a host on the internet, where other
teachers can be invited.

Build in from the start:

- Every exercise and sheet has an owner. Sheets are private, and the admin
  chooses which sources invited teachers can use.
- Accounts are created by invitation.
- Database access is kept in one layer, so it can change if SQLite is outgrown.

Before inviting anyone:

- Add HTTPS and login rate limits, and schedule backups.
- Share exercises from manuals only if you have the right to.
- Add a privacy notice and account deletion, since teachers' data is stored.

## Exercise bank

An SQLite database holds all exercise data. It is a single file, needs no
server, and supports indexed lookups, full-text search and safe updates. Images
and original files stay on disk, referenced by relative paths.

```
bank/
  bank.db      exercises, tags, sources
  sources/     original files
  images/      exercise images
  outputs/     sheets
```

Each exercise record holds:

- Identity: id, origin (manual, exam, book, teacher, generated), source.
- Classification: grade, area, topic, type, difficulty (1–3), extra tags such
  as olympiad.
- Exam position: subject and exercise number, where they apply.
- Content: text, answer and where the answer came from.
- Version: which tag list and model classified it.

Areas and topics come from a fixed list based on the curriculum.

The database also records sources, saved sheets, users and AI usage. Text
search ignores Romanian diacritics. The bank is backed up automatically from the
first version.

## Ingestion

Sources are manuals, exam papers, other books, Olympiad papers and the
teacher's own exercises. PDF comes first.

1. Known digital layouts are split by code. A current-format exam must give 18
   exercises, or it is flagged.
2. Everything else is read by AI. Very poor scans are skipped and listed.
3. Manuals: AI finds exercises and their chapter and lesson, skipping theory
   and worked examples. Shared instructions and figures stay with each
   exercise.
4. Typed exercises go straight to classification.
5. Cleanup: code crops each exercise as an image and removes squared answer
   space, headers, footers and original numbering, so sheets can number
   exercises afresh.
6. Classification: AI adds tags and difficulty. Answers come from the answer
   key (barem) or manual when present.
7. Duplicates are detected and offered for merging. Identical files are skipped
   at import.
8. Long imports run in the background and resume after a failure, without
   paying again for finished pages.

Exercises enter the bank directly, with no review step at import.

Website sync: one button compares Sorin Borodi's page with what is already
downloaded. It fetches new files, including Google Drive and Docs links, and
lists failures. Word files are listed too, until Word import exists. Start with
tests from 2021 onwards and skip online tests.

## Managing the bank

One screen lets the teacher search and filter, view, edit, retag, reclassify,
add, import, delete and merge duplicates.

If an exercise is faulty, create a new typed copy. AI drafts it from the
original, the admin corrects it, and any figure is reused. The original is
hidden, so later imports don't bring it back.

After the tag list changes, selected exercises can be reclassified in bulk. New
exercises from invited teachers wait in an approval queue.

## Using the exercises

Evaluarea Națională sheets: pick subject, exercise number, years and count. The
result is a PDF, with no AI involved.

Personalised sheets:

1. Pick grade, topics, types, difficulty and number, and add notes on what to
   focus on.
2. Code selects matching exercises.
3. AI writes new ones where asked, using the manual's lessons and bank examples,
   each with an answer marked as AI-made.
4. The teacher reviews the sheet once, swaps or edits exercises, and exports the
   PDF.
5. New exercises on the exported sheet join the bank. Those from limited users
   wait for the admin's approval.

Sheet output: sheets are saved and can be reopened. Each exports as a PDF, with
math rendered properly and an optional separate answer key.

### Google Forms

1. Pick multiple-choice exercises, an existing sheet or a new file.
2. Review once. Answers proposed by AI are marked.
3. The app creates the quiz, with each exercise as an image and two or more
   letter choices.

Publish the Google Cloud project instead of leaving it in testing, where
authorizations expire after seven days.

There is no automated answer checking.

## Build order

| Step | Build                                                                              | Done when                                                      |
| ---- | ---------------------------------------------------------------------------------- | -------------------------------------------------------------- |
| 1    | Core with roles, database, digital exam import with answer keys                    | Exams appear as exercises in the bank                          |
| 2    | Web app: browse and Evaluare Națională sheets                                      | The teacher prints a sheet by subject and number               |
| 3    | AI ingestion (scans, old format, typed), transcription, classification, duplicates | Scans and typed exercises are searchable by topic              |
| 4    | Grade 8 manual and personalised sheets                                             | A generated sheet is used with a student                       |
| 5    | Google Forms                                                                       | A quiz grades itself correctly                                 |
| 6    | Website sync                                                                       | One click brings in only new tests                             |
| 7    | Grades 5–7 and other sources                                                       | Each is added and searchable                                   |
| 8    | MCP server or built-in agent                                                       | A plain-language request produces a sheet                      |
| 9    | Usage limits, invitations and hosting                                              | An invited teacher generates a sheet online within their limit |

## Deferred from the web app (tracked, not dropped)

These were originally part of the web app step; they are deferred so we do not
lose sight of them:

- **Login and users**: no accounts, sessions, password handling or roles in the
  first web version. The web app acts as the single admin. Accounts and limits
  still belong to the hosted, multi-teacher phase (Step 9).
- **Bank editing**: editing exercises, re-cropping, hiding/deleting, merging
  duplicates and search stay deferred; mistakes are still fixed in the bank by
  hand or through core/CLI until this returns.
- **Tags and taxonomy**: unități/topics are not built in the web app. AI
  classification (Step 3) proposes them first, because hand-tagging everything
  would be too much work. Manual tag editing is still wanted and will return
  later, after AI tags exist.
- **Source metadata**: year, session and scope inferred from PDF contents are
  left to AI later. Until then, Evaluare Națională sheets label exercises with the source
  filename.
- **Sheet extras**: answer keys on Evaluare Națională sheets, PDF file export and KaTeX
  rendering are deferred; the first Evaluare Națională sheet is a print-ready HTML page.

## Before starting

- Before step 4, compare two or three models on about 10 real pages.
- Before step 5, test the extraction on one manual chapter.
- Before step 4, draft the list of areas and topics with the teacher.
- Keep a set of sample PDFs as tests for the importer.
- Before going online, choose a host.
