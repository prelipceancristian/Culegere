# Culegere

Turns Romanian maths PDFs into a tagged exercise bank, then builds worksheets and
Google Forms quizzes from it. In early development; see `specs/roadmap.md`.

## Setup

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then:

```
uv sync
uv run playwright install chromium   # needed for PDF export
uv run pytest
```

uv installs the right Python version itself.

## Sample files

PDFs in `samples/` are not stored in Git. Copy them by hand to other computers.

## Import and inspect a bank

```
uv run python -m culegere.cli import samples --bank bank   # all current-format PDFs in a folder
uv run python -m culegere.cli import samples/Model_EN_2021.pdf --bank bank
uv run python -m culegere.cli list --bank bank
```

Unsupported PDFs (old format, scans, non-exam documents) are reported as errors
and skipped; the rest are imported.

## Browse the bank (read-only demo)

```
uv run python -m culegere.webapp --bank bank
```

Then open http://127.0.0.1:8000. Pick a source to see its exercises grouped by
subject, with crops and answers. No login, no editing. Use `--host 0.0.0.0` to
reach it from another computer on the same network.

## Evaluare Națională sheets

In the web app open **Evaluare Națională**, choose a subject (I/II/III) and an exercise
number (1–6). The sheet stacks that exercise from every source, with the source
filename below each one. Use the **Tipărește** button or the browser's print
function (with "Save as PDF") to export; hidden exercises and answers are not
included.

## Step 0 experiments

Each part is runnable on its own and accepts paths as arguments:

```
uv run python -m experiments.step0.split [PDF ...] [--out out/step0/split]
uv run python -m experiments.step0.export [--split-dir ...] [--out ...]
uv run python -m experiments.step0.ai_trial --dry-run
uv run python -m experiments.step0.ai_trial   # needs OPENROUTER_API_KEY
uv run python -m experiments.step0.classify_trial [SOURCE ...]
```

Outputs go to `out/step0/` (not committed). The Step 0 export experiment
needs KaTeX assets separately (set `CULEGERE_KATEX_DIR`).

## Working with an agent

`AGENTS.md` holds the project rules, for both OpenCode and Claude Code
(`CLAUDE.md` imports it). Skills are in `.claude/skills/`:

- `implement-step`: build an approved spec
- `review-step`: check the changes against it
