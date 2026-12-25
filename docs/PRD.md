---
type: Document
description: Product goals and audience for the candidate beta
status: active
---

# AI Interview Tutor — Candidate Beta PRD

**Status:** Product baseline for the private beta

**Audience:** Junior and mid-level developers preparing to change jobs

## Product vision

AI Interview Tutor is a personal interviewer, tutor and coach. It helps developers determine what they can demonstrate under interview conditions, identify skill gaps, practice them and verify improvement later. Candidates should not have to engineer prompts or manually carry context from one session to another.

The beta focuses on four Python-based tracks: Python Backend Engineer, AI Engineer, ML Engineer and Data Scientist. Python is the only programming language in scope. English is the only supported interface, interview and learning language. The longer-term audience may include students, senior developers, ongoing professional development and employers.

## Candidate journey

1. Register with a beta invitation code and receive either Trial or Beta Tester access.
2. Provide background manually, upload a CV, add a target vacancy, or combine these options.
3. Confirm specialization and seniority, then complete a diagnostic interview.
4. Receive a report and a shared Knowledge profile with evidence by topic.
5. Follow a personalized Preparation roadmap or practice any topic independently.
6. Return for interviews with fresh questions and see whether prior gaps have improved.

Candidates may manage multiple Career goals. Each has its own roadmap and Readiness verdict. Demonstrated knowledge is shared across goals where relevant. One goal can be designated primary for daily recommendations.

## Interview experience

### Ways to start

- **Smart Interview** is the one-click default for returning candidates.
- **Custom Interview** allows candidates to configure specialization, seniority, technologies, topics, duration, difficulty, type and mode.
- **Vacancy Interview** adapts preparation to a provided job description.

AI can configure type, mode, personality, seniority, duration, topic allocation, questions, follow-ups and evaluation criteria from explicit preferences, candidate context, Knowledge profile and Practice history, in that priority order. Candidates can review and change the configuration. If context is inconclusive, Mixed is the default type.

### Types, modes and interviewer personalities

MVP interview types include HR / Screening, Technical, Behavioral, CV Deep Dive, conversational System Design and Mixed. Live Coding and a multi-stage hiring process are future options.

Modes are independent of type and personality. Strict offers no hints and reserves feedback for the end. Flexible gives help on request, then resumes assessment. Guided offers proactive hints and ongoing feedback. Personalities are Supportive, Professional (default) and Challenging. Personality changes conversation style while keeping assessment criteria consistent.

### Voice and adaptation

The MVP uses semi-real-time, hands-free voice with automatic speech detection. Candidates may interrupt AI speech, ask for a repeat or rephrasing, request more thinking time, ask for help or skip a question. The AI waits for the candidate. Silence alone does not lower a score. Pilot timings are roughly three seconds for a natural pause, assess completeness through eight seconds and check in around fifteen seconds when an answer appears unfinished. Tune these thresholds with user testing.

The interviewer adapts difficulty, follow-ups and remaining time allocation based on answers, respecting explicit topic, duration, mode and objective constraints. Fully interruptible real-time conversation and an interactive coding/diagram workspace are future work.

During a live interview, use prepared context and internal tools only. External research is allowed in preparation and report generation. Defer judgment on answers requiring verification and avoid penalizing unverified claims.

## Assessment and reporting

Maintain a hierarchical Knowledge profile across interviews, practice and tests. Levels are Beginner, Developing, Proficient and Advanced. **None** means insufficient evidence. **Not required** applies to a role requirement. Do not expose a confidence score.

An Assisted answer is identified in the report. An equally good independent answer earns slightly more toward the single Interview score than one requiring a hint. Practice contributes to Knowledge level, while significant level increases require an independent reassessment using fresh questions. Time alone never lowers a level. Revisit earlier topics during regular sessions.

Each Interview report includes a concise summary, technical knowledge, question-level review, communication feedback, recommendations and progress since earlier interviews. Optional English feedback covers fluency, grammar, vocabulary and terminology, separately from technical scoring.

Readiness is distinct from a single interview score. Assess each Career goal using performance, coverage, critical gaps, independence and consistency across sessions. Verdicts are Ready, Almost Ready, Needs Preparation or None for insufficient evidence. Explain the evidence and never predict an employer's hiring decision.

Candidates can challenge an assessment with clarification or references. Review the original answer against trusted sources, explain the decision and correct affected scores, reports and profile evidence. An appeal cannot earn credit for new knowledge absent from the original answer.

Interview history contains transcripts, session settings, scores, reports and mistakes. Candidates can revisit, retry and compare. Do not retain audio recordings. Verify audio is discarded after live processing.

## Learning and practice

The Knowledge base provides a topic hierarchy and expected levels by role and seniority. AI personalizes roadmaps based on vacancies and candidate goals. A Learning module pairs an explanation with cited official documentation or curated articles, videos and repositories, plus exercises and follow-up questions.

Support recommended assignments and self-directed practice. Proposed MVP task formats are multiple choice, open-ended questions, code review, debugging, practical scenarios and flashcards. Assignments may use current gaps, mistakes, role requirements and time since last practice. Candidates can request any topic outside the roadmap.

## Progress dashboard and notifications

The Progress dashboard updates with candidate evidence and provides five views: Overview, Knowledge, Performance, Activity and Achievements. Show role readiness, recommended next action, daily assignments, recent activity and shortcuts. Provide filters by time, specialization, technology or topic, vacancy and interview type.

Achievements and badges recognize meaningful milestones. Practice streaks follow scheduled study days, preserving streaks on planned days off. XP, levels, leaderboards and rewards are excluded.

Candidates can set available study time and optional target interview dates. The Preparation schedule fits the roadmap to these preferences. Offer in-app and email notifications with configurable frequency and quiet hours, covering reminders, achievements, retention checks, weekly summaries, inactivity, readiness and reports.

## Beta access and operating model

Registration requires an invitation code. The issuer assigns Trial or Beta Tester when generating it, independently of administrator permissions. No admin panel is planned for the MVP.

Trial usage has a finite, fixed allowance that does not reset daily, weekly or monthly. Additional usage can be granted manually. Beta Testers have unlimited usage. The platform funds AI for both roles and tracks usage and infrastructure costs. No BYOK, personal provider credentials, payment integration or audio archive.

## Acceptance criteria

- Candidates can register using a valid code and receive the encoded candidate role. No code or invalid code blocks registration.
- Trial allowances remain exhausted across calendar boundaries until explicitly granted more usage. Beta Tester usage is not quota-limited. Cost tracking still applies.
- A candidate can onboard without a CV and can maintain distinct goals with shared evidence.
- Smart, Custom and Vacancy interviews honor the configuration priority order and use ownership-checked session/report APIs.
- Type, mode and personality remain independent. Assistance is tracked against the right question. Personality does not change scoring criteria.
- Voice input supports repeat, rephrase, help, skip and thinking requests without premature grading. Audio is not retained.
- A narrow high interview score can coexist with a None readiness verdict when role coverage is insufficient.
- Practice can be generated from the exact interview that produced the weakness, even if older interview plans exist.
- Appeals only correct evaluation of the original answer. Independent reassessment uses fresh questions.
- A scheduled day off does not break a streak. Quiet hours and notification preferences affect delivery.
- Candidates cannot read another candidate's CV, transcript, report or practice records.

## Validation hypotheses

Pilot with 10–20 developers actively preparing for interviews. Proposed exploratory targets, not industry benchmarks: 80% complete a started first interview, 70% of report respondents find feedback useful, 50% start recommended practice within seven days, and 40% of first-time completers voluntarily start another interview within seven days. Report denominators and observation periods. Also observe fresh-question improvement, appeals, premature interruptions and cost per completed cycle. A free beta cannot establish willingness to pay.

## Out of scope

Payments, admin panel, personal AI keys, additional languages, retained audio, live code execution, interactive workspace, multi-stage hiring process, employer ranking, XP, levels, leaderboards and rewards. No delivery dates are implied.

## Open decisions

Trial quantities and whether failed attempts count; invitation expiry, reuse and supported sign-up methods; question sourcing and minimum curated track content; assistance credit calibration; minimum coverage and readiness thresholds; transcript retention/deletion; provider retention guarantees and latency; microphone failure behavior; achievement criteria; notification defaults; pilot success gates; how to preserve employer workflows without changing their contracts.
