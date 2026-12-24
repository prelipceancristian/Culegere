---
name: Dev Loop
description: Autonomous development loop — pick the next PBI from BACKLOG.md, spec it, get approval, implement, review, and repeat.
---

## Overview

This skill drives a semi-autonomous development loop. The agent works through
`BACKLOG.md` one PBI at a time, stopping for human approval at every gate.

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
holds `BACKLOG.md`, `specs/`, and the ignored local assets: samples and
manuals (`samples/`), the exercise bank (`bank/`) and secrets such as
`secrets/openrouter_api_key.txt`.

- Never create git worktrees; stay in the main checkout and switch branches
  there instead.
- Keep ignored assets in place. They must never be committed (see `.gitignore`
  and the rules in `AGENTS.md`).
- Before creating a new branch, check `git status`. If there are uncommitted
  changes, ask the user what to do before switching branches.
- If the user edits `BACKLOG.md` while you are working, your next read will
  pick up those changes.

## Loop

Follow these steps in order. Gates are marked with 🛑.

### 1. Read the board

Read `BACKLOG.md`. Find the highest-priority item with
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
- Update the PBI status in `BACKLOG.md` to `**Status:** approved`.
- Check `git status`; if the working tree is dirty, ask the user what to do
  before switching branches.
- From `main`, create and check out a feature branch with a descriptive name
  (e.g. `pbi-4-manual`, `pbi-8-natural-language`). Stay in the main checkout so
  `samples/`, `bank/` and `secrets/` remain available for tests and AI
  commands. Do not create a worktree.

### 6. Implement

Load the `implement-step` skill and follow it on the feature branch in the
main checkout. Run tests and lint (`uv run pytest`, `uv run ruff check`). Fix
issues before moving on.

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
- Update the PBI in `BACKLOG.md`: set `**Status:** done`.
- Remove `**Blocked by:**` if present.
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
from step 1, reads the board, and finds the next `not-started` or `blocked`
PBI.

If paused mid-implementation (between steps 5 and 8), the feature branch and
its changes are still in the main checkout. When the user resumes, tell them
what was in progress and ask whether to continue on the same branch or start
fresh.
