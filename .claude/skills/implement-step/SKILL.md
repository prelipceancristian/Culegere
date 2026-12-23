---
name: implement-step
description: Implement an approved step spec from specs/step-N.md, with tests. Use when the user asks to implement or continue a build step.
---

# Implement a step

1. Read `AGENTS.md`, `specs/decisions.md`, `specs/roadmap.md` and the spec for
   the step. If no step number was given, take the first unfinished step in the
   roadmap.
2. Check the spec's status line. If it is not `Approved`, stop and ask the user
   to approve it.
3. List the tasks, then implement them one at a time with tests.
4. Run `uv run pytest`, `uv run ruff check` and `uv run ruff format --check`.
5. Check every acceptance criterion in the spec and report which pass, which
   fail and which could not be checked.
6. If the spec turns out to be wrong or incomplete, say so and ask before
   changing scope.
7. Update the roadmap status. Record new decisions in `specs/decisions.md`.

Do not commit unless the user asks.
