# Step 0: test the risky parts

Status: Draft, awaiting approval

## Goal

Find out early whether three things work, before building the core. Code here may
be rough. Parts that work are moved into the core later.

## A. Split digital exams

Inputs in `samples/`:

| File | Format | Answer key |
|---|---|---|
| `IASI_V1_EN_subiect_test antrenament_.pdf` | current (18 ex.) | in the same file |
| `Model_EN_2021.pdf` | current (18 ex.) | in the same file |
| `Simulare_Pitesti_2021.pdf` | current (18 ex.) | none |

Without AI, find each exercise and save it as one or more images, plus a JSON file
with subject, exercise number, source page, position on the page, and answer if
there is one.

Cleanup: remove headers, footers, page numbers, answer grids, the points column
and the original exercise number. Keep answer choices, figures and tables.

Answers: the letter for Subjects I and II. For Subject III, an image of the
matching part of the answer key — this is acceptable and final.

Edge cases to cover:

- a question with only two choices (e.g. Model 2021 I.6)
- a figure that is itself a grid, which must not be removed with the answer grid
- a figure beside the answer grid
- an answer key solution that continues onto the next page
- an exercise or its figure that continues onto the next page

Pass when:

- each current-format file gives exactly 18 exercises
- no exercise is missing text, choices or its figure, including those that
  continue onto another page
- the letter answers match the key for both files that have one
- the file without a key imports with empty answers and no error
- the user has looked at a contact sheet of all images and accepted the crops

## B. Export a worksheet

Build a PDF with KaTeX and Chromium from about 8 split exercises and 2 typed LaTeX
exercises.

Pass when:

- exercises are numbered afresh
- fractions, roots and Romanian diacritics render correctly
- images are sharp in print and no exercise is cut across two pages
- an optional answer key is produced, with missing answers clearly marked
- it works with no internet connection after installation

## C. AI trial

Send 3–4 pages from two sample PDFs to three candidate models through OpenRouter:

- one page from a current-format digital exam (e.g. Model 2021)
- two or three pages from the old-format PDFs (`Iasi_EN_2013.pdf` and
  `Simulare_CJ_matem_2012.pdf`), which are scanned

Candidate models (all support images on OpenRouter):

| Model | Prompt $/1M tok | Output $/1M tok |
|---|---|---|
| `google/gemini-3.8-flash` | $0.83 | $4.13 |
| `anthropic/claude-haiku-5.5` | $0.10 | $0.50 |
| `deepseek/deepseek-v4.1-flash` | $0.13 | $0.59 |

Compare:

- whether each exercise is found and bounded correctly
- the quality of transcription to LaTeX, especially fractions, roots and
  diacritics
- the accuracy of classification into grade, area, topic, type and difficulty
- cost per page, for budgeting

Pass when:

- a clear winner is identified by cost and accuracy
- the user has approved the choice

The user must provide an OpenRouter API key and set a spending limit before this
part starts. A typical page costs ~$0.001–0.004, so the trial is negligible.

## Where things go

- Code: `experiments/step0/`
- Results: `out/step0/` (not committed)
- Findings: `specs/step-0-results.md`

## Not in this step

Database, web app, logins, Google Forms.

## Confirmed on approval

1. An image of the answer key is acceptable as the answer for Subject III.
