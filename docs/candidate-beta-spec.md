---
type: Document
description: Candidate beta requirements for interview feedback and practice
status: active
---

# Candidate Beta — Agent Specification

## Problem Statement

Developers preparing for interviews lack a reliable way to know what they can demonstrate under pressure, which skills remain weak, and whether their study has improved their readiness. General AI chat requires candidates to configure prompts, preserve context and track progress themselves.

## Solution

Provide a personal interview tutor that conducts spoken interviews, remembers evidence across sessions, teaches identified gaps and checks improvement with fresh questions. The candidate may practice independently or prepare for several distinct job goals using a shared Knowledge profile.

## User Stories

### Access and onboarding

1. As a beta issuer, I want to assign Trial or Beta Tester access when creating an invitation code so that registration receives the intended allowance.
2. As a candidate, I want invalid or missing invitation codes rejected so that private beta access is controlled.
3. As a Trial user, I want to see my remaining fixed allowance so that I can allocate sessions.
4. As a Trial user, I want manually granted usage to extend my allowance so that I can complete a pilot after running out.
5. As a Beta Tester, I want unlimited platform-funded AI usage so that I can test the complete experience.
6. As a beta operator, I want usage and infrastructure costs tracked so that the operating model can be evaluated.
7. As a candidate, I want to enter my background manually so that a CV is optional.
8. As a candidate, I want to provide a CV, target vacancy or project description so that questions can reflect my actual experience.
9. As a candidate, I want to confirm my specialization and seniority so that the tutor prepares a relevant diagnostic interview.
10. As a candidate, I want a diagnostic interview so that my starting Knowledge profile is based on demonstrated evidence.
11. As a candidate, I want to pursue several career goals with separate roadmaps and verdicts so that I can prepare for multiple vacancies.
12. As a candidate, I want relevant evidence shared across career goals so that transferable skills do not need to be reassessed for each role.
13. As a candidate, I want to select a primary goal so that daily recommendations focus on my current priority.

### Interview configuration and session

14. As a returning candidate, I want to start Smart Interview with one action so that I can resume preparation without reconstructing context.
15. As a candidate, I want to configure a Custom Interview so that I can choose scope, duration and difficulty.
16. As a candidate, I want a Vacancy Interview to use a job description so that practice reflects a specific opportunity.
17. As a candidate, I want AI to infer interview type from context so that a screening call and system-design round receive different preparation.
18. As a candidate, I want to review and edit AI-suggested settings so that my explicit preferences take priority.
19. As a candidate, I want interview type, assistance mode and interviewer personality to be independent so that I can combine them as needed.
20. As a candidate, I want Strict mode without hints and with feedback after the session so that I can assess independent performance.
21. As a candidate, I want Flexible mode to provide help on request and then resume so that I can continue after getting stuck.
22. As a candidate, I want Guided mode to offer proactive hints and ongoing feedback so that I can learn during the interview.
23. As a candidate, I want Supportive, Professional and Challenging interviewer personalities so that I can practice different conversational styles.
24. As a candidate, I want spoken questions and automatic speech detection so that the interview can be hands-free.
25. As a candidate, I want to interrupt AI speech, ask for a repeat or rephrase, request thinking time or skip so that I can control the conversation.
26. As a candidate, I want natural thinking pauses not to reduce my score so that I can formulate technical explanations.
27. As a candidate, I want question difficulty and follow-ups to adapt to my answers so that interview time focuses on uncertain skills.
28. As a candidate, I want adaptive choices constrained by my explicit scope and duration so that the session meets my objectives.
29. As a candidate, I want uncertain technical answers verified before deduction so that unverified claims are not prematurely marked wrong.

### Assessment and learning

30. As a candidate, I want an overall score for each session so that I can understand performance in that interview.
31. As a candidate, I want hints recorded and reflected in scoring so that independent answers receive slightly more credit when answer quality is equal.
32. As a candidate, I want role readiness assessed separately across sessions so that a narrow high score does not overstate preparation.
33. As a candidate, I want Ready, Almost Ready, Needs Preparation or None with supporting evidence so that the verdict explains my standing without predicting hiring outcomes.
34. As a candidate, I want None to mean insufficient evidence and Not required to describe a role requirement so that missing data is not mistaken for poor ability.
35. As a candidate, I want technical knowledge and communication skills assessed so that I receive actionable feedback on both.
36. As a candidate, I want optional English fluency, grammar, vocabulary and terminology feedback kept separate from technical scoring so that language learning does not alter my technical result.
37. As a candidate, I want a report summary and expandable technical, question, communication, recommendation and progress sections so that I can scan or investigate details.
38. As a candidate, I want question-level feedback, a strong-answer example and sources so that I can understand how to improve.
39. As a candidate, I want to appeal an evaluation with context or references so that errors can be reviewed.
40. As a candidate, I want appeals to evaluate only my original answer so that explanations added later cannot create retroactive credit.
41. As a candidate, I want corrected assessments reflected in the report and Knowledge profile so that progress records remain accurate.
42. As a candidate, I want transcript and report history without retained audio so that I can revisit sessions while limiting recording storage.
43. As a candidate, I want to retry questions and compare sessions so that I can examine progress.
44. As a candidate, I want practice recommended from my role requirements and mistakes so that study targets important gaps.
45. As a candidate, I want to request practice on any topic so that I can pursue self-directed learning.
46. As a candidate, I want multiple-choice, open-ended, code-review, debugging, scenario and flashcard tasks so that practice uses different formats.
47. As a candidate, I want personalized explanations linked to trusted references so that technical claims can be checked.
48. As a candidate, I want completed practice to contribute to my Knowledge profile so that learning evidence is retained.
49. As a candidate, I want significant level increases confirmed through fresh independent reassessment so that mastery is not inferred from memorization.
50. As a candidate, I want previously learned topics revisited in regular sessions so that retention is checked without automatic level decay.

### Dashboard and engagement

51. As a candidate, I want my preparation schedule to reflect available study time and optional interview dates so that the plan fits my circumstances.
52. As a candidate, I want the dashboard to show readiness, next steps, daily assignments, recent activity and quick actions so that I know what to do next.
53. As a candidate, I want Overview, Knowledge, Performance, Activity and Achievements views so that I can explore progress across fields.
54. As a candidate, I want filters by time, specialization, topic, vacancy and interview type so that dashboard comparisons are relevant.
55. As a candidate, I want badges for meaningful achievements so that progress is recognized.
56. As a candidate, I want streaks to follow scheduled days so that planned rest days do not break consistency.
57. As a candidate, I want in-app and email notifications with frequency and quiet hours so that reminders respect my preferences.
58. As a candidate, I want reminders for preparation, interviews, reports, retention checks, achievements, readiness and weekly progress so that important updates are visible.
59. As a candidate, I want my transcripts, CV and reports private from other candidates so that personal data remains protected.

## Implementation Decisions

- Beta access uses invitation codes that assign Trial or Beta Tester. Candidate access roles are separate from administration roles and employer invitations.
- Trial allowances are finite, static for the entire trial and may be increased manually. Beta Tester has unlimited usage. Platform funds both. BYOK, payments and an admin panel are out of scope.
- Tracks are Python Backend Engineer, AI Engineer, ML Engineer and Data Scientist. Python and English only in the MVP.
- Onboarding accepts manual input, CV and vacancy context independently. A CV is optional. Candidate goals have separate roadmaps and readiness while sharing relevant demonstrated skill evidence.
- AI interview configuration considers explicit candidate preferences first, supplied context second, profile and practice history third, then defaults. Candidate can review and adjust the result. Mixed is the fallback interview type.
- Interview types are HR / Screening, Technical, Behavioral, CV Deep Dive, conversational System Design and Mixed. Live Coding and multi-stage hiring are future work.
- Modes are Strict, Flexible and Guided. Personalities are Supportive, Professional (default) and Challenging. Personality affects tone, not assessment criteria.
- The MVP is semi-real-time voice. The candidate may interrupt AI speech. AI waits for candidate completion and responds to conversational controls. Thinking time alone carries no score penalty. Pilot pause thresholds are about 3/8/15 seconds and require tuning.
- Adaptive interviewing changes difficulty, follow-ups and remaining time allocation within explicit scope, duration, mode and objectives.
- Live sessions use prepared context and internal tools. External research is limited to preparation and reporting. Unverified answers are not prematurely penalized.
- One interview score is adjusted slightly in favor of an equally good independent answer over an assisted answer. Readiness is distinct, role-specific and based on evidence across sessions. Levels are Beginner, Developing, Proficient, Advanced and None for insufficient evidence. No confidence metric.
- Reports contain a summary, technical evaluation, question-level review, communication feedback, recommendations and progress comparisons. English feedback is optional and separate from technical score.
- Transcript history includes configuration, answers, reports, scores and mistakes. Audio is not retained. Candidates may revisit, retry and compare.
- Appeals review the original answer against context and trusted references. Any confirmed correction propagates to score, report and profile. Appeals cannot award credit for new knowledge.
- The shared Knowledge base organizes topic requirements by role and seniority. AI personalizes roadmaps and Learning modules with explanations, trusted sources, exercises and tests.
- Practice supports recommended assignments and any candidate-selected topic. Proposed formats include multiple choice, open answers, code review, debugging, scenarios and flashcards. Significant level growth requires fresh independent reassessment. Older topics recur naturally; time alone never lowers a level.
- Dashboard offers five dynamic views with relevant filters, achievements and schedule-aware streaks. No XP, game levels, leaderboards or prizes.
- Notifications support in-app and email preferences, frequency and quiet hours. Study time and target interview date inform daily preparation.
- Align candidate identity, authorization, WebSocket events, report retrieval and practice context across client and services. A practice plan must be associated with the source interview, not merely the latest ready plan.

## Testing Decisions

- Prefer observable user outcomes at the highest practical seam. Avoid tests coupled to component structure, internal method calls or exact generated prose.
- Extend existing Playwright auth/onboarding tests through the gateway and services for candidate journeys. Use controlled AI/speech providers for deterministic acceptance tests and a separate live voice smoke test with synthetic data.
- Exercise end-to-end invitation, onboarding, voice interview, assisted answer, report, targeted practice and fresh reassessment. Include multiple goals, a high session score with None readiness, and multiple interview plans to catch cross-session attribution errors.
- Cover invalid invitations, role assignment, Trial exhaustion across calendar boundaries, manual grants and unlimited Beta Tester usage at public API boundaries.
- Cover Strict/Flexible/Guided behavior, voice interruption, ambiguous pauses, appeal correction, unsupported appeal, English feedback separation, transcript privacy and deletion.
- Cover dashboard refresh and filters, scheduled day-off streaks, notification quiet hours and email delivery. Verify another user cannot access candidate data.
- Existing signup integration tests, interview planner/protocol tests, practice grading/quota tests and frontend socket-state tests are useful prior art. They do not replace the cross-service journey.
- No successful cross-service behavior is implied until tests run against the integrated stack.

## Out of Scope

Employer candidate ranking, hiring predictions, multi-stage recruitment simulations, live code execution, collaborative coding or diagrams, fully interruptible two-way real-time audio, additional languages, retained audio, BYOK, payments, admin panel, XP, game levels, leaderboards and rewards.

## Further Notes

The principal validation signal is voluntary repeat usage after targeted practice. A proposed pilot of 10–20 active job seekers may track first-interview completion (80%), feedback usefulness among respondents (70%), practice uptake within seven days (50%) and voluntary repeat interview within seven days (40%). These are hypotheses, not established benchmarks. Report denominators and follow-up windows. A free beta cannot validate willingness to pay.

Open parameters include exact Trial allowance, treatment of failed attempts, invitation expiry and reuse, supported signup methods, question sourcing, curated topic coverage, scoring calibration, readiness thresholds, transcript retention, provider retention guarantees, voice latency and microphone failure behavior, badge thresholds, notification defaults and pilot gates. Existing employer contracts must not change silently.
