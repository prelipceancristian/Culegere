---
name: Dev Loop
description: Autonomous development loop — pick the next PBI from BACKLOG.md, spec it, get approval, implement, review, and repeat.
---

## Overview

This skill drives a semi-autonomous development loop. The agent works through
`BACKLOG.md` one PBI at a time, stopping only for human approval at the spec
gate and after each completed item.

## Loop

Follow these steps in order. Do not skip gates.

### 1. Read the board

Read `BACKLOG.md`. Find the highest-priority item with `**Status:** not-started`.
If none are `not-started`, report that and stop.

### 2. Write the spec

Determine the next step number N (check `specs/` for the highest existing
`step-N.md`, add 1). Write `specs/step-N.md` following the project's spec
conventions:

- Reference relevant decisions from `specs/decisions.md`.
- Note open questions, dependencies, and acceptance criteria.
- Keep it focused on one PBI.

Update the PBI in `BACKLOG.md`:
- Set `**Status:** spec-written`.
- Add `**Spec:** specs/step-N.md`.

### 3. Present for approval

Present the spec summary to the user. Do not proceed until the user explicitly
approves it. If the user requests changes, revise the spec and ask again.

### 4. Implement

Once approved:

- Update the PBI status to `**Status:** approved`.
- Create a feature branch from `main` with a short descriptive name.
- Load the `implement-step` skill and follow it.
- Write tests, run them, lint, and fix issues.

### 5. Review

Load the `review-step` skill and review the changes against the spec. Fix any
issues found.

### 6. Mark done

- Update the PBI in `BACKLOG.md`: set `**Status:** done`.
- Update `specs/roadmap.md` to reflect the completed step.
- Update `specs/decisions.md` if any new decisions were made.

### 7. Continue?

Ask the user: "PBI-X is done. Continue with the next item?"

If yes → go to step 1.
If no → stop.

## Rules

- Never implement an unapproved spec.
- Never skip the approval gate.
- Ask the user whenever a decision in `specs/decisions.md` is marked as an open
  question and the answer matters for the current step.
- Keep changes consistent with `AGENTS.md` and the project rules.
- Do not commit or push unless the user asks. Do not open a PR unless asked.
