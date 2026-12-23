---
name: review-step
description: Review changes against the step spec and project rules, without editing files. Use after implementing a step or before committing.
---

# Review a step

Do not edit any file.

1. Read `AGENTS.md`, `specs/decisions.md` and the spec for the step.
2. Look at the changes (`git status`, `git diff`, and untracked files).
3. Run `uv run pytest` and `uv run ruff check`.
4. Check:
   - each acceptance criterion in the spec
   - the rules in `AGENTS.md`, especially core/web separation, portability
     across Windows, macOS and Linux, and permission checks in the core
   - that no samples, bank data or secrets would be committed
   - correctness, including missing answers and Romanian diacritics
5. Report findings by severity, with `file:line` references. Say plainly what
   could not be verified. If there are no findings, say so.
