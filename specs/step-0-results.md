# Step 0 results

Status: complete. Crops accepted; Haiku 5.5 selected; hybrid approach and taxonomy kept; grouping skipped.

## A. Split digital exams

Code: `experiments/step0/split.py`

Commands:

```
uv run python -m experiments.step0.split [PDF ...] [--out out/step0/split] [--scale 3]
```

Checked:

- Each of the three current-format files gives 18 exercises (6 per subject).
- Letter answers for `IASI_V1_EN_subiect_test antrenament_.pdf` and
  `Model_EN_2021.pdf` match the answer keys.
- `Simulare_Pitesti_2021.pdf` imports with `answer: null` and no error.
- Edge cases:
  - Model I.6 (two choices) kept whole.
  - IASI Subject III figures on grid paper (ex. 4) are kept.
  - IASI Subject III figure beside an answer grid (ex. 2, calculator) is kept.
  - Answer grids are removed and the remaining content is compacted.
  - Pitesti II.6 figure continues from page 3 to page 4 (two parts).
  - Pitesti III.5 continues from page 4 to page 5 (two parts).
  - Subject III answer-key blocks are cropped per exercise; IASI answers span
    pages 11–12.
- Contact sheets are in `out/step0/split/contact-sheets/`.

User accepted the contact sheets and crops.

## B. Export a worksheet

Code: `experiments/step0/export.py`

Commands:

```
uv run python -m experiments.step0.export [--split-dir out/step0/split] \
    [--out out/step0/export] [--pick SOURCE:SUBJECT:NUMBER ...] [--no-answers]
```

Produces `out/step0/export/worksheet.pdf` and `worksheet-answers.pdf` with
8 split exercises and 2 typed LaTeX exercises. Checked visually:

- numbering restarts at 1;
- fractions, roots and Romanian diacritics render correctly;
- images are sharp (rendered at 3×) and exercise blocks do not split across
  pages;
- the answer key marks missing answers as `Răspuns lipsă (nu există cheie)`
  and embeds Subject III answer images;
- external network requests are aborted during rendering, so it works offline
  once KaTeX (vendored) and Chromium (Playwright) are installed.

## C. AI trial

Code: `experiments/step0/ai_trial.py`

Pages sent (4): Model 2021 p.1, Iasi 2013 p.1, Simulare CJ 2012 p.1 and p.2.
All 12 calls (4 pages × 3 models) succeeded and returned valid JSON.

| Model                          | What it found on each page             | Issues                                                                                                     | Total / 4 pages | Cost per page |
| ------------------------------ | -------------------------------------- | ---------------------------------------------------------------------------------------------------------- | --------------- | ------------- |
| `anthropic/claude-haiku-5.5`   | 9, 9, 10, 3 exercises — correct counts | Clean transcription; some grades given as ranges (`5-8`)                                                   | $0.00782        | $0.00195      |
| `deepseek/deepseek-v4.1-flash` | 9, 9, 10, 3 — correct counts           | Left `5p 1.` prefixes; one math error: `(2√3-5)^0` instead of `^2` (Simulare CJ p.2 III.1); verbose output | $0.02382        | $0.00596      |
| `google/gemini-3.8-flash`      | 9, 9, 10, 3 — correct counts           | Clean transcription; verbose LaTeX/tables; most expensive                                                  | $0.05165        | $0.01291      |

Total spend: **$0.08329** (limit $2).

Classification: all three produce plausible grade, area, topic, type and
difficulty labels. Gemini gives the most specific single-grade labels;
DeepSeek tends to label arithmetic topics as "Algebră".

Recommendation for user approval: **`anthropic/claude-haiku-5.5`** — lowest
cost by a wide margin and clean transcriptions. Gemini is comparable in
accuracy but costs ~6.6× more; DeepSeek needs cleanup and had one wrong
exponent.

The runner now retries transient network errors and resumes from existing
output files. User approved `anthropic/claude-haiku-5.5` and the hybrid approach.

### Split-exercise follow-up trial

Code: `experiments/step0/classify_trial.py`. Sent the 18 already-split
exercises from `Model_EN_2021` individually to Haiku, asking only for
`transcription_latex`, `choices`, `answer`, and classification fields — no
bounding boxes.

- All 18 returned valid JSON matching the allowed values.
- Total cost: **$0.00853** for the full 18-exercise exam
  (~$0.00047 per exercise).
- The page-level trial cost $0.00195 for Model p.1 (9 exercises), i.e.
  ~$0.00022 per exercise; the split approach costs about 2× as much per
  exercise because the prompt is repeated per call, but it is still under
  one cent per exam and avoids asking the model to detect boxes.
- Classification is plausible but different between runs: for example,
  Model II.1 came out as grade 6 in the page trial and grade 5 in the split
  trial. This confirms that the grade/area/topic vocabularies need to be
  fixed and calibrated with the teacher.

Outputs: `out/step0/ai-trial/split-exercises/Model_EN_2021/` and
`out/step0/ai-trial/split-exercises/summary.json`.

### Taxonomy-constrained topic trial

Code: `experiments/step0/taxonomy_trial.py`. Same 18 `Model_EN_2021`
exercises, same Haiku model, but the prompt included `specs/taxonomy.json`
and the model had to return topic IDs from the catalog (an earlier attempt
asking for exact topic strings caused the model to copy whole catalog lines,
so short IDs were added).

- All 18 responses were valid and every topic ID was in the taxonomy.
- Average: **2.39 topics per exercise** (multiple topics now captured).
- Cost: **$0.01309** for the 18 exercises (~$0.00073 each) — about 54% more
  than the free-text classification run, because the taxonomy is included
  in every prompt.
- Examples of the effect:
  - `S1 ex1` free text: “Descompunerea numerelor în factori primi” → taxonomy:
    `Operații cu numere naturale` + `Divizibilitatea numerelor naturale`.
  - `S3 ex2` → `Operații cu numere reale reprezentate prin litere`,
    `Descompuneri în factori`, `Fracții algebrice`.
  - `S3 ex4` → `Paralogramul; linie mijlocie și centrul de greutate`,
    `Trapezul; linia mijlocie în trapez`, `Teorema lui Thales și reciproca`,
    `Triunghiuri asemenea; criterii de asemănare`.
- Gaps visible:
  - `S1 ex6` (time/duration) got only `Operații cu numere naturale`; the
    curriculum taxonomy has no explicit time/units topic under “Numere”.
  - `S1 ex1` picked both `Operații cu numere naturale` and
    `Divizibilitatea numerelor naturale`, which may be acceptable as
    multi-topic but shows some over-tagging is possible.
  - Some exercises get a topic from a different grade than expected; this is
    fine because an exercise can cover several topics/grades.

Takeaway: providing the taxonomy works well with stable IDs, but the catalog
should be reviewed with the teacher for missing topics (e.g. units of
measure/time) and the desired granularity.

### Grouping trial (taxonomy IDs)

Code: `experiments/step0/grouping_trial.py`. The 18 `Model_EN_2021` exercises
were batched into one request each for group sizes 6, 10 and 15, with the same
taxonomy IDs prompt.

| Group size   | Calls | Total cost | Cost / exercise | Exact topic match vs 1-by-1 | Avg Jaccard |
| ------------ | ----: | ---------: | --------------: | --------------------------: | ----------: |
| 1 (previous) |    18 |   $0.01309 |        $0.00073 |                           — |           — |
| 6            |     3 |   $0.00531 |        $0.00029 |                        8/18 |        0.72 |
| 10           |     2 |   $0.00511 |        $0.00028 |                        6/18 |        0.65 |
| 15           |     2 |   $0.00492 |        $0.00027 |                        5/18 |        0.61 |

All responses were syntactically valid and every topic ID was in the taxonomy.
Grouping cuts cost by ~60%: the shared taxonomy prompt is paid once per batch.
Topic agreement with the per-exercise run drops as the batch grows, though the
differences are often small (a topic omitted or an alternative chosen).
`size 6` looks like the best cost/consistency trade-off; `size 10/15` save
only ~$0.00001–0.00002 more per exercise.

Outputs: `out/step0/ai-trial/grouping-trial/`.
