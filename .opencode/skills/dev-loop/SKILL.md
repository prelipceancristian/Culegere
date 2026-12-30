---
name: Dev Loop
description: Backlog orchestrator — delegate each PBI's spec and implementation/review to fresh subagent sessions, keep a single approval gate (the spec), and auto-open a PR when review passes.
---

## Overview

This skill runs a **backlog orchestrator**. The top-level agent stays lean: it
reads the board, picks the next card, and for each card delegates the
context-heavy work — writing the spec, then implementing and reviewing — to a
**fresh subagent session**. Feature detail never accumulates in the
orchestrator's context; each feature runs head-down in its own clean context.

There is **one human gate**: the spec, presented for approval before any code.
Once approved, implementation, review, commit, push and the opening of a PR run
on their own. The loop then moves to the next card without asking.

The backlog is a GitHub Project board, **Culegere Backlog** (project number 3),
with one issue per PBI or icebox idea. The board is the single source of truth;
`BACKLOG.md` is just a pointer file. The board column is the status, the
`Priority` field is the importance, and the feature description lives in the
issue body — which the user can refine at any time, with no conflicts against
the agent's work.

The agent works on a **feature branch in the main checkout** per PBI. Do not
use git worktrees: ignored local assets (`samples/`, `bank/`, `secrets/`) are
not copied into them, so each worktree would need samples and manuals
re-imported and the OpenRouter API key added again to test AI features.

## Rules

1. **One gate: spec approval.** Never write code or create a branch before the
   user approves the spec.
2. **Delegate per feature.** Spec-writing and implementation/review happen in a
   fresh subagent session. Do not do that heavy work in the orchestrator's own
   context.
3. **One feature at a time.** Wait for the current feature's subagent to finish
   before starting the next. Never run two features in parallel — they share
   the same checkout and would fight over branches and the working tree.
4. **Never guess.** If something is genuinely unresolved and changes the
   outcome, surface it instead of silently picking a default. The implementer
   reports blockers rather than halting for trivia; the orchestrator asks the
   user only for real decisions.
5. **Acceptance criteria must be falsifiable.** "The sheet looks good" is not
   acceptable. "Running `uv run pytest` passes, the sheet renders 12 exercises
   with source labels, and it prints on 2 A4 pages" is.
6. **Auto-ship after review.** Once a feature passes its review, commit on its
   branch, push, and open a PR automatically. This overrides the `AGENTS.md`
   default of "never push unless asked" *for this loop only*.
7. **Keep changes consistent with `AGENTS.md` and project rules.**

## Models

Subagent model roles are **hard-coded in custom agent files**, not in text, so a
subagent cannot silently fall back to the wrong model:

- **Spec writer** — the stronger model. Spawn with the `subagent` tool,
  `agent: "spec-writer"` (`.opencode/agents/spec-writer.md` binds
  `model: openrouter/~deepseek/deepseek-pro-latest`).
- **Implementer** (and any other subagent) — the faster/cheaper model. Spawn
  with `agent: "implementer"` (`.opencode/agents/implementer.md` binds
  `model: openrouter/~deepseek/deepseek-flash-latest`).

Do **not** pass the subagent `model` argument when spawning these agents; the
model is fixed in the agent definition. If an agent ID is unavailable, pass the
fallback model explicitly — `openrouter/~deepseek/deepseek-pro-latest` (spec
writer) or `openrouter/~deepseek/deepseek-flash-latest` (implementer) — and
never leave it unset, which would inherit the orchestrator's own model.

## The main checkout

All work happens in the main checkout (the original project directory). It
holds `specs/` and the ignored local assets: samples and manuals (`samples/`),
the exercise bank (`bank/`) and secrets such as `secrets/openrouter_api_key.txt`.

- Never create git worktrees; stay in the main checkout and switch branches
  there instead.
- Keep ignored assets in place. They must never be committed (see `.gitignore`
  and the rules in `AGENTS.md`).
- Before delegating a feature's implementation, the orchestrator makes sure the
  checkout is on `main` and clean (`git status`). After a feature completes it
  returns to `main` for a clean start on the next one.
- Re-read the board before each pick and after the user edits any issue, so you
  always work from the latest status, priority and description.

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

Each item gives `id` (the item id), `content.number` (the GitHub issue number),
`content.title`, `content.labels`, and `fields` with the Status/Priority values.
If `pageInfo.hasNextPage` is true, paginate with `after: pageInfo.nextCursor`
and the same arguments. Read a card's full body/comments with `issue_read`
(`method: "get"` or `"get_comments"`).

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

## Loop

Run these steps in order. 🛑 marks the single gate. Spawn subagents with the
`subagent` tool, using the agents and prompt templates in "Delegation prompts"
(see "Models" for the agent/model mapping). The orchestrator keeps doing steps
1–6 until there is nothing left to do or the user says stop.

### 1. Read the board

Read the board with `projects_list` above. Pick the single next card to work, in
this order (first match wins):

1. If a card is in **In Progress**: implementation was interrupted. Tell the
   user what was in progress and ask whether to resume the same branch or start
   fresh. (This is a real decision — stop.)
2. Else if a card is in **Approved**: go straight to step 5 (implement).
3. Else if a card is in **Spec written**: go to step 4 to present its spec for
   approval (read the spec from the `specs/` path noted in the issue, e.g.
   `specs/step-N.md`).
4. Else the highest-priority **Not started** card: `High` > `Medium` > `Low`,
   breaking ties by board order (top first). Go to step 2.
5. If none of the above: report what is left ("everything is done, blocked or
   an icebox idea") and stop.

Ignore **Done** and **Icebox** cards. Skip **Blocked** cards (already
escalated to the user). If a status is missing or ambiguous, ask the user.

### 2. Check for blockers

Before writing a spec, check if the card can actually be started:

- Does it depend on an external input that isn't available yet (a sample file,
  a decision that hasn't been made, a credential, a URL)?
- Does it depend on another card that isn't done yet?

If blocked:

- Do not write a spec.
- Move the card to **Blocked**.
- Add a comment: "Blocked by: <reason>".
- Report the blocker to the user.
- Go back to step 1 to pick the next unblocked card.

If not blocked: proceed to step 3.

### 3. Write the spec (delegate)

Determine the next step number N: check `specs/` for the highest existing
`step-N.md`, add 1.

Spawn a **spec-writer subagent** (`agent: "spec-writer"`, template below) with
the absolute repo path, the PBI title, the issue body and the step number N. It reads
`specs/overview.md`, `specs/decisions.md` and any existing spec the new step
depends on, then writes `specs/step-N.md`. It returns a short summary.

Update the card:
- Move it to **Spec written**.
- Add a comment: "Spec written: `specs/step-N.md`".

### 🛑 4. Present for approval

**STOP. Do not write code. Do not create branches.**

Present the spec to the user, from the subagent's summary. Include:
- A short summary of the goal
- The acceptance criteria
- Any open questions that need answers
- Any risks or tradeoffs worth discussing

End with an explicit prompt: **"Does this spec look right? Approve it, or tell
me what to change."**

Wait for the user to say "approved", "looks good", "go ahead", or similar. If
the user requests changes, revise the spec (small edits directly, or re-delegate
for larger rewrites) and present again. Do not proceed until you have clear
approval.

### 5. Approve and implement (delegate)

Once approved:
- Move the card to **Approved**.
- Make sure the checkout is on `main` and clean (`git status`). If the working
  tree is dirty, ask the user what to do before switching branches.
- Move the card to **In Progress**.
- Spawn the **implementer subagent** (`agent: "implementer"`, template below)
  with the absolute repo
  path, the spec path, and a feature-branch name. It creates the branch,
  implements (`implement-step` skill where available), runs tests and lint,
  reviews against the acceptance criteria (`review-step` skill or the
  `reviewer` agent), fixes issues, updates `specs/roadmap.md` and
  `specs/decisions.md`, then commits, pushes and opens a PR with the GitHub MCP
  `create_pull_request` tool — all on its own.
- On success (subagent returns a PR URL): move the card to **Done**, add a
  comment with the PR URL, and `git checkout main`.
- On a blocker (subagent returns a clear blocker): move the card to **Blocked**,
  add a comment "Blocked by: <reason>", report to the user, and go back to
  step 1.

### 6. Continue

Report a one-line summary to the user ("PBI-X done — PR #N", or "PBI-X
implemented, PR opened: <url>"). Then go back to step 1 automatically.

**Do not ask whether to continue.** The loop only stops when it runs out of
work, hits a blocker with no other card to take, or the user says stop.

## Delegation prompts

Use these templates to spawn subagents with the `subagent` tool. Spawn the spec
writer with `agent: "spec-writer"` and the implementer with `agent:
"implementer"`; their models are bound in `.opencode/agents/*.md` (see
"Models"), so do **not** pass a `model` argument. Subagents run in the main
checkout (the current working directory). Wait for each subagent's final result
before proceeding.

### Spec writer (agent `spec-writer`)

    You are writing a spec in the "Culegere" project.

    Repo (absolute path): <REPO>

    Read `specs/overview.md`, `specs/decisions.md` and any existing spec the new
    step depends on before writing.

    Write `specs/step-<N>.md` for this back-log item:
      Title: <TITLE>
      Description: <ISSUE BODY>

    The spec must include:
    - Goal: what the step delivers, in one sentence
    - Scope: what is in and what is explicitly out
    - Acceptance criteria: concrete, falsifiable checks
    - Open questions: things the user must decide before implementation
    - Dependencies: other steps or external inputs needed

    Keep code, comments and specs in English; interface text in Romanian with
    correct diacritics. Match the style of the existing specs.

    Return a short summary: the goal, the acceptance criteria, any open
    questions, and any risks or tradeoffs. Do not move board cards, create
    branches, or write code.

### Implementer (agent `implementer`)

    You are implementing an approved spec in the "Culegere" project.

    Repo (absolute path): <REPO>
    Approved spec: `specs/step-<N>.md` — read it first.

    Stay in the main checkout; never create a git worktree. Work in this order:

    1. Ensure the checkout is on `main` and clean before branching.
    2. Create and check out a feature branch from `main` with a short
       descriptive name, e.g. `<BRANCH>`.
    3. Implement the spec. Follow the `implement-step` skill if it is available
       to you.
    4. Run `uv run pytest` and `uv run ruff check`; fix everything until green.
    5. Review the changes against the spec's acceptance criteria (follow the
       `review-step` skill, or the `reviewer` agent if available); fix what you
       find.
    6. Update `specs/roadmap.md` and `specs/decisions.md` if the step changes
       them.
    7. Commit everything on the feature branch, push it, and open a PR against
       `main` with the GitHub MCP `create_pull_request` tool (clear title and a
       summary of what changed and how it was tested). Do not call `gh`.

    If something genuinely blocks a correct result or a decision is missing,
    stop there and report it clearly rather than guessing.

    Return: the PR URL, the test and lint summary, any deviations from the spec
    with reasons, or a clear blocker. Do not move board cards; the orchestrator
    does that.

## Pause and resume

The orchestrator can be stopped at any time ("stop" or "pause"). State lives on
the board and in git, so a resume starts at step 1 and finds the next action
from the statuses:

- **Not started / Spec written / Approved** — the loop picks up at the matching
  step.
- **In Progress** — a feature was interrupted mid-implementation. Its branch and
  commits (and possibly a PR, if the subagent got that far) are in the main
  checkout. Tell the user what was in progress and ask whether to resume the
  branch or start over.
- **Done** — the card already has its PR open.

Because the implementation subagent auto-commits and opens a PR, an interruption
after that point is harmless: the work is already preserved on the branch and
the PR.