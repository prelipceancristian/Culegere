# Culegere

A local tool that turns Romanian maths PDFs (grades 5-8) into a tagged exercise
bank, then builds worksheets and Google Forms quizzes from it.

## Read before working

- The backlog: GitHub Project board **Culegere Backlog**
  (https://github.com/users/prelipceancristian/projects/3) — one issue per PBI
  or idea; the board column is its status and the `Priority` field its order.
  Read it with the GitHub MCP server (`projects_list`, method
  `list_project_items`, `owner: "prelipceancristian"`, `project_number: 3`,
  `field_names: ["Status", "Priority"]`); read a card with `issue_read` (`method:
  "get"`). `BACKLOG.md` is now just a pointer.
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

### GitHub operations (MCP)

Use the **GitHub MCP server** tools for all GitHub operations — issues, labels,
comments, the Project board and pull requests — instead of calling `gh` from the
shell. Use `git` in the shell only for local branch, commit and push operations.

The relevant tools are `projects_list`, `projects_get`, `projects_write`,
`issue_read`, `issue_write`, `list_issues`, `add_issue_comment`,
`update_issue_comment`, `create_pull_request`, `merge_pull_request` and
`pull_request_read`.

### Backlog board

The backlog lives on the **Culegere Backlog** project (number 3, owner
`prelipceancristian`, repo `prelipceancristian/Culegere`), not in `BACKLOG.md`.
Status columns: `Not started` → `Spec written` → `Approved` → `In Progress` →
`Done`, plus `Blocked` and `Icebox`. Priority is the `Priority` field
(`High` / `Medium` / `Low`).

- Read cards: `projects_list` with `method: "list_project_items"`, `owner:
  "prelipceancristian"`, `project_number: 3`, `field_names: ["Status",
  "Priority"]`. Each item gives `id`, `content.number` (the issue number),
  `content.title`, `content.labels` and `fields` with the Status/Priority
  values. If `pageInfo.hasNextPage` is true, paginate with `after:
  pageInfo.nextCursor` while keeping the same arguments. Read a card's full
  body and comments with `issue_read` (`method: "get"` / `"get_comments"`).
- Read field definitions: `projects_list` with `method:
  "list_project_fields"`.
- Advance a card or set priority: `projects_write` with `method:
  "update_project_item"`, `owner: "prelipceancristian"`, `project_number: 3`,
  `item_id: <item-id>` (or `issue_number` plus `item_owner` and `item_repo`),
  and `updated_field: { name: "Status", value: "In Progress" }` or `{ name:
  "Priority", value: "High" }`. Prefer the `{ name, value }` form, which
  accepts option names.
- Add an issue to the board: `projects_write` with `method: "add_project_item"`,
  `owner: "prelipceancristian"`, `project_number: 3`, `item_type: "issue"`,
  `item_owner: "prelipceancristian"`, `item_repo: "Culegere"`,
  `issue_number: <n>`.
- Leave a note on a card: `add_issue_comment` (`owner`, `repo`,
  `issue_number`, `body`).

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
