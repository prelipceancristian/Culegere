# Culegere

Turns Romanian maths PDFs into a tagged exercise bank, then builds worksheets and
Google Forms quizzes from it. In early development; see `specs/roadmap.md`.

## Setup

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then:

```
uv sync
uv run pytest
```

uv installs the right Python version itself.

## Sample files

PDFs in `samples/` are not stored in Git. Copy them by hand to other computers.

## Working with an agent

`AGENTS.md` holds the project rules, for both OpenCode and Claude Code
(`CLAUDE.md` imports it). Skills are in `.claude/skills/`:

- `implement-step`: build an approved spec
- `review-step`: check the changes against it
