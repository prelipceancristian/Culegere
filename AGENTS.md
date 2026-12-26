# Culegere

A local tool that turns Romanian maths PDFs (grades 5-8) into a tagged exercise
bank, then builds worksheets and Google Forms quizzes from it.

## Read before working

- The backlog: GitHub Project board **Culegere Backlog**
  (https://github.com/users/prelipceancristian/projects/3) — one issue per PBI
  or idea; the board column is its status and the `Priority` field its order.
  Read it with `gh project item-list 3 --owner prelipceancristian --format json`;
  read a card with `gh issue view <number>`. `BACKLOG.md` is now just a pointer.
- `specs/overview.md`: scope and architecture
- `specs/decisions.md`: agreed decisions and open questions
- `specs/roadmap.md`: build steps and current status
- `specs/step-N.md`: the detailed spec for the step being built

`specs/initial_plan.md` is the original plan, kept for reference. Where it differs
from `specs/decisions.md`, the decisions win.

## Workflow

The preferred way to work is the autonomous dev loop (skill `dev-loop`). A lean
orchestrator reads the backlog from the GitHub Project board (see "Read before
working") and picks the next card. For each card it delegates the context-heavy
work to fresh subagent sessions: one writes the spec, the next implements and
reviews it on a feature branch in the main checkout. The spec is the single
approval gate; after approval the loop proceeds on its own and, once review
passes, it commits, pushes and opens a PR automatically. It repeats until the
backlog is empty or the user stops it.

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

The `dev-loop` skill overrides step 7's commit/push rule: there, after a feature
passes its review, it commits, pushes and opens a PR on its own. The approval
gate for the dev loop is the spec, not the merge.

### Backlog board

The backlog lives on the **Culegere Backlog** project (number 3), not in
`BACKLOG.md`. Status columns: `Not started` → `Spec written` → `Approved` →
`In Progress` → `Done`, plus `Blocked` and `Icebox`. Priority is the `Priority`
field (`High` / `Medium` / `Low`). Advance a card's column as its state changes:

    gh project item-edit --id <item-id> --project-id <project-id> \
      --field-id <status-field-id> --single-select-option-id <option-id>

The item, field and option ids come from `gh project item-list 3` and
`gh project field-list 3` (both `--owner prelipceancristian --format json`);
the project id from `gh project list --owner prelipceancristian --format json`.
Feature descriptions are refined in the issue body, not in the repo. Use the
`write-issue` skill to add a new backlog issue (short draft, approval, then
create and add to the board).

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
