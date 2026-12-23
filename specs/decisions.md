# Decisions

These override `initial_plan.md` where they differ.

## Agreed (2026-12-23)

| Topic | Decision |
|---|---|
| Name | Culegere |
| Users | Manager and teacher are both admins. Future users are not admins. |
| Access | On the computer running the app, and from another on the same network. Each admin has a login. |
| Platforms | Must work on Windows (target), macOS (development) and Linux. |
| Display | Imported exercises are shown as images. AI transcribes them to text and LaTeX for search and reuse. Typed and AI-made exercises are rendered from LaTeX. |
| Errors | No review at import. Mistakes are fixed in the bank when an exercise is used. |
| Answers | Optional. Most exams have no answer key. |
| Scans | Imported at step 4 with AI. Step 1 handles digital exams only. |
| Google Forms | Stays in scope as step 3. Quizzes belong to the admin's Google account. |
| AI double-checking of answers | Future improvement. |
| Student data | None stored. Future improvement. |
| Samples | Kept out of Git. |
| Agent tooling | Works with both OpenCode and Claude Code. |

## Proposed, not yet confirmed

- Each sheet exercise offers admins "Edit in bank" and "Re-crop".
- A paper is paired with a separate answer key by year and session.
- Parts a) and b) of a problem stay together as one exercise.
- Grade means the grade where the topic is taught.
- Saved sheets keep their own copy of each exercise, with an option to refresh.
- Merged duplicates keep all their sources.
- Re-imports never overwrite manual edits.
- Backups cover the database, images and originals, with a copy off the computer.

## Open questions

| Question | Needed by |
|---|---|
| Images in Google Forms: they were set aside at one point. Include them in step 3? | Step 0 |
| May manuals and other books be sent to an AI provider? | Step 4 |
| Which AI provider, and what monthly budget? | Step 4 |
| List of areas and topics, drafted with the teacher | Step 4 |
| A sample manual chapter | Step 5 |
| Address of Sorin Borodi's page | Step 6 |
| Right to share exercises from manuals with invited teachers | Step 9 |
