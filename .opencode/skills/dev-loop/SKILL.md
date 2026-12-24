---
name: Dev Loop
description: Autonomous development loop — pick the next PBI from BACKLOG.md, spec it, get approval, implement, review, and repeat.
---

## Overview

This skill drives a semi-autonomous development loop. The agent works through
`BACKLOG.md` one PBI at a time, stopping for human approval at the spec gate
and after each completed item.

The agent works in an isolated **git worktree** per PBI. The user's main
checkout stays untouched.

## Rules

These are hard rules. Break none of them:

1. **Never implement an unapproved spec.** No code, no branches, no worktrees
   before the user says yes.
2. **Never skip a gate.** Each gate says STOP. You stop.
3. **Never guess.** If something is unclear, surface it as a question. Do not
   assume, do not "pick a reasonable default" silently. Say "I'm not sure about
   X — what should I do?"
4. **Acceptance criteria must be falsifiable.** "The sheet looks good" is not
   acceptable. "Running `uv run pytest` passes, the sheet renders 12 exercises
   with source labels, and it prints on 2 A4 pages" is.
5. **Do not commit or push unless the user asks.** Do not open a PR unless
   asked.
6. **Keep changes consistent with `AGENTS.md` and project rules.**

## Loop

Follow these steps in order. Gates are marked with 🛑.

### 1. Read the board

Read `BACKLOG.md`. Find the highest-priority item with `**Status:** not-started`.

- If exactly one is found: proceed to step 2.
- If none are `not-started`: report "All PBIs are done or in progress" and
  stop.
- If the status field is missing or ambiguous: ask the user to clarify.

### 2. Write the spec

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

Update the PBI in `BACKLOG.md`:
- Set `**Status:** spec-written`.
- Add `**Spec:** specs/step-N.md`.

### 🛑 3. Present for approval

**STOP. Do not write code. Do not create branches or worktrees.**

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

### 4. Set up the worktree

Once approved:
- Update the PBI status to `**Status:** approved`.
- Create a git worktree from `main` with a descriptive name (e.g.
  `pbi-4-manual`, `pbi-8-natural-language`). Use
  `tools.opencode.worktree_create`.
- The worktree is an isolated checkout. Work there, not in the main checkout.

### 5. Implement

Load the `implement-step` skill and follow it inside the worktree. Run tests
and lint. Fix issues before moving on.

### 6. Review

Load the `review-step` skill and review the changes against the spec
acceptance criteria. Fix issues found.

### 🛑 7. Present results

**STOP. Present what was done before marking anything complete.**

Show the user:
- What was implemented
- Test results (`uv run pytest` output summary)
- Lint status
- Any deviations from the spec (with reasons)
- The worktree directory for inspection

End with: **"Does this look good? Should I mark it done?"**

### 8. Mark done

After the user confirms:
- Update the PBI in `BACKLOG.md`: set `**Status:** done`.
- Update `specs/roadmap.md` to reflect the completed step.
- Update `specs/decisions.md` if any new decisions were made.

### 9. Continue?

Ask: **"PBI-X is done. Continue with the next item?"**

- If yes → go to step 1.
- If no → stop. Remind the user that the worktree still exists and can be
  inspected or removed.
