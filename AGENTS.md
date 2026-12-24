# Culegere

A local tool that turns Romanian maths PDFs (grades 5-8) into a tagged exercise
bank, then builds worksheets and Google Forms quizzes from it.

## Read before working

- `BACKLOG.md`: all PBIs and ideas, ordered by priority
- `specs/overview.md`: scope and architecture
- `specs/decisions.md`: agreed decisions and open questions
- `specs/roadmap.md`: build steps and current status
- `specs/step-N.md`: the detailed spec for the step being built

`specs/initial_plan.md` is the original plan, kept for reference. Where it differs
from `specs/decisions.md`, the decisions win.

## Workflow

The preferred way to work is the autonomous dev loop (skill `dev-loop`). The
agent reads `BACKLOG.md`, picks the next PBI, writes its spec, and implements
it after approval on a feature branch in the main checkout. It repeats until
the backlog is empty or the user stops it.

When working step-by-step without the loop:

1. Write `specs/step-N.md` for the next step.
2. Wait for the user to approve it. Do not implement an unapproved spec.
3. Create and check out a feature branch from `main` in the main checkout
   with a short descriptive name (e.g. `pbi-4-manual`, `sheet-builder`).
4. Implement and test it (skill `implement-step`).
5. Review it against the spec (skill `review-step` or the `reviewer` agent).
6. Update `specs/roadmap.md` and `specs/decisions.md`.
7. Open a PR against `main`. Commit only when the user asks. Never push or
   merge unless asked.

### Branches

Work on a feature branch in the main checkout; do not use git worktrees.
Ignored local assets (`samples/`, `bank/`, `secrets/`) are not copied into
worktrees, so each one would need samples and manuals re-imported and the
OpenRouter API key added again to test AI features. The main checkout keeps
them available across branch switches. Each PBI gets its own branch with a
descriptive name.

## Rules

- The core holds all operations and permission checks. The web app and the later
  MCP server only call the core.
- Database access stays in one layer.
- AI reads, classifies and writes exercises. Code does everything else.
- The code must run on Windows, macOS and Linux. Use `pathlib`, set file
  encodings explicitly, and do not depend on a shell or OS-specific tools.
- The interface is in Romanian, with correct diacritics. Code, comments, specs
  and commit messages are in English.
- Original source files are never changed.
- Answer keys are optional. A missing answer is normal, not an error.
- Do not store data about students.
- Never commit `samples/`, the exercise bank, outputs or secrets.

## Commands

```
uv sync              # install Python and dependencies
uv run pytest        # run tests
uv run ruff check    # lint
uv run ruff format   # format
```

Tests that need files in `samples/` must be skipped when the files are absent.
