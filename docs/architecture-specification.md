---
type: Document
description: Historical training architecture before the MVP decisions
status: done
---

# AI Interview Tutor — Architecture specification

**Version 1.0 · 15 December 2026 · Target architecture for the training MVP**

> **Historical snapshot.** This document records decisions discussed on 15 December 2026. The later [MVP specification](mvp-spec.md) and [migration plan](migration-plan.md) on dev contain subsequent product decisions, including text-only MVP and deferred Knowledge Profile. Reconcile this snapshot with those documents before implementation. Links to earlier documents not present on dev are retained below as historical names.

| Scope | Status |
| --- | --- |
| Product and system architecture (A) | Personal and Corporate training in one SaaS product. Hybrid deployment with a modular Core, independent Interview Runtime and asynchronous workers. |
| Internal architecture (B) | Capability-first modules, use cases, selective domain modeling, inward dependencies and explicit integration contracts. |
| Behavioral design (B.2) | Eight Core modules, separate journal ownership, workspace-scoped access, transaction and session rules. |
| Engineering baseline (B.3) | Python 3.14, uv, PostgreSQL 18, RabbitMQ 4.4, Pydantic AI, automated Dev releases and manually approved Production. |
| Implementation and migration (C) | Separate review. Existing applications and stored data require compatibility checks before cutover. |

This document consolidates the decisions accepted in stages A through B.3. It describes the intended system. It makes no claim that the current checkout implements it or that a deployment has passed the acceptance tests.

**Reading convention.** “Must” identifies a required outcome. “Recommended” identifies a design choice that can be replaced while preserving the outcome. Example paths, message names and table names illustrate the design. Published contracts and database migrations require separate review. [Open decisions](#open-decisions) remain unresolved.

## Contents

1. [Product and scope](#product-and-scope)
2. [System architecture](#system-architecture)
3. [Ownership and access](#ownership-and-access)
4. [Code and dependencies](#code-and-dependencies)
5. [Persistence and transactions](#persistence-and-transactions)
6. [Subscription and usage](#subscription-and-usage)
7. [Training lifecycle](#training-lifecycle)
8. [Assessment and learning](#assessment-and-learning)
9. [Contracts and delivery](#contracts-and-delivery)
10. [AI and voice](#ai-and-voice)
11. [Engineering baseline](#engineering-baseline)
12. [Privacy and operations](#privacy-and-operations)
13. [Verification and delivery](#verification-and-delivery)
14. [Existing system and migration](#existing-system-and-migration)
15. [Open decisions](#open-decisions)
16. [Decision register](#decision-register)

## Product and scope

The platform helps a candidate determine what they can demonstrate independently, identify a gap, practice it and verify improvement with a fresh question. The same training engine serves individuals and organizations. Both subscriptions are in the MVP.

The initial audience is junior and mid-level developers targeting Python Backend Engineer, AI Engineer, ML Engineer or Data Scientist roles. The initial programming language is Python. The interface, interviews, feedback and learning materials use English.

| Capability | Personal | Corporate |
| --- | --- | --- |
| Ownership | One individual owns a personal workspace. | One organization owns a logical workspace on shared infrastructure. |
| Funding | The individual pays for their allowance and optional top-ups. | The organization funds access for selected members. Membership alone does not grant paid training. |
| Training | Self-directed interviews, practice and reassessment. | Sponsored self-directed training and administrator-assigned mock interviews. |
| Administration | The candidate controls personal preferences and history. | Administrators manage members, assign interviews and view permitted progress, usage and assigned results. |
| Knowledge | One profile per person in the personal workspace. | A separate profile for each participant in each organization. |

**MVP scope.** Candidates may begin with a CV, job description, target role, technology or adaptive history. Manual onboarding is available without either document. They confirm specialization and seniority before a diagnostic. Both text and hands-free voice sessions lead to evidence-based reports, appeals, practice, reassessment and progress tracking.

**Later scope.** Corporate programs, custom evaluation rubrics and broader curriculum management are future extensions. A coding or diagram workspace, execution sandbox and fully simultaneous conversation are deferred. Real recruitment, employer screening links, hiring decisions, candidate ranking and applicant tracking have no role in the training MVP. A vacancy supplied for practice is learning context.

**Source precedence.** The decisions here govern where earlier documents disagree. The [glossary](../GLOSSARY.md) supplies domain terms. The private beta PRD (`PRD.md`) and candidate specification (`candidate-beta-spec.md`) supply training behavior. In the platform-funded pilot, an invitation code grants a Trial or Beta Tester role. Trial grants a fixed, non-renewing allowance with manual extensions. Beta Tester has no customer quota. Both still generate cost records. These rules are separate from commercial entitlements and Corporate administration. The employer specification (`functional-specification.md`) and cleanup audit (`mvp-cleanup-audit.md`) describe an earlier direction. Keep their useful isolation, audit and reliability lessons. Their proposed removal of Practice does not apply.

## System architecture

**Decision A.** Keep access, subscription, training admission and learning outcomes together in a modular monolith. Deploy the long-lived conversation runtime independently. Run costly or retryable work outside the live turn.

| Execution unit | Owns | Dependency rule |
| --- | --- | --- |
| Web client and gateway | Explicit workspace selection, presentation, routing, playback and reconnect controls | The server authorizes every operation. Public routes expose no internal worker or reviewer privileges. |
| Platform Core | Membership, funding, training admission, reports, knowledge, practice and notification intent | Modules use public Python calls for immediate decisions inside Core. |
| Interview Runtime | Live conversation, input ordering, journal, recovery, cancellation and terminal state | Receives an authorized admission. Writes its private state and publishes durable facts. |
| Background workers | CV extraction, report computation, practice generation and delivery | Read only authorized job inputs. Return versioned results. Domain owners accept or reject results. |
| Shared infrastructure | PostgreSQL, Redis, RabbitMQ and private object storage | Each operation has one authoritative writer. Shared infrastructure grants no implicit domain access. |

**Why this split.** A start request must check access, reserve an allowance and create an admission consistently. Splitting those decisions into autonomous deployments would add failure recovery to every start. Live speech has independent latency, connection draining and scaling requirements. Keeping all HTTP and voice work in one process would couple their releases. Workers isolate expensive PDF processing, inference and provider retries. Reconsider additional deployments only when measured resource contention, failure isolation or release ownership justifies the cost.

### End-to-end path

| Step | Interaction | Durable outcome |
| --- | --- | --- |
| 1 | Candidate selects a workspace and configures a session through Core. | Core verifies the selected identity and the ownership of context references. |
| 2 | Training coordinates Workspaces, Profiles, Learning and Billing. | A single Core transaction records admission, immutable settings, reservation and required dispatch intent. |
| 3 | Client connects to Runtime with a short-lived grant. | Runtime binds the session to its authorized participant and maintains one current writer. |
| 4 | Runtime accepts a substantive response. | A confirmed turn and the first qualifying answer fact are durable before acknowledgement. |
| 5 | Runtime finishes and Core consumes completion. | Runtime has a terminal journal. Assessment has a pending report and a durable job request. |
| 6 | Worker returns a proposed result. | Assessment accepts an immutable report revision and exposes permitted views. |
| 7 | Learning and Notifications consume accepted outcomes. | The participant receives an updated profile, a session-specific practice path and permitted notifications. |
| 8 | Candidate practices and returns for a fresh question. | New evidence updates relevant goals within the originating workspace. |

### Capacity assumptions

| Measure | MVP planning target | Growth scenario |
| --- | ---: | ---: |
| Registered users | 1,000 | 100,000 |
| Organizations | 10 | 1,000 |
| Peak simultaneous interviews | 20 | 1,000 |
| Interviews per day | 200 | 10,000 |

These figures guide load tests. They are neither benchmarks nor service guarantees. At an illustrative 30 minutes per interview the daily volumes imply about 4.2 and 208.3 concurrent sessions averaged over 24 hours. Peak sizing must also account for voice share, speech concurrency, provider quotas and arrival bursts.

## Ownership and access

### Eight Core modules

| Module | Exclusive business responsibility | Public behavior |
| --- | --- | --- |
| Identity | Accounts, login sessions, credentials, OAuth and MFA where enabled | Authenticate a principal, rotate or revoke access and expose a minimal account identity. |
| Workspaces | Personal and organizational spaces, memberships, roles and sponsored access | Resolve access, grant and withdraw membership, authorize organizational actions. |
| Billing | Plans, subscriptions, allowance periods, purchased units, reservations, customer entries and internal costs | Check entitlement, reserve, settle, release, reconcile and show permitted balances. |
| Profiles | Candidate background, preferences, CV objects, versions and extraction status | Validate ownership and supply an authorized, versioned context snapshot. |
| Training | Assigned interviews, configurations, admission and participation status | Assign, prepare, start, resume or revoke training. Maintain the business link to the Runtime session. |
| Assessment | Reports, accepted evidence, scores, revisions, appeals and assigned summaries | Accept validated outcomes, authorize report reads, review appeals and publish revisions. |
| Learning | Goals, topic hierarchy, role requirements, knowledge, roadmaps, practice, reassessment and progress | Apply evidence, recommend work, store practice attempts and derive readiness per goal. |
| Notifications | Preferences, quiet hours, delivery requests, attempts and outcomes | Resolve permitted recipients, schedule delivery and record its outcome. |

Runtime is the sole writer of the ordered conversation. Assessment is the sole writer of accepted evaluations. Runtime may record provisional observations for adaptation. An AI worker may propose scores. Neither can independently change the accepted report or a candidate's knowledge level. Analytics begins with authorized projections of published facts.

### Workspace contract

A Corporate workspace is a logical tenant on shared infrastructure. One account can hold a Personal subscription and belong to several organizations with different roles. A workspace switch changes the context for subsequent actions. An open session keeps its original participant, workspace, assignment, configuration and payer. Exhaustion of Corporate allowance never consumes Personal allowance automatically.

| Resource | Participant | Corporate administrator |
| --- | --- | --- |
| Personal workspace | Own resources only | No access through an organizational role |
| Corporate CV and full transcript | Own authorized material while access remains active | No access through the administrator role |
| Self-directed Corporate interview | Own report and practice history | Permitted usage and progress only, with no individual self-directed report |
| Assigned interview | Own permitted report and feedback | Dedicated assigned-result summary, scoped to the organization |
| Membership and funding | Own applicable rights and limits | Organization management within explicit permissions |

Enforce the checks on reads, writes, subscriptions to updates, resume, exports, cached views, notifications and delayed jobs. A workspace ID supplied by the browser identifies the requested scope. The server verifies the actor, active membership, capability, resource owner and relevant funding before proceeding.

**Revocation.** When membership is withdrawn, Core invalidates access and initiates immediate interruption of active Corporate training. Runtime cancels output, rejects stale input and preserves confirmed history as interrupted. Recheck authorization before accepting new turns and on resume. Pause when access cannot be confirmed. A turn already committed before revocation remains subject to retention policy. Record the effective order of racing operations for audit. The organization retains its history under its retention policy. The former member loses access to that workspace and keeps their separate personal space. Revocation does not transfer data or charges to Personal.

**Example.** A participant has a Personal account and memberships in organizations A and B. They start an A assignment, switch another browser tab to B and resume the A session. Resume requires fresh A authorization. B's administrator sees no A results. If A removes the member, the A session stops even while Personal and B remain available.

## Code and dependencies

### Repository layout

The backend remains one monorepo. Frontend and Infra retain their own repositories and release conventions. The following target layout illustrates package ownership. Existing Poetry projects remain isolated during parallel development.

```text
AI-Interview-Tutor/
├── pyproject.toml
├── uv.lock
├── .python-version
├── apps/
│   ├── platform-core/src/tutor_core/
│   │   ├── identity/          workspaces/       billing/       profiles/
│   │   ├── training/          assessment/       learning/      notifications/
│   │   ├── infrastructure/    bootstrap/
│   │   └── main.py
│   └── interview-runtime/src/tutor_runtime/
│       ├── session/           voice/            interviewer/   evaluation/
│       ├── transport/         infrastructure/   bootstrap/
│       └── main.py
├── workers/
│   ├── cv-analysis/           report-generation/
│   └── practice-generation/   notification/
├── libs/
│   ├── ai-providers/          contracts/
│   └── authentication/        observability/
├── tests/
│   ├── architecture/          contracts/        integration/
│   └── e2e/                   performance/      fixtures/
├── infra/                     scripts/
└── docs/
```

Every new distribution has a unique name, import namespace and manifest. For example, `tutor-core` imports as `tutor_core`. The `src` directory contains the package. Application-local tests live with their owners. Cross-application checks live at the root.

### Module rules

1. **Strategic DDD.** Name capabilities and invariants with the project glossary. Use aggregates, value objects and domain events selectively for rules such as allowance settlement, assistance attribution and readiness.
2. **Vertical slices.** Keep one change near its use case. An assigned interview and a tutor-recommended exercise have different authorization and completion rules. Organize their handlers separately. Share a policy when it represents the same decision.
3. **Clean dependencies.** Domain code depends on business types and deterministic rules. Keep frameworks, storage drivers, provider SDKs and transport exceptions outside it. Application code coordinates use cases. Adapters implement external effects.
4. **Ports and adapters.** Prefer a small `Protocol` for a meaningful substitution or failure contract. Retain an ABC when shared behavior or an existing contract warrants it. Concrete local functions and classes need no matching interface by default.
5. **Lightweight CQRS.** Commands own state changes. Queries can project authorized read models directly from owner data. Both use PostgreSQL. Reading a report must never trigger generation or a charge.
6. **Public module interfaces.** Import supported behavior and plain results through the owning module's public surface. Private repositories, SQLAlchemy rows and sessions stay private. Use authorized cross-module queries or published projections. Keep the import graph acyclic.
7. **Proportional structure.** Add a layer when it hides behavior, protects an invariant or separates a real adapter. A simple preference query can fit in one file. A module that handles concurrent reservations benefits from explicit domain and persistence code.

For example, Billing can group `reserve_usage`, `settle_usage` and `release_usage` commands around one reservation policy. Its PostgreSQL adapter implements atomic persistence. Callers need only the operation identity, authorized scope and result. If removing a class merely removes a duplicate representation, simplify it. If removal forces callers to reproduce settlement rules, keep that behavior together.

### Composition and lifetime

| Lifetime | Objects | Rule |
| --- | --- | --- |
| Process | Validated settings, engines, pools, HTTP and provider clients | Construct and close them explicitly in the composition root. |
| Command or message | Unit of work, module-local repositories, application context | Bind one transaction and one session to a unit of work. Never use one mutable session concurrently. |
| Connection | Transport state, bounded queues, cancellation tasks | Release on disconnect. Keep no database transaction open for the socket lifetime. |
| Interview | Durable session identity, configuration and ordered journal | Reconstruct independently of the accepting process. |
| Generation | Model stream, synthesis and playback identity | Cancel or discard when superseded. |

Use constructor injection and manual assembly in bootstrap. FastAPI `Depends` belongs at HTTP and WebSocket entry points. Workers invoke the same application behavior through their own bootstrap. Shared libraries expose provider transport, authentication primitives, telemetry and versioned contracts. Business policies, prompts and ORM models stay with their owners.

## Persistence and transactions

### PostgreSQL ownership

Use one PostgreSQL database with logical schemas per owner. Separate the Runtime role from Core. Give migrations dedicated privileges. Enforce workspace isolation in application checks and apply row-level security to sensitive tenant data. Set trusted workspace context within the transaction. Deny missing scope. Test with non-owner application roles without `BYPASSRLS`, including connection reuse and background operations. Use field-level projections for administrators even when a row is accessible.

| Owner | Representative records | Key constraints |
| --- | --- | --- |
| Identity and Workspaces | Users, login sessions, workspaces, memberships, sponsored access | One personal space per owner. Membership unique by workspace and participant. |
| Billing | Subscriptions, allowance buckets, reservations, allowance entries, provider usage | Unique operation within scope. An individual reservation has at most one final resolution. |
| Profiles | Candidate profiles, CV documents, extraction results | Each result references an authorized object version. A replaced or erased document cannot regain current status. |
| Training | Assignments, configuration snapshots, admissions | Immutable payer and participant. Request deduplication and assignment attempt limits are separate constraints. |
| Runtime | Sessions, journal, turns | Unique event identity and session sequence. Deduplicate accepted input by session and turn. Verify current writer before each mutation. |
| Assessment | Reports, revisions, appeals, evidence and assigned summaries | Unique session and revision. Accept changes against an expected base revision. |
| Learning | Goals, knowledge contributions, plans and practice attempts | Scope by workspace and participant. Track exact evidence source, revision and attempt identity. |
| Notifications | Preferences, requests and delivery attempts | A stable delivery identity distinguishes a retry from a new notification. |
| Each publishing or consuming owner | Transactional outbox and consumer inbox | Stable outgoing event ID. Consumer and event ID uniquely identify a processed delivery. |

Use relational constraints for ownership, accounting, uniqueness and ordering. Use versioned JSONB for variable settings or accepted structured outputs where independent relational constraints are unnecessary. Scope cache keys, relevant foreign keys and indexes to match the access path. Keep timestamps in UTC and preserve time-zone preferences for schedules.

### Transaction boundary

The outer command owns commit or rollback. The composition root supplies module-local repositories bound to the same Core transaction. Nested calls participate without independent commits. Use a consistent locking order and conditional updates for contested balances or assignments. Run network calls, including AI, S3 and broker publication, outside the database transaction.

A transaction can span several Core modules through public commands. Across Core and Runtime, each owner commits locally and uses durable handoffs. Failures require replay or reconciliation. A shared PostgreSQL installation does not grant cross-owner write access.

### Other stores

- **Redis** supports presence, rate limiting, caches and optional coordination. A restart cannot erase a customer balance, authorize a stale writer or lose the authoritative turn order.
- **RabbitMQ** carries durable jobs and integration facts. Publishers and consumers use the delivery rules below. The broker stays outside the real-time audio path.
- **Private S3-compatible storage** holds versioned CV objects. If upload succeeds but Core fails to record it, reconcile or remove the orphan. Persist a document version and analysis job intent together. Workers check scope and version before returning a result.
- **MongoDB** remains a legacy dependency pending the migration assessment. The target uses PostgreSQL. No automatic transfer or retirement of existing collections follows from this decision.

## Subscription and usage

Billing maintains two separate records. The subscription allowance is the customer-facing recurring limit with optional purchased capacity. Internal credits represent provider consumption for model calls, recognition, synthesis and CV processing. Meter real provider operations even when a user receives a refund. Keep measured and estimated costs distinguishable.

| Trigger | Customer allowance | Provider cost |
| --- | --- | --- |
| Accepted start | Reserve capacity once in the chosen workspace. | Record actual preparation calls. |
| Hint, silence, control message or partial transcript | Keep the reservation unchanged. | Record chargeable work. |
| First accepted substantive answer | Confirm the base charge once. A wrong answer can still be substantive. | Record actual attempts separately. |
| Technical failure before that answer | Release after confirming the terminal outcome. | Preserve costs already incurred. |
| Recoverable failure after that answer | Keep the charge and allow resume under the same reservation. | Count each genuinely billed provider call. |
| Unrecoverable platform failure after charging | Preserve the original entry and support an auditable compensating entry. Exact compensation policy remains open. | Preserve actual cost. |
| Duplicate request, reconnect or redelivery | Reuse the original outcome. | Deduplicate the same provider operation. Distinct real attempts may each incur cost. |

**Reservation states.** A reservation moves from `reserved` to either `settled` or `released`. Compensation is a separate linked entry. When delivery order is uncertain, consult authoritative session facts before releasing a reservation. An expiry timer alone cannot prove that the candidate never answered.

**Concurrency example.** Two devices submit different valid starts against the last available unit. An atomic balance check allows only one reservation. If they instead retry the same operation, both receive the same authorized admission. For a single-use assignment, a separate consumed-attempt constraint prevents another start even after the initial session finishes.

## Training lifecycle

### Configure the interview

Smart Interview starts from prior context in one action. Custom Interview exposes preferences. Vacancy Interview uses candidate-supplied job requirements. CV, role, technology and adaptive history are additional inputs to the same lifecycle.

For self-directed settings, apply explicit preferences first, then supplied context, then the knowledge profile and practice history, then defaults. In assigned training, the administrator fixes goal, topics, duration and help mode. The member selects voice or text and interviewer personality. For other settings use the normal precedence. Validate all locked fields server-side and persist their version.

Keep interview type, help mode and personality independent. Types include HR screening simulation, Technical, Behavioral, CV Deep Dive, conversational System Design and Mixed. Mixed is the fallback. Supportive, Professional and Challenging affect delivery while preserving the evaluation criteria. Professional is the default.

### Start and resume

1. Authenticate the participant. Resolve the requested workspace and verify the referenced assignment, goal and CV versions. Prepare any AI suggestions outside the write transaction.
2. Recheck membership, sponsorship, plan eligibility, assignment limits and reference versions in Core. Claim an idempotency key scoped to workspace, actor and operation. Compare a request digest before replaying a previous result.
3. Reserve the allowance and persist the admission, settings snapshot and required outbox records in one transaction. If a business check fails, roll back the command.
4. After commit, issue a short-lived grant scoped to Runtime, participant, workspace and session. Verify issuer, audience, expiry and scope. Exchange credentials outside URLs and validate the snapshot against the admission.
5. Runtime activates the session once. Repeating activation reuses its identity. If the response is lost, reauthorize and resume from a validated cursor. Never start a second paid session as an implicit retry.
6. Expire an unopened admission with a conditional transition. Reject late activation of an expired admission. Reconcile an ambiguous start against Runtime before releasing its reservation.

### Accept and recover a turn

| State or action | Required behavior |
| --- | --- |
| New connection or takeover | Recheck access, advance the durable connection epoch and reject writes from the previous epoch. |
| New input | Confirm the actor is still authorized through Core. Pause on an unresolved authorization check. Verify the current epoch and expected journal sequence. |
| Confirmed text or final speech transcript | Record the input, turn ID and digest before inference. When applicable, commit the first qualifying answer fact to the outbox in the same transaction. |
| Same turn ID and same input | Return the committed result or resume unfinished processing. A changed payload under the same ID is a conflict. |
| Model execution | Release database locks before inference. Apply the result only if the turn, connection and generation are still current. |
| Disconnect during speech | Replay confirmed records after the last valid cursor. Discard transient output. If playback is uncertain, clarify or repeat without penalty. |
| Interrupted closing | Recover from the recorded closing once, without generating a second closing or publishing a second logical completion. |
| Terminal acknowledgement | Commit the closing record where needed, completion marker and completion outbox entry together before signalling completion. |

Keep transport connection, session state, individual turn state and report status separate. A disconnected socket can correspond to a resumable session. A completed session can have a pending report. Redis presence helps coordinate connections but cannot override the durable writer check.

## Assessment and learning

### From answer to readiness

The report includes a session score, technical assessment, question-level evidence, assistance, communication feedback, recommendations and comparison with earlier work. Optional English feedback covers grammar, vocabulary, fluency and terminology separately from technical scoring. Preserve the transcript, settings, mistakes and versions of accepted outcomes subject to the retention policy.

An interview score describes one session. Readiness is evaluated for a career goal across sessions using coverage, essential gaps, independence, demonstrated performance and consistency. A strong score on a single topic can coexist with insufficient evidence for the entire role.

| Concept | Values and interpretation |
| --- | --- |
| Knowledge level | Beginner, Developing, Proficient or Advanced. None indicates insufficient evidence. |
| Role requirement | Expected level for a topic at a given seniority. Not required means the goal does not depend on the topic. |
| Readiness verdict | Ready, Almost Ready, Needs Preparation or None. Show the evidence behind the verdict. It makes no hiring prediction. |

The topic hierarchy can be shared across the platform. Each knowledge profile and its evidence belong to one pair of `(workspace_id, user_id)`. A person may pursue multiple goals, each with a separate roadmap, optional date and verdict. Reuse relevant evidence across goals in that workspace. A CV claim informs selection of questions. Only demonstrated behavior establishes knowledge.

### Reports and corrections

1. Assessment validates the completion reference against Training and records a pending report with a generation request. A worker retrieves only the authorized source snapshot for the final journal sequence.
2. Validate returned evidence against the actual turns, configuration and source versions. Commit an immutable report revision, update its current pointer and publish the accepted result once. Failure produces an explicit retryable or terminal status.
3. Learning applies each contribution once. Store source revision and reject older results after a newer version. Reload the accepted snapshot when incremental updates have a gap. Expose pending recalculation when the latest report exceeds the applied profile revision.
4. An appeal reconsiders the original answer using clarification and trusted sources. If justified, supersede the decision while preserving the original. Recompute the score, evidence, relevant goal verdicts and assigned result summary. New knowledge supplied later earns credit through reassessment.
5. Link generated practice to an exact session and report revision. If a correction changes the recommendation, flag dependent plans for review. Retain completed attempts and their original context.

| Candidate action | Effect |
| --- | --- |
| Repeat delivery of an answer | Technical replay with no new evidence or charge. |
| Retry the same question | Separate practice attempt. Keep the original answer and assignment result intact. |
| Answer a fresh question without assistance | Independent reassessment that can confirm significant improvement. |
| Challenge an existing assessment | Review and potentially correct the original evidence. |

### Daily learning

Learning supports targeted exercises, self-directed practice and retention checks. A learning module ties a gap to a source-backed explanation, exercises and follow-up questions. Practice contributes evidence. Completing content alone cannot establish mastery. Time alone never lowers an existing level.

Use the primary goal, study budget and optional deadline to recommend the next action. Update Overview, Knowledge, Performance, Activity and Achievements from accepted evidence. Support relevant filters including time, track, topic, vacancy and interview type. Count streaks against scheduled study days and preserve planned days off. Support badges without introducing points or leaderboards.

Notifications respect frequency, quiet hours and preferences for email and in-app delivery. Report links require authorization when opened. Reports remain readable during delivery failures. Reminders, retention checks, achievements, weekly progress, inactivity and readiness milestones use the same permission checks.

## Contracts and delivery

### Synchronous interfaces

Inside Core, use public Python calls for immediate decisions. Domain events remain internal unless mapped to explicit integration contracts. Keep public transport schemas separate from persistence and provider types.

Recommended HTTP conventions include versioned routes under `/api/v1`, plural resources, snake_case JSON, UUID identifiers, ISO 8601 UTC timestamps, opaque cursors and OpenAPI compatibility checks. For long-running work, return an accepted operation and authorized status resource. Keep the business key stable through retries.

| Example operation | Responsibility | Visible result |
| --- | --- | --- |
| `StartTraining` | Training | Stable session ID, admission status and expiration information |
| `ResumeTraining` | Training and Runtime | Fresh authorization for the same session and confirmed replay position |
| `GetInterviewReport` | Assessment | Authorized view of status and accepted revision |
| `SubmitAppeal` | Assessment | Case identity, referenced revision and review status |
| `GeneratePracticePlan` | Learning | Plan identity and exact source session when interview-derived |
| `GetAssignedResults` | Training and Assessment | Restricted organizational summary without CVs or transcripts |

### Asynchronous contracts

The following message names illustrate responsibilities. Consumers must also tolerate duplicate and out-of-order delivery.

| Message | Producer → recipient | Effect |
| --- | --- | --- |
| `AnalyzeCV` / `CVAnalyzed` | Profiles → CV worker → Profiles | Process one version and accept its result only while authorized. |
| `FirstAnswerAccepted` | Runtime → Billing | Settle the base reservation once. |
| `SessionInterrupted` | Runtime → Training and Billing | Preserve confirmed progress and resolve charging against authoritative facts. |
| `SessionCompleted` | Runtime → Core | Record participation, check the qualifying turn and request a report. |
| `GenerateReport` / `ReportGenerated` | Assessment → report worker → Assessment | Compute a proposed result against a frozen source. |
| `ReportReady` / `ReportRevised` | Assessment → Learning, Training and Notifications | Apply the accepted revision, update permitted projections and notify as appropriate. |
| `GeneratePracticePlan` / `PracticePlanGenerated` | Learning → practice worker → Learning | Bind the plan to a source and validate the generated tasks. |
| `DeliverNotification` | Notifications → delivery worker | Execute an authorized delivery and return its outcome. |

Recommended envelope fields include event or job ID, type, schema version, producer, occurrence time, correlation and causation IDs, workspace and relevant entity references. Include an aggregate revision where ordering matters. Keep sensitive contents behind scoped references. Never attach credentials, raw CVs, transcripts or audio to general queues.

**Reliability contract.** Write business state and outbox intent atomically. Publish with broker confirmation. A consumer claims its event ID and commits the business effect in one transaction before acknowledging. For long work, acknowledge after a durable job claim with restart recovery. Use bounded retry with backoff, quarantine malformed or exhausted messages and preserve original identity on replay. A crash after publication can deliver the same event twice. Deduplicate business effects and reconcile ambiguous external calls separately.

**Compatibility.** Prefer additive changes with safe defaults. A breaking change requires a new version, tested coexistence and explicit retirement criteria. Validate both producers and consumers with examples. Keep the old employer WebSocket protocol separate from new training contracts throughout migration.

### Error semantics

Centralize typed error mapping at the HTTP, WebSocket and queue adapters. Recommended client fields are `code`, sanitized `message`, `trace_id`, `retryable` and optional safe details. Internal exceptions, raw input and provider payloads stay private.

| Failure | Caller outcome | Recovery |
| --- | --- | --- |
| Inaccessible workspace or resource | Deny or conceal the resource consistently | Reauthorize. No automatic workspace switch. |
| Insufficient allowance | Stable business rejection | Renew or top up. No background retry. |
| Conflicting request key or stale writer | Conflict | Reload current state or deliberately issue a new operation. |
| Temporary dependency failure | Retryable unavailable response or paused turn | Retry within the deadline under the same business identity. |
| Unknown exception | Generic internal failure with trace ID | Alert, inspect sanitized evidence and reconcile uncertain writes. |

## AI and voice

### Model execution

Use Pydantic AI for structured agents and provider SDKs behind dedicated adapters for specialized streaming or low-level calls. The interview engine owns progression and recovery. No orchestration framework owns the business lifecycle.

| Responsibility | Owner |
| --- | --- |
| Provider connectivity, deadlines, cancellation, streaming primitives and usage metadata | Shared AI provider library |
| CV extraction instructions and accepted schema | Profiles with its CV worker |
| Selection of interview type, configuration and allowed topics | Training |
| Interviewer dialogue, live adaptation and provisional evaluation | Runtime |
| Evidence checks, report generation policy and appeal review | Assessment |
| Task generation, grading policy, readiness and reassessment | Learning |

Each owner controls its prompts, structured outputs, tools and fallback decisions. Configure primary model and permitted fallback per operation. Record model and prompt versions, evidence references, pricing version, deadlines, output limits and actual usage. Share one retry budget across layers. Treat external content and model responses as untrusted input. Deterministic code controls access, balances and final state transitions.

Use internal tools and prepared materials during live interviews. External research is allowed during preparation and reporting. Defer judgment on an uncertain answer until verification. A model outage, missing evidence or disputed fact cannot automatically become an incorrect answer.

### Voice and text

Start with WebSocket control events and binary audio for the pilot. Compare WebRTC under equivalent network and device conditions before choosing production media transport. Both channels converge on the same confirmed turn, assistance and scoring rules.

- Receive input independently of outgoing generation. Bound audio queues and propagate cancellation. On interruption stop playback, invalidate the old generation, cancel synthesis and ignore stale chunks.
- Keep audio transient across the browser, Runtime, providers, debugging tools and failure capture. Verify provider retention controls before releasing live speech. Preserve only authorized transcript and application records.
- Treat repeat, rephrase, help, skip and requests for thinking time as controls. Strict withholds hints, Flexible responds to requests and Guided may offer help proactively. Attach assistance to the exact question. Equally good independent answers receive slightly more credit than assisted answers.
- For the pilot, allow roughly three seconds of natural silence, evaluate completeness through about eight seconds and check in by about fifteen seconds when an answer still seems unfinished. Respect requests for more time. These are tuning hypotheses, separate from latency objectives.
- Adapt follow-ups and difficulty within the selected scope and remaining time. If the first response has already become audible, avoid silently restarting it through a fallback provider. Make recovery visible and preserve the original question.

Compare interruption delay, time to first audible response, premature turn completion, mobile reconnect, jitter, provider cost and operational complexity. Use comparable synthetic speech samples and consented pilot data under the same retention rules. The production selection remains open.

## Engineering baseline

### Target stack

The following choices apply to the parallel build. A technology decision specifies the supported line or tool. Reproducible builds still require exact patches, package locks, tested image digests and compatibility evidence.

| Area | Adopted baseline | Engineering rule |
| --- | --- | --- |
| Python | CPython 3.14 | Align development, CI and container interpreters. Verify native wheels for database, PDF, AI and audio dependencies on each target architecture. |
| Packaging | uv workspace with one `uv.lock` for new packages | Declare direct dependencies per member. Build each deployable in isolation with only its production dependencies. Keep legacy Poetry environments separate. |
| HTTP and sockets | FastAPI, Uvicorn, HTTPX | Validate at the edge, bound outbound calls and drain active connections during replacement. |
| Validation and settings | Pydantic v2, Pydantic Settings | Validate external messages and settings. Keep domain types independent of transport schemas. |
| Relational storage | PostgreSQL 18, SQLAlchemy 2.x, asyncpg, Alembic | Use asynchronous persistence, separate owner roles and reviewed migrations. |
| Coordination and messaging | Redis, RabbitMQ 4.4, aio-pika | Bound client pools and retries. Test loss of ephemeral state and replay of durable messages. |
| Documents | Private S3-compatible storage | Authorize object access, check versions and reconcile orphan uploads. |
| AI | Pydantic AI and direct provider SDKs | Use structured agents for domain tasks and dedicated adapters for specialized streaming. |
| Speech | WebSocket pilot, then comparison with WebRTC | Freeze the production media transport only after comparable tests. |
| Observability | Structured JSON logs and OpenTelemetry | Propagate trace context through HTTP and messaging. Infra selects collection and storage backends separately. |
| Containers and gateway | Docker, Docker Compose, Nginx | Use Compose for local integration and E2E. Keep the deployed gateway configuration in Infra. |
| Quality and delivery | Ruff Check, Ruff Format, strict mypy, pre-commit, pytest, pytest-asyncio, Hypothesis, Testcontainers, Playwright, GitHub Actions | Pin the tools consistently. Run the required checks before automatic Dev deployment and manual Production promotion. |

### Python conventions

- Use English for code, comments, docstrings, tests, contracts and engineering documentation. Set the line length to 120 characters. Use one Ruff version locally and in CI. Keep legacy Black formatting confined to legacy paths.
- Use `snake_case` for modules, functions and JSON fields, `PascalCase` for classes and `UPPER_SNAKE_CASE` for constants. Name commands with verbs, queries with Get or List, events in the past tense and exceptions with an Error suffix.
- Name a port after its behavior, such as `InterviewJournal`, and a concrete adapter after its technology and role, such as `PostgresInterviewJournal`. Type public functions and ports. Use strict mypy across all new applications, workers and libraries. Keep exceptions narrow and explain them.
- Use standard data classes and enums for domain rules where appropriate. Model wire validation, persistence and business behavior separately when their constraints differ. Avoid duplicate models that merely transpose fields.
- Keep blocking PDF extraction outside the event loop. Bound worker concurrency, audio buffers, database pools and model generations per replica. Propagate cancellation. Close background tasks and network clients during shutdown.
- Preserve the [backend repository conventions](../AGENTS.md). Use `feat/<short-kebab-case>` by default for new task branches. Scope commits to the actual affected application or library using `<type>(<scope>): <Capitalized imperative>`. Split unrelated changes and commit documentation only on explicit request. Frontend and Infra retain their own conventions.

### Configuration and dependency hygiene

Construct typed process-specific settings during startup. Validate required connections, allowed models, credentials, limits and timeouts before accepting traffic. Preserve explicit zero values. Inject required values into domain and application collaborators through constructors. Keep secrets out of source, images, example values, test fixtures containing real credentials, traces and diagnostic dumps.

The root workspace owns tool versions and the compatible dependency graph. Each package must pass tests and import its real entry point without incidental dependencies from sibling packages. A shared library change triggers verification of every affected consumer. Verify frozen installation from a clean checkout. Use separate package environments for legacy adapters during coexistence.

## Privacy and operations

### Data handling

Authenticate the person separately from the active workspace. Restrict internal calls by audience and operation. Require a fresh authorization check for protected downloads, new turns and resume. Apply rate limits to authentication, session creation, uploads and expensive operations. Validate file type, size and extraction results before inference.

Treat CVs, transcripts, appeals, answers and assessment evidence as sensitive. Retain the permitted training history under the applicable workspace policy. Keep raw audio out of storage, broker messages, tracing and logs. Verify provider-side handling independently. On erasure, invalidate pending work, derived projections, caches and permitted exports. A delayed worker result must never restore erased data. Record administrative actions in a restricted audit trail.

### Telemetry contract

Use JSON application logs with an allowlist of safe fields such as timestamp, severity, application, operation, deployment version, duration, outcome, error class and trace ID. Instrument traces and metrics with OpenTelemetry. Recommended propagation uses trace context on HTTP and message headers, linked spans for asynchronous work and separate spans for confirmed turns. Exclude secrets, message bodies, raw validation inputs, CV text, transcripts, access tokens, reset links, prompts and audio.

| Operational question | Signals |
| --- | --- |
| Can candidates converse naturally? | Time to first token, end of speech to first audible output, interruption delay, premature turn completion and speech errors |
| Can a candidate recover? | Active sessions, reconnect success, interrupted turns, rejected stale writes and failed finalization |
| Can results reach Learning? | Queue age, oldest unpublished event, quarantined messages, report duration, failed revisions and projection lag |
| Are customers charged correctly? | Duplicate charges, pending reservations, reconciliation age and compensation counts |
| Is the product sustainable? | Actual and estimated cost per interview, active user and workspace, usage by model and channel, provider failures and retries |

Use bounded metric dimensions such as operation, provider, channel and outcome. Derive per-workspace accounting from authorized records. Keep high-cardinality identities out of metric labels. Select telemetry storage, dashboards and retention in the separate Infra review.

### Failure containment

Separate process liveness, request readiness and an external synthetic training journey. Gateway health alone cannot establish that a session can start. Stop new admissions to draining Runtime instances. Allow bounded completion, preserve the replay position and hand unfinished jobs back to recovery. Mail failure must leave existing reports readable. If a provider fails, preserve confirmed input, avoid a scoring penalty and expose a safe recovery action.

## Verification and delivery

### Required CI protections

Architecture tests must reject forbidden domain imports, cycles, cross-module private imports, access to another module's repositories, provider SDK leakage and direct dependencies from Core on Runtime implementation code. Inspect re-exports as well as direct imports. Verify public schemas across producers and consumers. Static checks alone cannot prove tenant isolation, transaction safety or failure recovery.

| Check | Tool and environment | Evidence required |
| --- | --- | --- |
| Source quality | pre-commit, Ruff Check, Ruff Format, strict mypy | Reproducible checks for every new package. CI reports drift without rewriting files. |
| Domain and application | pytest, pytest-asyncio, deterministic fakes, controlled clock | Observable decisions at public interfaces, including error mapping and cancellation. |
| Invariants | Hypothesis | Exercise sequences of retries, pauses, allowance transitions, corrections and evidence updates. |
| Application integration | Testcontainers with actual PostgreSQL, Redis and RabbitMQ where relevant | Transactions, tenant isolation, publication, recovery and migration compatibility against real dependencies. |
| Contracts | Versioned examples and compatibility checks | HTTP, WebSocket and queue consumers accept supported revisions and quarantine invalid input. |
| AI evaluation | Synthetic, versioned examples and deterministic substitutes | No live provider calls in ordinary CI. Check grounding, assistance, unsupported claims, false penalties, cost and latency in a separate capped live run. |
| End to end | Docker Compose, actual gateway, pinned compatible frontend and Playwright | Run built images and verify user-visible outcomes across processes. Include text and simulated speech. |
| Load and resilience | Controlled test environments and synthetic traffic | Separate idle sockets, text, mixed traffic and simultaneous speech. Measure the MVP peak before the growth scenario. |

### Acceptance scenarios

| ID | Exercise | Required result |
| --- | --- | --- |
| AT-01 | Use Personal and two Corporate spaces from the same account, then switch tabs during an assignment. | Payer and session remain fixed. Other organizations cannot read or fund the session. |
| AT-02 | Request a colleague's transcript as administrator. Remove a member during voice output. | Only authorized summaries are visible. Output stops, new input is denied and history stays with the organization. |
| AT-03 | Race two requests for the last unit and retry the winning request. | One reservation and one authorized admission. A changed payload under the same key conflicts. |
| AT-04 | Fail before the first answer, then separately after it. Deliver completion before the first-answer message. | Correct release or settlement, no duplicate charge, and separate actual cost records. |
| AT-05 | Drop a socket during generation, take over on another replica and let a stale generation finish. | One committed turn, no stale write, old deltas discarded and the same reservation reused. |
| AT-06 | Interrupt speech, pause, ask for a hint in each mode and submit a technically uncertain answer. | No phantom answer or automatic penalty. Record permitted assistance and defer uncertain evaluation. |
| AT-07 | Stop Runtime after terminal commit, interrupt the broker and replay delivery. | One logical completion, a recoverable report job and no false report-ready notification. |
| AT-08 | Complete two sessions, generate practice for the earlier one, approve an appeal and deliver revisions out of order. | Correct source session, preserved originals, one effective contribution and recalculated permitted views. |
| AT-09 | Retry a question, then solve a fresh question without assistance and switch goals. | Distinct attempts. Independent evidence transfers across relevant goals only within the originating workspace. |
| AT-10 | Reuse a pooled connection across tenants, erase a CV and deliver a delayed extraction. | No cross-tenant read or resurrected document. Synthetic sensitive markers never appear in telemetry. |
| AT-11 | Install each package and start each built image with only its declared runtime dependencies. | Entry points load, migrations complete once per owner, health checks and the external training smoke test pass. |
| AT-12 | Run the voice pilot with both media transports, impaired networks and provider failures. | Comparable latency, recovery, cancellation, privacy and cost evidence supports a production transport decision. |

### Release policy

1. **Pull request.** Check dependency locks, formatting, types, architecture, unit and property tests, deterministic AI behavior, affected integration suites and contract compatibility.
2. **Build.** Create production-only, non-root images with pinned builders and reviewed base images. Record immutable digests and dependency inventories. Start images and check readiness. A successful build alone is insufficient.
3. **Integration.** Apply migrations to fresh and representative previous schemas. Exercise real gateway routes and the supported client against the candidate images in Compose. Include restart, reconnect and deduplication.
4. **Dev.** Automatically deploy passing changes from the designated integration branch. Record the exact application, contract, schema, frontend and gateway revisions. Run a synthetic post-deployment check.
5. **Production.** Require manual approval. Promote the tested digests. Run compatible migrations once per owner, drain replaced processes and verify availability, tenant isolation, accounting and report delivery. Revert application versions only while schemas and contracts remain compatible.

## Existing system and migration

**Decision A.** Build the new architecture alongside the existing applications and reuse verified behavior selectively. The earlier checkout at `6f1f164` plus local changes informed the assessment. Historical observations below require revalidation before migration. They describe the inspected source, not a live deployment.

| Existing area | Reuse candidate | Compatibility question for stage C |
| --- | --- | --- |
| User Management | Identity, membership, token handling, SQL transactions and outbox patterns | Which models and permissions depend on recruitment? Can a single workspace operation bind narrowly scoped repositories? |
| Interview | Planner, journal folding, ordering, recovery tests and error mapping | Can a training grant replace an employer attempt without silently changing old clients? Can completion and publication intent survive the same failure? |
| Practice | Exercise validation, grading, learning history and scheduling | Can every plan resolve an exact authorized report revision without reading another owner's MongoDB documents? |
| Analyze | PDF validation, parsing and typed CV results | Can analysis requests survive process death after upload? Can outdated results be ignored? |
| Notification | Provider adapters, preferences and retries | Which local message types are still read? Can logs and delivery retries avoid exposing sensitive input? |
| Shared libraries | Versioned messages, token primitives and provider-independent utilities | Which shared types belong privately to an owner? Can every new package install independently? |
| Frontend and Infra | Training journeys and gateway deployment | Do browser, gateway and Runtime agree on route, handshake, controls and reconnect cursor? |

The implementation gap analysis (`mvp-gap-analysis.md`) records the historical mismatch between the personal client, employer attempt protocol and embedded Practice report reader. Treat the CV contract (`cv-contract.md`) and frontend contract notes (`frontend-api.md`) as compatibility inputs. Recheck the WebSocket runbook (`runbooks/ws-sticky-sessions.md`) against the actual journal and recovery code before using it operationally.

**Migration constraints.** The inspected legacy projects have separate Poetry locks and incompatible pinned AI SDK ranges. Keep them outside the new uv workspace until each dependency set is reconciled. The earlier Compose and CI configurations referenced PostgreSQL 12 and RabbitMQ 4.1. Validate upgrades independently of application refactoring. Compare MongoDB and PostgreSQL journal ordering, duplicate handling, replay and report history before switching writers.

Recommended cutover safeguards include additive schemas, resumable backfills, reconciliation by workspace and source identity, a single authoritative writer per fact, tested restore and rollback procedures, and a compatibility window for old readers. Preserve migration history and retention obligations. Retire a route, queue, collection or application only after checking consumers and stored data. This specification does not authorize removal, production deployment or an irreversible migration.

## Open decisions

| Topic | What remains to decide | Evidence needed |
| --- | --- | --- |
| Pricing and funding | Customer units, allowance quantities, renewal boundaries, top-up priority, exact compensation formula and payment provider | Commercial policy, cost samples and failure scenarios |
| Enrollment and assignments | Enabled login options, pilot code rules, assignment attempt limits, expiration and abandonment windows | Product and access-policy review |
| Evaluation | Scoring weights, assistance adjustment, readiness thresholds, appeal deadlines and minimum curated task coverage | Calibrated examples and reviewed evaluation results |
| AI and voice | Provider and model selection, deadlines, retry budgets, production media transport and microphone fallback | Quality, latency, cost and retention comparisons |
| Privacy | Exact retention periods, erasure timing, audit access and permitted organizational progress fields | Approved data-handling policy and end-to-end retention checks |
| Operations | SLOs, alert thresholds, telemetry storage, dashboards and production orchestration | Pilot measurements, infrastructure review and operating budget |
| Compatibility | Exact package patches, image digests, migration sequence, MongoDB bridge and retired legacy contracts | Clean builds, restore rehearsal, consumer inventory and stage C review |

## Decision register

Each row links an accepted choice to its governing section. The acceptance IDs refer to the [verification scenarios](#acceptance-scenarios). Open parameters do not reopen the decisions listed here.

| Stage | Accepted choice | Governing section and evidence |
| --- | --- | --- |
| A · Product | Personal and Corporate launch together as training. One user may join multiple logical organizations. Selected members receive sponsored access. No real hiring. | [Product](#product-and-scope), [access](#workspace-contract), AT-01–02 |
| A · Product behavior | CV, vacancy, role, technology and adaptive training. Text and voice. Assigned results, separate profiles, organizational history after departure and recurring allowance with top-ups. | [Training](#training-lifecycle), [learning](#assessment-and-learning), [usage](#subscription-and-usage), AT-01–09 |
| A · System | Production-oriented SaaS designed from first principles. Hybrid Core, Runtime and workers. Practice in Core. Shared AI clients. Approved load scenarios. | [System](#system-architecture), [capacity](#capacity-assumptions), AT-11–12 |
| A · Data and transition | Shared workspace-scoped storage, PostgreSQL target, separate MongoDB assessment and parallel replacement with selective reuse. | [Persistence](#persistence-and-transactions), [migration](#existing-system-and-migration), AT-10–11 |
| B · Organization | One backend monorepo. Capability-first vertical slices, strategic DDD with selective tactical patterns, proportional structure and inward dependencies. | [Code](#code-and-dependencies), architecture checks |
| B · Contracts | Meaningful ports, lightweight CQRS, public module calls, events and automated enforcement of dependency and compatibility rules. | [Module rules](#module-rules), [contracts](#contracts-and-delivery), AT-07–08 |
| B.2 · Ownership | Eight Core modules. Runtime owns the journal. Core owns admissions, funding and reports. One database with owner schemas and separate Runtime rights. | [Owners](#eight-core-modules), [PostgreSQL](#postgresql-ownership), AT-03–05 |
| B.2 · Execution | One outer transaction, explicit composition, FastAPI injection at the transport edge and Protocol by default. | [Composition](#composition-and-lifetime), [transactions](#transaction-boundary), AT-03–04 |
| B.2 · Policies | First-answer charging, compensation support, immediate revocation, locked assignment parameters and four distinct retry or review actions. | [Usage](#subscription-and-usage), [configuration](#configure-the-interview), [corrections](#reports-and-corrections), AT-02–09 |
| B.3 · Stack | Python 3.14 and uv, approved application and infrastructure stack, Pydantic AI with direct SDKs, WebSocket pilot and WebRTC comparison. | [Stack](#target-stack), [voice](#voice-and-text), AT-11–12 |
| B.3 · Operations | Structured JSON and OpenTelemetry with storage deferred. Ruff, strict mypy, pre-commit, pytest, Hypothesis, English and 120 columns. | [Python](#python-conventions), [telemetry](#telemetry-contract), AT-10 |
| B.3 · Delivery | Testcontainers for integration, Compose for E2E, automated Dev and manual Production promotion. | [CI](#required-ci-protections), [release](#release-policy), AT-11 |
