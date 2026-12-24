---
name: write-issue
description: Draft and create a short, clear, actionable issue on the Culegere Backlog GitHub Project board. Use when the user wants to add an idea or feature to the backlog.
---

# Write an issue

Turn a rough idea into a short backlog issue on the **Culegere Backlog** board
(project 3, repository `prelipceancristian/Culegere`). The issue is a backlog
entry, not a spec: keep it small, concrete and easy to act on later.

Do not write code, edit existing issues, create a spec or open a branch unless
the user asks.

## Conventions

- **PBI** (a feature to build): label `pbi`, title is a short plain outcome
  with no `PBI` or number prefix, board column `Not started`, priority `High`,
  `Medium` or `Low`. Never put the word `PBI` in an issue title; `PBI-N`
  prefixes on existing issues are legacy from the old file-based backlog.
- **Idea** (an icebox thought): label `idea`, title starts with `Idea: `, board
  column `Icebox`, no priority.
- One issue per PBI or idea. The body holds the description; the board column
  is the status.

## Flow

1. Read `AGENTS.md` quickly if you need project context. Ask only for what is
   missing: the problem or desired outcome, PBI or idea, and priority for a
   PBI. Ask one short question at a time and reuse the user's words. If the
   user already gave enough, skip straight to the draft.
2. Draft the issue, keeping the body to about 10 lines / 100 words:

   ```markdown
   **Problem / goal**
   One or two sentences about the user-visible problem or outcome.

   **Done when**
   - [ ] Concrete, verifiable result
   - [ ] Concrete, verifiable result

   **Open question:** ... (optional)
   **Depends on:** ... (optional)
   ```

   Use 2–4 verifiable `Done when` bullets. No implementation plan, file list,
   architecture or design details — those belong later when the issue is
   picked up.
3. Show the complete draft: title, label, board column, priority (PBI only) and
   body. Stop and ask: **"Does this look right? Approve it, or tell me what to
   change."** Never call `gh issue create` before a clear approval.
4. On approval, create the issue and put it on the board:

   ```sh
   gh issue create --repo prelipceancristian/Culegere \
     --title "<title>" \
     --label pbi \
     --body "<body>"
   ```

   Use `--label idea` for an idea. Take the issue URL from the output, then add
   it to project 3 and record its item id:

   ```sh
   gh project item-add 3 --owner prelipceancristian \
     --url "<issue-url>" --format json
   ```

   Set the board column (`Not started` for a PBI, `Icebox` for an idea) and,
   for a PBI, the priority:

   ```sh
   # status (Not started f75ad846, Icebox b211329e, ...)
   gh project item-edit --id <item-id> \
     --project-id PVT_kwHOAjkOMs4BxCaB \
     --field-id PVTSSF_lAHOAjkOMs4BxCaBzhu8RM8 \
     --single-select-option-id <status-option-id>

   # priority (High cd68a100, Medium 96ee732e, Low 2f0aa621)
   gh project item-edit --id <item-id> \
     --project-id PVT_kwHOAjkOMs4BxCaB \
     --field-id PVTSSF_lAHOAjkOMs4BxCaBzhu8RQs \
     --single-select-option-id <priority-option-id>
   ```

   If any id above fails, re-read them:

   ```sh
   gh project list --owner prelipceancristian --format json          # project 3 id
   gh project field-list 3 --owner prelipceancristian --format json  # field + option ids
   ```

5. Report the created issue URL, label, board column and priority. Then stop.
   Do not start a spec, branch or implementation unless the user asks.

## Refining an existing issue

If the user asks to improve an existing issue, draft the revised title and/or
body, show it, wait for approval, then update it with `gh issue edit <number>`
if asked. Do not change its board column or priority unless asked.
