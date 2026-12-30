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
- **Do not hard-wrap the body.** Put each paragraph and each checklist bullet on
  a single unwrapped line. Every newline in an issue body shows up as a line
  break on GitHub, so wrapping prose at ~80 columns breaks sentences mid-line.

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
   change."** Never call `issue_write` before a clear approval.
4. On approval, create the issue and put it on the board with the **GitHub MCP
   server** tools (do not call `gh`):

   ```js
   issue_write({
     method: "create",
     owner: "prelipceancristian",
     repo: "Culegere",
     title: "<title>",
     labels: ["pbi"], // ["idea"] for an idea
     body: "<body>"
   })
   ```

   Take the issue number/URL from the result, then add it to project 3:

   ```js
   projects_write({
     method: "add_project_item",
     owner: "prelipceancristian",
     project_number: 3,
     item_type: "issue",
     item_owner: "prelipceancristian",
     item_repo: "Culegere",
     issue_number: <issue-number>
   })
   ```

   Set the board column (`Not started` for a PBI, `Icebox` for an idea) and,
   for a PBI, the priority:

   ```js
   projects_write({
     method: "update_project_item",
     owner: "prelipceancristian",
     project_number: 3,
     issue_number: <issue-number>,
     item_owner: "prelipceancristian",
     item_repo: "Culegere",
     updated_field: { name: "Status", value: "Not started" }
   })

   projects_write({
     method: "update_project_item",
     owner: "prelipceancristian",
     project_number: 3,
     issue_number: <issue-number>,
     item_owner: "prelipceancristian",
     item_repo: "Culegere",
     updated_field: { name: "Priority", value: "High" }
   })
   ```

   Use `Icebox` for an idea and omit the priority update for ideas. The `{ name,
   value }` form accepts option names. If a field name fails, inspect field
   definitions with `projects_list` and `method: "list_project_fields"`.

5. Report the created issue URL, label, board column and priority. Then stop.
   Do not start a spec, branch or implementation unless the user asks.

## Refining an existing issue

If the user asks to improve an existing issue, draft the revised title and/or
body, show it, wait for approval, then update it with `issue_write` (`method:
"update"`, `owner: "prelipceancristian"`, `repo: "Culegere"`, `issue_number:
<number>`, plus the revised `title` and/or `body`) if asked. Do not change its
board column or priority unless asked.
