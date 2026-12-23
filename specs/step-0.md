# Step 0: test the risky parts

Status: Draft, awaiting approval

## Goal

Find out early whether three things work, before building the core. Code here may
be rough. Parts that work are moved into the core in step 1.

## A. Split digital exams

Inputs in `samples/`:

| File | Answer key |
|---|---|
| `IASI_V1_EN_subiect_test antrenament_.pdf` | in the same file |
| `Model_EN_2021.pdf` | in the same file |
| `Simulare_Pitesti_2021.pdf` | none |

Without AI, find each exercise and save it as one or more images, plus a JSON file
with subject, exercise number, source page, position on the page, and answer if
there is one.

Cleanup: remove headers, footers, page numbers, answer grids, the points column
and the original exercise number. Keep answer choices, figures and tables.

Answers: the letter for Subjects I and II. For Subject III, an image of the
matching part of the answer key.

Pass when:

- each file gives exactly 18 exercises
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

## C. Create a Google quiz

Create a quiz with two multiple-choice exercises, shown as images, with letter
choices and correct answers. For the image, try a temporary Drive link and remove
the sharing afterwards. This approach is not yet verified.

Pass when:

- the quiz shows both images and grades a test submission correctly
- the images are still shown after the Drive sharing is removed

If images cannot be made to work, record what was tried and decide on another way
before step 3.

The user must provide, with guidance: a Google Cloud project on the admin account,
with the Forms and Drive APIs enabled and a desktop OAuth client file placed in
`secrets/`. Use the narrow `drive.file` permission.

## Where things go

- Code: `experiments/step0/`
- Results: `out/step0/` (not committed)
- Findings: `specs/step-0-results.md`

## Not in this step

Database, web app, logins, AI, scans.

## To confirm on approval

1. Part C uses images. You earlier said to set Google Form images aside. Keep the
   image test now, or defer part C to step 3?
2. Is an image of the answer key acceptable as the answer for Subject III?
