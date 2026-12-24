---
name: Dev Loop
description: Autonomous development loop — pick the next PBI from BACKLOG.md, spec it, get approval, implement, review, and repeat.
---

## Overview

This skill drives a semi-autonomous development loop. The agent works through
`BACKLOG.md` one PBI at a time, stopping for human approval at every gate.

The agent works in an isolated **git worktree** per PBI. The user's main
checkout stays untouched. The agent must always read `BACKLOG.md` and `specs/`
from the main checkout, not from inside the worktree.

## Rules

These are hard rules. Break none of them:

1. **Never implement an unapproved spec.** No code, no branches, no worktrees
   before the user says yes.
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

The main checkout is the canonical source for `BACKLOG.md`, `specs/`, and the
exercise bank (`bank/`). The worktree is a throwaway copy of the code only.

- Always read `BACKLOG.md` from the main checkout path (the original project
  directory), not from the worktree. Use the `read` tool with an absolute path.
- Always read `specs/` files from the main checkout.
- The worktree has its own empty bank. Tests that need bank data will fail.
  Either skip them, or copy the bank from the main checkout to the worktree
  before running tests (ask the user first).
- If the user edits `BACKLOG.md` while you are working, your next read will
  pick up those changes.

## Loop

Follow these steps in order. Gates are marked with 🛑.

### 1. Read the board

Read `BACKLOG.md` from the main checkout. Find the highest-priority item with
`**Status:** not-started`.

- If exactly one is found: proceed to step 2.
- If none are `not-started`: report "All PBIs are done or in progress" and
  stop.
- If the status field is missing or ambiguous: ask the user.

### 2. Check for blockers

Before writing a spec, check if the PBI can actually be started:

- Does it depend on an external input that isn't available yet (a sample file,
  a decision that hasn't been made, a credential, a URL)?
- Does it depend on another PBI that isn't done yet?

If blocked:

- Do not write a spec.
- Update the PBI status to `**Status:** blocked`.
- Add a `**Blocked by:** <reason>` line.
- Report the blocker to the user.
- Go back to step 1 to pick the next unblocked item.

If not blocked: proceed to step 3.

### 3. Write the spec

Determine the next step number N: check `specs/` in the main checkout for the
highest existing `step-N.md`, add 1.

Read these from the main checkout before writing:
- `specs/overview.md` — scope and architecture
- `specs/decisions.md` — agreed decisions and open questions
- Any existing spec that the new step depends on

Write `specs/step-N.md` in the main checkout. Every spec must include:

- **Goal:** what the step delivers, in one sentence
- **Scope:** what is in and what is explicitly out
- **Acceptance criteria:** concrete, falsifiable checks (see rule 4)
- **Open questions:** things the user must decide before implementation
- **Dependencies:** other steps or external inputs needed

Update the PBI in `BACKLOG.md` (main checkout):
- Set `**Status:** spec-written`.
- Add `**Spec:** specs/step-N.md`.

### 🛑 4. Present for approval

**STOP. Do not write code. Do not create worktrees.**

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

### 5. Set up the worktree

Once approved:
- Update the PBI status in `BACKLOG.md` (main checkout) to
  `**Status:** approved`.
- Create a git worktree from `main` with a descriptive name (e.g.
  `pbi-4-manual`, `pbi-8-natural-language`). Use
  `tools.opencode.worktree_create`.
- Move the session to the worktree directory with
  `tools.opencode.session.move`.
- Copy the bank directory from the main checkout to the worktree if tests need
  it (ask the user first: "Tests may need the exercise bank. Copy it to the
  worktree?").

### 6. Implement

Load the `implement-step` skill and follow it inside the worktree. Run tests
and lint (`uv run pytest`, `uv run ruff check`). Fix issues before moving on.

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
- The worktree directory for inspection

End with: **"Does this look good? Should I mark it done?"**

### 9. Mark done

After the user confirms:
- Update the PBI in `BACKLOG.md` (main checkout): set `**Status:** done`.
- Remove `**Blocked by:**` if present.
- Update `specs/roadmap.md` (main checkout) to reflect the completed step.
- Update `specs/decisions.md` (main checkout) if any new decisions were made.
- The worktree still exists. The user can inspect or remove it.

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
from step 1, reads the board, and finds the next `not-started` or `blocked`
PBI.

If paused mid-implementation (between steps 5 and 8), the worktree and its
changes are still there. When the user resumes, tell them what was in progress
and ask whether to continue in the same worktree or start fresh.
