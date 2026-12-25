---
type: Document
description: Candidate beta gaps observed on 17 December 2026
status: done
---

# Candidate Beta — Codebase Gap Analysis

**Compared with the candidate-beta specification · Snapshot: 17 December 2026**

## Summary

The current system contains useful foundations, but does not support the candidate beta end to end. The principal release blockers are incompatible interview protocols, no verified candidate-owned report API, and a mismatch between the report data the interview service writes and the document practice expects. The checked-out interview service also has a local startup import issue tied to staged deletions.

The existing functional specification describes employer-led screening as its primary use case. This analysis compares current implementation against the agreed candidate-preparation beta. It does not imply removal of employer behavior or authorization to change its contracts.

## Major gaps

### 1. Interview protocol mismatch

The frontend opens a user-specific WebSocket, sends `start_config`, `user_message` and `voice_chunk`, and expects `interview_started`, `agent_message` and `report_ready`. The backend exposes `/api/v1/interview/ws`, requires a versioned `hello` using an attempt token, then accepts `candidate_message` with a turn ID. It emits `ready`, transcript events, streamed interviewer messages and `session_completed`. The backend protocol validator accepted `hello` and rejected the three frontend message shapes. Enabling the backend employer-demo flag does not reconcile these path and message differences.

### 2. Candidate report/history API

The frontend requests candidate session lists, reports and transcripts under `/api/v1/interview/sessions`. The inspected interview router mounts the WebSocket route. Report endpoints found are internal, protected by a service token and keyed by assessment attempt. Candidate-facing ownership-checked session/report retrieval was not found in reviewed routes or gateway configuration.

### 3. Report-to-practice handoff

Practice looks for completed `interview_sessions` documents with an embedded report. The interview assessment repository writes standalone assessment records keyed by attempt ID. No matching writer or projection into the document practice reads was found in the repository search. Interview-derived practice therefore has no demonstrated compatible input path. Separately, the frontend report's auto-plan poll selects the first ready interview plan without matching the current session ID, so it may show an older session's plan.

### 4. Local startup issue

`interview-service/src/main.py` imports `src.app.lifespan`. The current Git index stages deletions of `src/app/lifespan.py` and `src/app/container.py`. Import discovery in the service environment returned no `src.app` module. This is specific to the local worktree state. No deleted files were restored and no full service startup was attempted.

## Requirement-by-requirement status

Statuses are relative to the agreed candidate beta. **Partial** means relevant foundations exist but do not cover the user scenario. **Conflict** means observed behavior differs. **Not found** means no matching flow was located in the inspected paths, not proof that no external service exists.

### Access and personalization

| ID | Status | Evidence |
|---|---|---|
| A1 | Conflict | Registration and OAuth assign `USER`. Referral is optional and applied after account creation. Signup form has no beta-code input. Existing user roles are USER, ADMIN and MODERATOR. Vacancy assessment invitations are a separate employer flow. |
| A2 | Conflict | Shared entitlements define Free/Pro/Team daily and monthly quotas. Practice plan quota resets daily. Dashboard shows daily remaining quota. No static lifetime Trial allowance, unlimited Beta Tester exemption or complete cost attribution located. |
| A3 | Partial | CV PDF analysis exists. Onboarding centers on upload to unlock practice. Manual background-to-diagnostic flow was not established. Interview planner has a no-CV introduction branch. |
| A4 | Partial | Practice profile supports prioritized development goals. No candidate Career goals with independent vacancy roadmaps/readiness and transferable shared evidence located. |
| A5 | Partial | Practice analytics aggregate scores by tagged skill. No four-track role/seniority hierarchy with Beginner–Advanced, None and Not required located. Curriculum API expects question-bank and learning-path endpoints not found in the inspected interview router. |

### Interview

| ID | Status | Evidence |
|---|---|---|
| I1 | Conflict | Frontend offers a configured interview start, but the reviewed client/server contracts disagree. Smart, Custom and Vacancy launch flows were not demonstrated. |
| I2 | Partial | Frontend models role, job description, language and company. Backend planner consumes a prepared template. Preference priority and editable AI-derived setup are not established. |
| I3 | Conflict | Frontend uses modes for five types, including coding. Backend assessment mode contains Technical, Behavioral and Mixed. No separate assistance-mode/personality model found. |
| I4 | Not found | Candidate answers enter evidence evaluation. No help-request branch, hint attribution or assisted scoring branch found. |
| I5 | Conflict | Voice UI uses manual start, noncontinuous browser speech recognition and final transcript submission. No spoken output, interruption support or semantic automatic turn detection found in this path. Provider-side audio retention is unverified. |
| I6 | Partial | Planner supports focus coverage, follow-ups and duration/question budgets. Performance-driven difficulty changes and topic time redistribution were not established. |
| I7 | Partial | Evaluator receives questions and answers. No explicit pending-verification/report workflow found. Lack of visible search calls cannot establish provider tool policy. |

### Reports and learning

| ID | Status | Evidence |
|---|---|---|
| R1 | Partial | Frontend report type covers summary, skill scores, strengths, weaknesses and recommendations. Candidate report API mismatch blocks verification. Internal report endpoints provide focus details and reviewer comments, not the full agreed user report contract. |
| R2 | Partial | Backend computes focus verdicts and confidence within one assessment. That is not longitudinal, goal-specific readiness. |
| R3 | Not found | No dedicated optional English review separated from technical score was found in the reviewed report types. |
| R4 | Partial | Interview events are persisted, and frontend models transcript/history routes. Routes are mismatched. Retry, comparison and end-to-end audio disposal are unverified. |
| R5 | Not found | Internal reviewer comments exist. Candidate appeals with context/references and correction propagation were not found. |
| L1 | Partial | Practice plans use user goals, CV and interview weaknesses. Exercises support multiple choice, open answers, flashcards, code review and scenarios. No distinct debugging exercise type. Interview context depends on the unverified report handoff. |
| L2 | Partial | Exercises expose prompt, hint, explanation and reference answer. Claim-linked source references and curated learning modules were not established. |
| L3 | Partial | Flashcard spaced repetition and due-review analytics exist. Fresh independent reassessment as a prerequisite for major Knowledge level increases was not found. |

### Dashboard and engagement

| ID | Status | Evidence |
|---|---|---|
| D1 | Partial | Practice profile stores weekly target minutes. No target interview date or goal-aware daily schedule found. |
| D2 | Partial | Dashboard shows streaks, plans, allowances and recent sessions. Analytics compute skill averages. Five dynamic dashboard views, filters and achievement history were not established. |
| D3 | Conflict | Streak logic increments only on adjacent calendar dates. A Friday-to-Monday check reset a five-day streak to one. No scheduled-day model or milestone badge flow found. |
| D4 | Partial | User settings store email toggles and quiet-hour values. Notification inbox is process-local, so it does not survive restart or span workers. Email delivery exists, but complete trigger scheduling, frequency and quiet-hour enforcement were not verified. |

## Existing foundations

- CV analysis, account authentication and OAuth.
- Interview event journal, template-driven planning, question budgets and evidence-based focus assessment.
- Practice planning, multiple exercise formats, grading and flashcard review scheduling.
- Basic progress and quota dashboard components, recent sessions and practice-plan surfaces.
- In-app plan-ready notification and email delivery components.
- Candidate interview, report and practice types in the frontend.

These are component-level capabilities and do not demonstrate the complete candidate journey.

## Verification performed

- Interview protocol, planner and focus-verdict tests: 31 passed with sibling shared libraries on the import path.
- Practice unit tests: 31 passed with an unawaited `AsyncMock` coroutine warning.
- Frontend Vitest: 15 passed across 5 files.
- Direct schema probe: `hello` accepted; `start_config`, `voice_chunk` and `user_message` rejected.
- Direct streak probe: a Friday-to-Monday gap reset a five-day streak to one.
- Source searches covered registration roles, entitlements, session routes/storage, hint/appeal behavior, goals, readiness, streaks, achievements and quiet hours.

Passing isolated suites do not demonstrate an integrated session. No live provider calls, full service startup, migrations, deployment, browser E2E, visual QA, privacy-isolation test, provider-retention audit or cost measurement were performed. The dedicated automated spec-compliance runner was unavailable; the review used code searches, separate service reviews and targeted execution.

## Recommended next validation boundary

Exercise one trace through the real gateway and services: invitation, CV-optional onboarding, voice assessment, report, session-specific practice, fresh independent reassessment. Use controlled AI/speech responses for deterministic acceptance tests and a live voice smoke test with synthetic data. Verify a second candidate cannot access the first candidate's CV, transcript, report or practice results. Cover Trial exhaustion across calendar boundaries, manual grants and unlimited Beta Tester usage through public APIs.
