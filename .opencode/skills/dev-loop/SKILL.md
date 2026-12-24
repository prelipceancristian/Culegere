---
name: Dev Loop
description: Autonomous development loop — pick the next PBI from the GitHub Project board, spec it, get approval, implement, review, and repeat.
---

## Overview

This skill drives a semi-autonomous development loop. The agent works through
the backlog one PBI at a time, stopping for human approval at every gate.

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

These are hard rules. Break none of them:

1. **Never implement an unapproved spec.** No code, no branches before the
   user says yes.
2. **Never skip a gate.** Every gate says STOP. You stop and wait.
3. **Never guess.** If something is unclear, surface it as a question. Do not
   assume, do not "pick a reasonable default" silently. Say "I'm not sure about
   X — what should I do?"
4. **Acceptance criteria must be falsifiable.** "The sheet looks good" is not
   acceptable. "Running `uv run pytest` passes, the sheet renders 12 exercises
   with source labels, and it prints on 2 A4 pages" is.
5. **Do not commit or push unless the user asks.** Do not open a PR unless
   asked.
6. **Keep changes consistent with `AGENTS.md` and project rules.**

## The main checkout

All work happens in the main checkout (the original project directory). It
holds `specs/` and the ignored local assets: samples and manuals (`samples/`),
the exercise bank (`bank/`) and secrets such as `secrets/openrouter_api_key.txt`.

- Never create git worktrees; stay in the main checkout and switch branches
  there instead.
- Keep ignored assets in place. They must never be committed (see `.gitignore`
  and the rules in `AGENTS.md`).
- Before creating a new branch, check `git status`. If there are uncommitted
  changes, ask the user what to do before switching branches.
- Re-read the board before each pick and after the user edits any issue, so you
  always work from the latest status, priority and description.

## Board reference

The board is read and moved with `gh` (already authenticated), always with
`--owner prelipceancristian`.

List every card:

    gh project item-list 3 --owner prelipceancristian --format json

Each item gives `title`, `status`, `priority`, `id` (the item id) and
`content.number` (the GitHub issue number) plus `content.body` (the feature
description). Read a card's full text and comments with:

    gh issue view <issue-number>

Move a card to another status column:

    gh project item-edit --id <item-id> \
      --project-id PVT_kwHOAjkOMs4BxCaB \
      --field-id PVTSSF_lAHOAjkOMs4BxCaBzhu8RM8 \
      --single-select-option-id <option-id>

Status column → option id:

| Column       | option id  |
| ------------ | ---------- |
| Not started  | f75ad846   |
| Spec written | 37ac9d2f   |
| Approved     | db63349e   |
| In Progress  | 47fc9ee4   |
| Done         | 98236657   |
| Blocked      | e11c716d   |
| Icebox       | b211329e   |

To set or change priority, use the Priority field id
`PVTSSF_lAHOAjkOMs4BxCaBzhu8RQs` with option `High` cd68a100, `Medium`
96ee732e, `Low` 2f0aa621.

If any of the ids above fail, re-read them with:

    gh project list --owner prelipceancristian --format json        # project id (pick number 3)
    gh project field-list 3 --owner prelipceancristian --format json   # field + option ids

Leave a note on a card without rewriting its description:

    gh issue comment <issue-number> --body "..."

## Loop

Follow these steps in order. Gates are marked with 🛑.

### 1. Read the board

Run the list command above. Pick the single next card to work, in this order
(first match wins):

1. If a card is in **Approved**: go straight to step 5 (implement).
2. Else if a card is in **Spec written**: go to step 4 to present its spec for
   approval (read the spec from the `specs/` path noted in the issue, e.g.
   `specs/step-N.md`).
3. Else the highest-priority **Not started** card: `High` > `Medium` > `Low`,
   breaking ties by board order (top first). Go to step 2.
4. If none of the above: report what is left ("everything is done, blocked or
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

### 3. Write the spec

Determine the next step number N: check `specs/` for the highest existing
`step-N.md`, add 1.

Read these before writing:
- `specs/overview.md` — scope and architecture
- `specs/decisions.md` — agreed decisions and open questions
- Any existing spec that the new step depends on

Write `specs/step-N.md`. Every spec must include:

- **Goal:** what the step delivers, in one sentence
- **Scope:** what is in and what is explicitly out
- **Acceptance criteria:** concrete, falsifiable checks (see rule 4)
- **Open questions:** things the user must decide before implementation
- **Dependencies:** other steps or external inputs needed

Update the card:
- Move it to **Spec written**.
- Add a comment: "Spec written: `specs/step-N.md`".

### 🛑 4. Present for approval

**STOP. Do not write code. Do not create branches.**

Present the spec to the user. Include:
- A short summary of the goal
- The acceptance criteria
- Any open questions that need answers
- Any risks or tradeoffs worth discussing

End with an explicit prompt: **"Does this spec look right? Approve it, or tell
me what to change."**

Wait for the user to say "approved", "looks good", "go ahead", or similar. If
the user requests changes, revise the spec and present again. Do not proceed
until you have clear approval.

### 5. Set up the branch

Once approved:
- Move the card to **Approved**.
- Check `git status`; if the working tree is dirty, ask the user what to do
  before switching branches.
- From `main`, create and check out a feature branch with a descriptive name
  (e.g. `pbi-4-manual`, `pbi-8-natural-language`). Stay in the main checkout so
  `samples/`, `bank/` and `secrets/` remain available for tests and AI
  commands. Do not create a worktree.

### 6. Implement

Move the card to **In Progress**, then load the `implement-step` skill and
follow it on the feature branch in the main checkout. Run tests and lint
(`uv run pytest`, `uv run ruff check`). Fix issues before moving on.

### 7. Review

Load the `review-step` skill and review the changes against the spec
acceptance criteria. Fix issues found.

### 🛑 8. Present results

**STOP. Present what was done before marking anything complete.**

Show the user:
- What was implemented
- Test results (`uv run pytest` output summary)
- Lint status
- Any deviations from the spec (with reasons)
- The feature branch name and `git status` / `git diff` summary for inspection

End with: **"Does this look good? Should I mark it done?"**

### 9. Mark done

After the user confirms:
- Move the card to **Done**.
- If it had a "Blocked by" comment, note in a comment that the blocker is
  resolved.
- Update `specs/roadmap.md` to reflect the completed step.
- Update `specs/decisions.md` if any new decisions were made.
- The branch and its changes remain in the main checkout for inspection. Do
  not commit, push, or open a PR unless the user asks.

### 🛑 10. Continue?

**STOP. Wait for the user's answer.**

Ask: **"PBI-X is done. Continue with the next item, or stop here?"**

- If the user says continue → go to step 1.
- If the user says stop → stop.
- If the user says pause → stop. The user can resume later by loading this
  skill again; the loop picks up from step 1.

## Pause and resume

The loop can be paused at any time. The user says "stop" or "pause", and the
agent stops. There is no special state to save — on resume, the agent starts
from step 1, reads the board, and finds the next action. Cards keep their
status in the board, so a paused item is where the agent left it.

If paused mid-implementation (between steps 5 and 8), the card is in
**In Progress** and the feature branch and its changes are still in the main
checkout. When the user resumes, tell them what was in progress and ask whether
to continue on the same branch or start fresh.
