---
name: Autonomous Dev Loop
description: Backlog orchestrator for small, self-contained issues tagged `autonomous-dev`. No approval gate — read, spec, implement, review, PR into `autonomous-develop` and auto-merge, in priority order.
---

## Overview

This skill runs a **fully autonomous backlog orchestrator**. It works exactly
like the `dev-loop` skill — a lean top-level agent reads the board, picks the
next card, and delegates the context-heavy work (spec, then
implementation/review) to **fresh subagent sessions** in the main checkout.

The differences from `dev-loop`:

1. **No approval gate.** The orchestrator never asks for permission. It reads,
   writes the spec, implements and reviews on its own, end to end, without
   presenting anything to the user.
2. **Issue-only input.** It relies only on the information already in the issue
   body. Because the user wrote there enough to make the task unambiguous and
   there is no chance to ask questions, the spec step turns the issue directly
   into falsifiable acceptance criteria rather than gathering more input.
3. **Scoped to tagged issues.** It only works on issues that carry the
   `autonomous-dev` GitHub label. Every other card is ignored.
4. **Separate integration branch.** Work lands on `autonomous-develop`, not
   `main`. Each feature opens a PR against `autonomous-develop` and, once
   review passes, it is merged into that branch automatically. The user
   manually merges `autonomous-develop` into `main` when they are happy.
5. **Priority order.** Cards are picked highest-priority first
   (`High` > `Medium` > `Low`), breaking ties by board order (top first).

The orchestrator keeps going until there is no more eligible work, it hits a
blocker it cannot resolve on its own, or the user says stop.

## Rules

1. **No gate. Never stop to ask.** Read, spec, implement, review, ship —
   automatically. The loop only stops when out of work, blocked, or told to.
2. **Only `autonomous-dev` issues.** Any issue without the `autonomous-dev`
   label is out of scope for this loop and left untouched. The normal
   `dev-loop` owns the rest.
3. **Delegate per feature.** Spec-writing and implementation/review happen in
   fresh subagent sessions. Never do that heavy work in the orchestrator's own
   context.
4. **One feature at a time.** Wait for the current feature's subagent to finish
   before starting the next. Never run two features in parallel — they share
   the same checkout and would fight over branches and the working tree.
5. **Don't guess silently.** If the issue is genuinely ambiguous to the point
   that a *wrong* choice changes the outcome, treat it as a blocker: move the
   card to **Blocked**, comment why, and continue. Do not ask the user; just
   leave it blocked for them to refine and move on. Small ambiguities are
   resolved on the implementer's own judgement, documented in the spec.
6. **Acceptance criteria must be falsifiable.** "The sheet looks good" is not
   acceptable. "Running `uv run pytest` passes and the sheet renders 12
   exercises with source labels" is.
7. **Auto-ship after review.** Once a feature passes review, commit, push, open
   a PR against `autonomous-develop`, and merge it into that branch — all
   automatically. This overrides the `AGENTS.md` default of "never push or
   merge unless asked" *for this loop only*.
8. **Keep changes consistent with `AGENTS.md` and project rules.**

## The main checkout

Identical to `dev-loop`: all work happens in the main checkout (the original
project directory), never in git worktrees. It holds `specs/` plus the ignored
local assets — samples and manuals (`samples/`), the exercise bank (`bank/`)
and secrets such as `secrets/openrouter_api_key.txt`.

- Never create git worktrees; stay in the main checkout and switch branches
  there instead.
- Keep ignored assets in place and never commit them.
- Before delegating implementation, ensure the checkout is on `main` and clean
  (`git status`). After a feature completes, return to `main`.
- Re-read the board before each pick so you always work from the latest status,
  priority, label and description.

## Board reference

All board, issue, comment and PR operations use the **GitHub MCP server** tools;
do not call `gh` from the shell. The project is **Culegere Backlog**, number 3,
owned by `prelipceancristian`; the repo is `prelipceancristian/Culegere`.

List every card:

    projects_list({
      method: "list_project_items",
      owner: "prelipceancristian",
      project_number: 3,
      field_names: ["Status", "Priority"]
    })

Each item gives `id` (the item id), `content.number` (the issue number),
`content.title`, `content.labels`, and `fields` with the Status/Priority values.
If `pageInfo.hasNextPage` is true, paginate with `after: pageInfo.nextCursor`
and the same arguments. Read a card's full body/comments with `issue_read`
(`method: "get"` or `"get_comments"`).

The `autonomous-dev` tag lives on the **GitHub issue**, not on the project
board's own Labels field (the board item's `content.labels` can be absent or
different). Determine eligibility from the issue itself with `issue_read`
(`method: "get"` returns `labels`, `title` and `body`; `"get_labels"` returns
just the labels).

Move a card to another status column or change priority:

    projects_write({
      method: "update_project_item",
      owner: "prelipceancristian",
      project_number: 3,
      item_id: <item-id>,   # or issue_number + item_owner + item_repo
      updated_field: { name: "Status", value: "In Progress" }
    })

Status values: `Not started`, `Spec written`, `Approved`, `In Progress`, `Done`,
`Blocked`, `Icebox`. Priority values: `High`, `Medium`, `Low`. The `{ name,
value }` form accepts option names; no hard-coded field or option ids are
needed. If a field name fails, inspect definitions with `projects_list` and
`method: "list_project_fields"`.

Add an issue to the board:

    projects_write({
      method: "add_project_item",
      owner: "prelipceancristian",
      project_number: 3,
      item_type: "issue",
      item_owner: "prelipceancristian",
      item_repo: "Culegere",
      issue_number: <issue-number>
    })

Leave a note on a card without rewriting its description:

    add_issue_comment({
      owner: "prelipceancristian",
      repo: "Culegere",
      issue_number: <issue-number>,
      body: "..."
    })

Create, update or close issues with `issue_write` (`method: "create"` or
`"update"`), and create/merge pull requests with `create_pull_request` and
`merge_pull_request`.

## Models

Two subagent model roles, hard-coded as part of this skill:

- **Spec writer** — the better model: `openrouter/~deepseek/deepseek-pro-latest`.
  Pass this as the `model` of the spec-writer subagent.
- **Implementer** (and any other subagent) — the faster/cheaper model:
  `openrouter/~deepseek/deepseek-flash-latest`. Pass this as the `model` of
  these subagents.

## Loop

Run these steps in order. There is **no gate**; the orchestrator moves straight
through them and repeats until it runs out of eligible work. Spawn subagents
with the `subagent` tool, `general` agent, using the prompt templates in
"Delegation prompts".

### 1. Read the board and pick

Read the board with `projects_list` above. Filter to cards whose **GitHub issue**
carries the `autonomous-dev` label (check each with `issue_read`, `method:
"get"`; do not rely on the board item's `content.labels`, which can be absent or
different). From those, pick the single next card in this order (first match
wins):

1. A card in **In Progress**: implementation was interrupted. Its feature
   branch (and possibly a PR) is in the checkout. Resume: re-run the
   implementer against the same branch/spec. If the state is unrecoverable,
   move it to **Blocked** with an explanatory comment and move on.
2. A card in **Spec written**: go straight to step 3 (implement) — the spec
   already exists and needs no approval.
3. The highest-priority **Not started** card: `High` > `Medium` > `Low`,
   breaking ties by board order (top first). Go to step 2.
4. If none of the above: report what is left ("no eligible autonomous-dev work;
   everything is done, blocked, in progress elsewhere, or an icebox idea") and
   stop.

Ignore **Done**, **Icebox** and **Approved** cards (Approved implies an
orchestrator that stopped at the gate — leave it; it is out of this loop's
scope since this loop never asks for approval). Skip **Blocked** cards. Ignore
any card without the `autonomous-dev` label entirely.

### 2. Write the spec (delegate)

Determine the next step number N: check `specs/` for the highest existing
`step-N.md`, add 1. (The two loops share the `specs/` directory; use the next
free number regardless of who wrote the previous one.)

Spawn a **spec-writer subagent** (template below) with the absolute repo path,
the PBI title, the issue body and the step number N. Set its `model` to
`openrouter/~deepseek/deepseek-pro-latest`. It reads `specs/overview.md`,
`specs/decisions.md` and any existing spec the step depends on, then writes
`specs/step-N.md`. It returns a short summary.

Update the card:
- Move it to **Spec written**.
- Add a comment: "Spec written (autonomous): `specs/step-N.md`".

### 3. Implement and review (delegate)

- Ensure the checkout is on `main` and clean (`git status`). If the working
  tree is dirty, move the card to **Blocked** with an explanatory comment and
  move on.
- Move the card to **In Progress**.
- Spawn the **implementer subagent** (template below) with the absolute repo
  path, the spec path, and a feature-branch name. It creates the branch,
  implements (`implement-step` skill where available), runs tests and lint,
  reviews against the acceptance criteria (`review-step` skill or the
  `reviewer` agent), fixes issues, updates `specs/roadmap.md` and
  `specs/decisions.md`, then commits, pushes, and opens a PR against
  **`autonomous-develop`** (not `main`) with the GitHub MCP `create_pull_request`
  tool, and merges it into `autonomous-develop` with `merge_pull_request` — all
  on its own.
- On success (subagent returns the PR URL and confirms the merge): move the
  card to **Done**, add a comment with the PR URL, and `git checkout main`.
- On a blocker (subagent returns a clear blocker): move the card to **Blocked**,
  add a comment "Blocked by: <reason>", and go back to step 1.

### 4. Continue

Report a one-line summary to the user ("PBI-X done — PR #N (merged to
`autonomous-develop`)"). Then go back to step 1 automatically.

**Do not ask whether to continue.** The loop only stops when it runs out of
eligible work, hits a blocker with no other eligible card to take, or the user
says stop.

## The `autonomous-develop` integration branch

Work never touches `main` directly. The flow per feature:

- Feature branch is cut from `autonomous-develop` (so it already contains
  previously merged autonomous work and stacks cleanly). If
  `autonomous-develop` does not exist locally, the implementer creates it from
  `main` and pushes it once.
- PR is opened `feature-branch` → `autonomous-develop`.
- After review passes, the implementer merges it into `autonomous-develop`
  (merge commit — do not squash or rebase, so the PR merge is preserved and
  auditable) and pushes the updated `autonomous-develop`.

The user later merges `autonomous-develop` into `main` when satisfied, or asks
for a PR from `autonomous-develop` to `main`.

## Delegation prompts

Use these templates to spawn subagents (the `subagent` tool, `general` agent).
Subagents run in the main checkout (the current working directory). Wait for
each subagent's final result before proceeding.

### Spec writer

Set the subagent's `model` to `openrouter/~deepseek/deepseek-pro-latest`.

    You are writing a spec in the "Culegere" project, for the autonomous dev
    loop. There is no approval gate, so the spec must stand alone from the issue
    body only: resolve small ambiguities with your own best judgement and record
    them explicitly rather than leaving open threads for a human.

    Repo (absolute path): <REPO>

    Read `specs/overview.md`, `specs/decisions.md` and any existing spec the new
    step depends on before writing.

    Write `specs/step-<N>.md` for this backlog item:
      Title: <TITLE>
      Description: <ISSUE BODY>

    The spec must include:
    - Goal: what the step delivers, in one sentence
    - Scope: what is in and what is explicitly out
    - Acceptance criteria: concrete, falsifiable checks
    - Assumptions & decisions: where the issue was ambiguous, the choices you
      made and why (this replaces "open questions"; do not leave open questions
      for a human to answer)
    - Dependencies: other steps or external inputs needed

    Keep code, comments and specs in English; interface text in Romanian with
    correct diacritics. Match the style of the existing specs.

    Return a short summary: the goal, the acceptance criteria, any assumptions
    you made, and any risks or tradeoffs. Do not move board cards, create
    branches, or write code.

### Implementer

Set the subagent's `model` to `openrouter/~deepseek/deepseek-flash-latest`.

    You are implementing an autonomous spec in the "Culegere" project, on the
    `autonomous-develop` integration branch. There is no approval gate and no
    one to ask; make the calls yourself, document deviations, and only stop for
    a genuine blocker.

    Repo (absolute path): <REPO>
    Spec: `specs/step-<N>.md` — read it first.

    Stay in the main checkout; never create a git worktree. Work in this order:

    1. Ensure the checkout is on `main` and clean before branching.
    2. Ensure the `autonomous-develop` branch exists (create it from `main` and
       push it once if it is missing locally or on origin).
    3. Create and check out a feature branch from `autonomous-develop` with a
       short descriptive name, e.g. `<BRANCH>`.
    4. Implement the spec. Follow the `implement-step` skill if it is available
       to you.
    5. Run `uv run pytest` and `uv run ruff check`; fix everything until green.
    6. Review the changes against the spec's acceptance criteria (follow the
       `review-step` skill, or the `reviewer` agent if available); fix what you
       find.
    7. Update `specs/roadmap.md` and `specs/decisions.md` if the step changes
       them.
    8. Commit everything on the feature branch, push it, and open a PR with the
       GitHub MCP `create_pull_request` tool with the base `autonomous-develop`
       (title and body summarising what changed and how it was tested). Do not
       call `gh`.
    9. Merge the PR into `autonomous-develop` with the GitHub MCP
       `merge_pull_request` tool (merge commit — do not squash or rebase) and
       push the updated `autonomous-develop`.

    If something genuinely blocks a correct result — an external input that is
    unavailable, an un-resolvable ambiguity that changes the outcome, or a test
    you cannot make pass — stop there and report it clearly rather than
    guessing.

    Return: the PR URL, confirmation the PR was merged into `autonomous-develop`,
    the test and lint summary, and any deviations from the spec with reasons, or
    a clear blocker. Do not move board cards; the orchestrator does that.

## Pause and resume

The orchestrator can be stopped at any time ("stop" or "pause"). State lives on
the board and in git, so a resume starts at step 1 and finds the next action
from the statuses:

- **Not started** — the loop specs it next.
- **Spec written** — `specs/step-N.md` is committed; the loop implements it.
- **In Progress** — a feature was interrupted mid-implementation. Its branch
  and commits (and possibly a PR against `autonomous-develop`) are in the main
  checkout. Resume the branch where it left off; if the state is unrecoverable,
  block the card with an explanatory comment and move on.
- **Done** — the feature is already merged into `autonomous-develop`.

Because the implementer auto-commits, pushes, opens the PR and merges it, an
interruption after any of those points is harmless: the work is preserved on
GitHub.