# Decisions

These override `initial_plan.md` where they differ.

## Agreed (2026-12-23)

| Topic | Decision |
|---|---|
| Name | Culegere |
| Users | Manager and teacher are both admins. Future users are not admins. |
| Access | On the computer running the app, and from another on the same network. Each admin has a login. |
| Platforms | Must work on Windows (target), macOS (development) and Linux. |
| Display | Hybrid: imported exercises keep the cropped image as the canonical display/fallback. AI adds transcription (text/LaTeX) and classification for search, reuse and editing. Typed and AI-made exercises are rendered from LaTeX. |
| Errors | No review at import. Mistakes are fixed in the bank when an exercise is used. |
| Answers | Optional. Most exams have no answer key. |
| Scans | Imported at step 3 with AI. Step 1 handles digital exams only. |
| Google Forms | Stays in scope as step 5. Quizzes belong to the admin's Google account. |
| AI double-checking of answers | Future improvement. |
| Student data | None stored. Future improvement. |
| Samples | Kept out of Git. |
| Agent tooling | Works with both OpenCode and Claude Code. |
| Multi-part problems | Parts a) and b) of a problem stay together as one exercise. |
| Sheets | Saved sheets keep their own copy of each exercise. They are standalone snapshots, not live references — later bank edits do not change existing sheets. |
| Re-imports | Never overwrite manual edits. An `edited_by_user` flag protects hand-corrected exercises. |
| Re-import orphans | An exercise absent from a re-split is kept, never auto-deleted. |
| Users scope (Step 1) | No user table, password handling or login in Step 1; permission checks use a role only. Users arrive in Step 2. |
| Feedback demo | After Step 1, a tiny read-only browse demo collects teacher feedback before the Step 2 spec is written. |
| Grade | Means the grade where the topic is taught in the Romanian curriculum (5–8), not the difficulty. Optional: an exam or exercise is not bound to one grade. |
| Areas | An exercise can belong to more than one area. Broad areas are called "unități" in the interface. |
| Taxonomy | Units (broad areas) contain topics in a hierarchy. Topics are the main selection criterion, especially for personalized worksheets. One exercise can have several topics. The initial unit/topic list is based on the Programa școlară pentru disciplina Matematică (2017); draft in `specs/taxonomy.json`, pending teacher feedback. |
| EN sheets | Only exams from 2021 onwards are grouped by subject and exercise number. The format changed that year. Older exercises are still used in personalised sheets. |
| Subject III answers | An image of the answer key is acceptable. AI transcription can replace it later. |
| AI enrichment | Step 1 core stays independent of AI. AI transcription/classification is a reusable enrichment module used in Step 3, run over new or existing exercises without overwriting manual edits. |
| AI provider/model | OpenRouter, `anthropic/claude-haiku-5.5` for now (approved after Step 0 trials). |
| AI enrichment grouping | One exercise per AI request; grouping/batching is skipped. |
| Manual ingestion | Manuals (Step 4) may need AI for splitting/segmentation because their layout differs from exams; this is a separate ingestion concern. |
| Later upload workflow | The Step 3 enrichment module can later be connected to the upload pipeline so uploaded documents produce ready-to-use tagged exercises. |

## Proposed, not yet confirmed

- Each sheet exercise offers admins "Edit in bank" and "Re-crop".
- A paper is paired with a separate answer key by year and session.
- Backups cover the database, images and originals, with a copy off the computer.

## Deferred (nice to have, not a priority now)

- Merged duplicates and keeping all their sources.

## Open questions

| Question | Needed by |
|---|---|
| Images in Google Forms: they were set aside at one point. Include them in step 5? | Step 5 |
| May manuals and other books be sent to an AI provider? | Step 3 |
| Monthly budget for AI enrichment (provider decided: OpenRouter, Haiku 5.5) | Step 3 |
| Teacher review of `specs/taxonomy.json` (unități and topics from Programa școlară) | Step 3 |
| A sample manual chapter | Step 4 |
| Address of Sorin Borodi's page | Step 6 |
| Right to share exercises from manuals with invited teachers | Step 9 |
