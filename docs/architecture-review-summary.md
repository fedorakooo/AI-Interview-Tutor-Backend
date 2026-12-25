---
type: Document
description: December architecture review and original decision register D1 through D26
status: done
---

# Architecture Review Summary: AI Interview Tutor Backend

**Session date:** 2026-12-15
**Scope:** Backend architecture of the AI Interview Tutor platform (Backend, Frontend and Infra repositories)
**Method:** Architecture review based on the `improve-codebase-architecture` skill, plus a "grill-me" interview with four rounds in Stage A and one round in Stage B (Stage B round 5 is only partly answered in the source)
**Status:** Architecture proposals are **not approved** as a final decision. No project code was changed during the review.

> **Update 2026-12-16.** The text below describes the state at the time of the review. Later changes are added as dated notes:
>
> - Round 5 is closed: all its recommendations were accepted as R1. See [section 11.1](#111-round-5-status).
> - `practice-service` was removed in commit `fad47eb`. Its replacement is planned as two features written from scratch: quizzes (R6, R23) and practice with code execution (R24), both after the MVP.
> - Current decisions R1-R32 are in [section 2 of the migration plan](migration-plan.md#2-принятые-решения), with details in [`docs/adr/`](adr/).

---

## 1. Purpose

The goal of the review was to answer three questions:

1. Is the current architecture of the backend justified?
2. Which architecture should the project follow, based on the MVP, the specifications and the product decisions made during the interview?
3. How should the code be organised inside the chosen system architecture?

The review was done in two stages:

| Stage | Question | Status |
|---|---|---|
| A | Which system architecture (monolith, microservices, hybrid)? | Recommendation discussed, decisions taken (round 4) |
| B | Which internal code architecture (Layered, Clean, Hexagonal, Vertical Slice, DDD, CQRS)? | Recommendation made, round 5 mostly unanswered |
| B.2 | Detailed internal design (ORM, Unit of Work, transactions, DI, AI agents, events, exceptions, tests) | Not started |
| C | Mapping the target architecture onto the existing code and a migration plan | Not started |

---

## 2. Sources analysed

**Project documents**

| Document | Role in the analysis |
|---|---|
| `docs/PRD.md` | Main product requirements, preparation scenarios, quality criteria |
| `docs/candidate-beta-spec.md` | AI behaviour, user scenarios, voice interviews, learning |
| `GLOSSARY.md` | Domain model and terminology (updated during the review with both subscription models) |
| `docs/functional-specification.md` | Organisations, access rights, audit, event-processing reliability. Describes employer screening, which was later reduced in scope |
| `docs/mvp-gap-analysis.md` | Gaps between requirements and implementation |
| `docs/mvp-cleanup-audit.md` | Previous decisions and existing dependencies |
| `PROJECT_TOPICS.md` | Technologies and architectural approaches in use |
| `docs/medium-article.md` | Original justification of the architecture |
| Frontend `STEP.md` | Client scenarios and expected contracts |
| Infra `README.md` | Deployment, routing and integration |
| `interview-service/AGENTS.md` | Strict Clean Architecture rules already used by the Interview service |

**Code**

- Five independently deployable backend applications: `user-management-service`, `interview-service`, `analyze-service`, `notification-service`, `practice-service`, plus `shared_models`. (**2026-12-16:** `practice-service` was removed in `fad47eb`; four applications remain.)
- Frontend WebSocket hook and voice input component.
- Tests of each service.

**Note:** The source conversation links to HTML reports stored under `/tmp/` and to files under `/home/aliaksandr/...`. These paths are not part of this repository and are not reproduced here.

> **Update 2026-12-16: lost documents.** These documents from the table above are considered lost: `docs/PRD.md`, `docs/candidate-beta-spec.md`, `docs/functional-specification.md`, `docs/mvp-gap-analysis.md`, `docs/mvp-cleanup-audit.md`, `PROJECT_TOPICS.md`, `docs/medium-article.md` and the Frontend `STEP.md`. The runbook `docs/runbooks/ws-sticky-sessions.md` cited in section 7.2 is lost too.
>
> They were searched for by file name in the working trees and the git history of the Backend, Frontend and Infra repositories, including all local and fetched remote branches, stashes, reflogs and dangling commits. No version was found. Copies outside these repositories were not searched for.
>
> The `GLOSSARY.md` used in the review was not found either; the current [GLOSSARY.md](../GLOSSARY.md) was created anew on 2026-12-16. MVP behaviour is now defined by the [MVP specification](mvp-spec.md).

---

## 3. Product decisions (grill-me rounds 1–3)

### 3.1 Product scope

| Topic | Decision |
|---|---|
| Product | **Personal + Corporate** subscription models in one multi-tenant SaaS platform |
| Goal | Production-ready SaaS, limited to MVP needs at the start |
| Design approach | Design from scratch, independently of the existing implementation |
| Nature of the product | An **interview trainer** that simulates technical interviews. A real hiring process (vacancies, candidate invitations, hiring decisions, recruitment pipeline) is **not** part of the current delivery |

### 3.2 Platform and isolation model

| Topic | Decision |
|---|---|
| Corporate cluster | A **logical Organization (Tenant)** inside the shared platform, with its own users, roles, data and subscription |
| One account, several spaces | One user account can have a personal space and any number of organisation spaces, each with independent roles |
| Personal features for employees | Optional, enabled by the organisation |
| Candidate access | Not defined as a hiring flow. Organisation-invited participants are out of scope for the current delivery |
| Data separation | Strict. The employer does not see personal training history. Personal results do not affect corporate assessment. The corporate report belongs to the organisation. The candidate gets only feedback the employer allows |
| Subscription model | Like Claude / Claude Code: the user explicitly switches the active space. Limits, data and access rights are isolated. **No automatic fallback** to the personal subscription when the corporate quota is exhausted |
| MVP scope | Both Personal and Corporate, each with one complete user scenario |

### 3.3 Functional scope

| Topic | Decision |
|---|---|
| Training types | Simulated technical interview based on: CV, job description, chosen specialty, specific technology, adaptive interview based on previous results |
| Single engine | All five scenarios use one interview mechanism |
| Corporate administration | MVP: admin can assign training interviews and see their results. Target: custom programmes, evaluation criteria and progress tracking |
| Visibility of employee data for admin | MVP: statistics, progress and results of assigned training only. Full history, transcripts, CVs and AI reports are not visible |
| Knowledge Profile | Independent per Workspace. Optional transfer of achievements between spaces may be considered later |
| Pricing | Subscription with periodically renewed usage limits and the option to buy extra volume (user-facing, like Claude). Internal **credits** for cost accounting (LLM, STT, TTS, CV analysis) |
| Interview formats | Text and voice in MVP. Interactive code editor is a later extension |
| Employee leaves organisation | Loses access to the corporate Workspace. Corporate history stays with the organisation according to retention policy. Personal Workspace continues. No automatic transfer of corporate data |

### 3.4 Load targets (design guidelines, not measured requirements)

| Metric | MVP | Target scale |
|---|---|---|
| Registered users | 1,000 | 100,000 |
| Organisations | 10 | 1,000 |
| Concurrent interviews | 20 | 1,000 |
| Interviews per day | 200 | 10,000 |

Derived estimates (assuming an average interview of 30 minutes):

| Metric | MVP | Target scale |
|---|---|---|
| Interview hours per day | 100 | 5,000 |
| Average concurrent load | 4.2 | 208.3 |
| Peak load | 20 | 1,000 |

These are calculated design targets. **Performance of the current implementation under this load has not been measured.** The most resource-intensive parts are expected to be LLM inference, speech recognition (STT), speech synthesis (TTS), streaming audio processing, detailed report generation, and CV and learning material analysis. Registration, organisation management, interview history and most administrative operations have a much lighter profile. This is the main argument for independent scaling of the AI part.

---

## 4. Stage A: System architecture

### 4.1 Options compared

| Option | Assessment in the review |
|---|---|
| **A. Modular Monolith** | Excellent for MVP. Simple transactions, low operating cost, easy local development. Limitation: HTTP and voice sessions scale together, and heavy operations can affect other features |
| **B. Microservices** | Not justified for the MVP. Distributed transactions, versioned contracts, complex testing and CI/CD and observability load. Example given: a corporate training start touches ten steps (user, membership, access, assignment, subscription, usage reservation, knowledge profile, CV context, session creation, interview start). Too fine a split turns this into a distributed business process with compensation logic |
| **C. Hybrid** (Modular Monolith + Interview Runtime + Workers) | **Recommended and approved** (round 4, Q1 = C) |

### 4.2 Approved target architecture: Hybrid

```
Web Application
      │
      ▼
 API Gateway
      │
 ┌────┴──────────────────────────┐
 ▼                               ▼
Platform Core               Interview Runtime
(modular monolith)          (independent app)
Identity, Workspaces,       WebSocket, voice streaming,
Memberships, Subscriptions, turn management, AI interviewer,
Usage & Credits, Assignments, session recovery, live evaluation
Knowledge, Practice, Reports
      │                               │
      └───────────────┬───────────────┘
                      ▼
                  RabbitMQ
                      │
       ┌──────────────┼──────────────┐
       ▼              ▼              ▼
  CV Analysis   AI Processing   Notifications
    Worker        Workers          Worker
```

Key characteristics:

- **Platform Core** is a modular monolith. Business transactions (membership and subscription checks, usage reservation, knowledge profile update) stay local and atomic.
- **Interview Runtime** is a separate application because it has long-lived connections and a different load profile.
- **Workers** handle asynchronous work: CV analysis, report generation, practice generation, notifications.

> **2026-12-16:** Practice in this diagram and list is a target, not existing code: `practice-service` was removed in `fad47eb`. The planned Core module is `learning`.

### 4.3 Technology stack

| Technology | Recommendation | Rationale |
|---|---|---|
| Python | Keep | Main language stack |
| FastAPI | Keep | HTTP and WebSocket |
| PostgreSQL | Keep | Transactional business data. Target database for all business data |
| Redis | Keep | Temporary state, coordination, rate limiting |
| RabbitMQ | Keep | Background jobs, retries, events |
| MongoDB | **Reconsider** | Currently used for the interview journal and documents. Decide after cost and requirements analysis. Target architecture (round 4, Q3 = A) favours PostgreSQL with JSONB, while migration of the existing project (round 4, Q3 = C) keeps both until a comparison study is done |
| S3 | Keep | CVs and files |
| Nginx | Keep | HTTP and WebSocket routing |
| Docker Compose | Keep | Local development and initial deployment |
| Kubernetes | Defer mandatory use | Depends on operational requirements |
| Vector database | Only if needed | Depends on search over learning materials |
| Kafka | Do not introduce | No confirmed requirement |
| Service mesh | Do not introduce | Excessive operational complexity |

### 4.4 Disposition of current services

| Current service | Recommendation | Target location |
|---|---|---|
| `user-management-service` | Evolve; too broad for its name | Platform Core |
| `interview-service` | Keep as an independent application with strict domain isolation | Interview Runtime |
| `analyze-service` | Keep as an asynchronous handler | CV Analysis Worker |
| `notification-service` | Keep as an independent notification handler | Notification Worker |
| `practice-service` | Keep the implementation; integrate into Core. Earlier it was excluded from the employer demo; that exclusion applies only to the corporate demo | Practice module of Platform Core. **2026-12-16:** no longer applies, the service was removed in `fad47eb`. Quizzes will be written from scratch in Core (R6) |
| `shared_models` | Limit to inter-service contracts | Contracts library |

### 4.5 Data isolation

| Topic | Decision (round 4) |
|---|---|
| Isolation of organisation data | Shared PostgreSQL with logical isolation by `workspace_id`. Row-Level Security added where justified (round 4, Q2 = A) |
| Practice placement | Business module of Platform Core with separate AI workers (round 4, Q4 = B). Reason: tightly coupled with Knowledge Profile, progress, goals and training results. **2026-12-16:** the service was removed in `fad47eb`. Quizzes do not change the Knowledge Profile (R23) |
| AI integrations | Shared library of provider integrations. Domain AI agents belong to their modules (round 4, Q5 = B). AI Gateway may be considered later if centralised routing, complex budgeting or independent scaling is needed |
| Migration strategy | Build the new architecture **in parallel**, reusing proven logic after compliance checks (round 4, Q6 = B). Existing authorisation, audit logging, CV processing, AI evaluation and infrastructure should be reused after verification |

### 4.6 Target data ownership

| Data | Owner |
|---|---|
| User account | User |
| Security settings | User |
| Subscription | Workspace |
| Limits | Workspace |
| CV | Workspace + User |
| Knowledge Profile | Workspace + User |
| Interview session | Workspace + User |
| Practice history | Workspace + User |
| Corporate assignment | Workspace + Member |
| Corporate analytics | Workspace |

When the active Workspace changes, a session that is already in progress keeps its original context, owner and funding source.

---

## 5. Stage B: Internal architecture

### 5.1 Approaches compared

| Approach | Question it answers | Verdict for this project |
|---|---|---|
| Layered | How to split technical responsibility? | Fine for simple local scenarios and small workers. Not recommended as the main structure of Platform Core (responsibility spreads across directories, logic leaks into HTTP handlers and repositories) |
| Clean Architecture | In which direction should dependencies point? | Keep the dependency rule. Apply full layering only to complex domain modules |
| Hexagonal (Ports and Adapters) | How to isolate business logic from external technology? | Use on significant external dependencies (see 5.4). Not required for every class |
| Vertical Slice | How to organise code around features? | **Recommended** as the main way to structure application scenarios in Platform Core |
| DDD | How to model the domain? | Strategic DDD for the whole platform. Tactical DDD only for complex invariants |
| CQRS | How to separate reads and writes? | Lightweight: separate commands and queries, one PostgreSQL. Full CQRS with separate read stores is not justified now |

### 5.2 Recommended combination

| Decision | Purpose |
|---|---|
| Strategic DDD | Define the domain modules |
| Vertical Slice | Organise functional scenarios |
| Clean Architecture | Control dependency direction |
| Hexagonal | Isolate infrastructure and external dependencies |
| Tactical DDD | Implement complex business rules |
| Lightweight CQRS | Separate reads from writes |
| Deep modules | Keep interfaces small relative to behaviour, keep changes local |

Round 5 Q1 recommendation: **option B** (DDD + Vertical Slice + selective Clean and Hexagonal). Source answer: `1.`, no explicit choice visible. See section 11.

> **2026-12-16:** option B was accepted as part of R1.

### 5.3 Bounded contexts (preliminary)

| Bounded context | Responsibility |
|---|---|
| Identity | User, authentication, security |
| Workspace | Organisations, membership, roles, access |
| Billing | Subscriptions, plans, limits, credits |
| Candidate Profile | Experience, preferences, CV, career goals |
| Training | Assignment, configuration and launch of training |
| Interview | Conduct of interview and state management |
| Assessment | Evaluation, evidence, reports, appeals |
| Learning | Knowledge Profile, Practice, reassessment |
| Notification | Preferences and delivery of notifications |

Some contexts may be merged or refined during detailed modelling.

> **2026-12-16:** Practice in the Learning context has no existing code: `practice-service` was removed in `fad47eb`.

### 5.4 Ports for Hexagonal architecture

Ports to introduce where external variability is real:

| Port | Possible adapters |
|---|---|
| LanguageModel | OpenAI, Anthropic, Gemini, local model |
| SpeechRecognizer | Different STT providers |
| SpeechSynthesizer | Different TTS providers |
| InterviewJournal | MongoDB, PostgreSQL, in-memory (test) |
| ObjectStorage | S3, MinIO, LocalStack |
| EmailDelivery | SES, SMTP, fake |
| PaymentProvider | Real provider, test implementation |
| Clock | System clock, fake clock |

Anti-pattern noted: an interface such as `IUserNameFormatter` over `name.strip()` with no alternative behaviour adds no value.

Good example in the existing code: `IInterviewEventRepository` (interface), MongoDB implementation, and in-memory fake in `tests/fakes/repositories.py`. The interface hides event ordering, sequence uniqueness, storage details and write conflicts, so the storage can be replaced after equivalence checks. This is an example of a **deep module**.

### 5.5 Vertical Slice layout example

```
src/
├── workspaces/
│   ├── create_workspace/   (endpoint.py, handler.py, schemas.py)
│   ├── add_member/
│   ├── change_member_role/
│   └── deactivate_member/
├── subscriptions/
│   ├── subscribe/
│   ├── cancel_subscription/
│   └── change_plan/
├── training/
│   ├── assign_interview/
│   ├── start_interview/
│   └── get_results/
└── practice/
    ├── generate_plan/
    ├── submit_answer/
    └── get_progress/
```

> **2026-12-16:** `practice/` above is only a layout example. `practice-service` was removed in `fad47eb`.

Rule: a small scenario may be a single file. Creating three files and a directory per action is not required.

Main risk: duplicated business rules between slices. Example: `add_member`, `change_member_role`, `deactivate_member` and `assign_interview` all need an admin permission check. The existing `organization_use_cases.py` performs the check inline in `add_member`, while role change and deactivation use `_require_active_admin`. The recommended fix: keep slices independent but centralise the shared access rule.

### 5.6 Tactical DDD: example aggregates

**Billing**

- `Subscription`: Plan, BillingPeriod, Allowance, SubscriptionStatus
- `UsageReservation`: WorkspaceId, OperationId, ReservedAmount, ReservationStatus
- Rules: one request must not charge a user limit twice; reservation cannot exceed available volume; personal credits are not used for corporate training; redelivered messages must not create a second charge.

**Interview**

- `InterviewSession`: Participants, Configuration, CurrentStage, Turns, Evidence, SessionStatus
- Rules: a hint is not an independent answer; reconnection does not create a new session; a repeated answer must not be evaluated twice; a technical pause must not lower the score.

**Learning**

- `KnowledgeProfile`: WorkspaceId, UserId, SkillEvidence, KnowledgeLevels, ImprovementHistory
- Rules: knowledge level is confirmed by evidence; completing study material alone does not confirm a skill; corrected assessments must update dependent results; evidence can move between goals within one Workspace.

### 5.7 Lightweight CQRS

| Commands | Queries |
|---|---|
| StartInterview | GetInterviewHistory |
| AssignInterview | GetAssignedInterviews |
| ReserveUsage | GetRemainingAllowance |
| SubmitAnswer | GetInterviewTranscript |
| SubmitAppeal | GetInterviewReport |
| UpdateKnowledgeProfile | GetKnowledgeDashboard |
| AddWorkspaceMember | ListWorkspaceMembers |

- One PostgreSQL database.
- Separate handlers for commands and queries.
- Read models optimised for queries.
- Shared authorisation rules.
- No mandatory mediator.
- No separate read and write databases at this stage.

Queries do not need to rebuild a rich aggregate when access is already safely limited to the organisation. Commands must enforce business rules and change state atomically.

### 5.8 Internal structure of modules

Complex module (example: Billing):

```
billing/
├── domain/         (subscription, allowance, reservation, policies, events, errors)
├── application/    (reserve_usage, settle_usage, release_usage, change_plan, get_balance, ports)
├── adapters/       (postgres, payments, messaging)
├── api/            (routes, schemas)
└── public.py       (module public interface)
```

Simple module (example: notification preferences): `preferences.py`, `update_preferences.py`, `get_preferences.py`, `repository.py`, `routes.py`. No extra directories for one DTO, one exception or one interface.

Adaptive rule: structural complexity should match behavioural complexity.

### 5.9 Module interaction rules (proposed)

- Modules call each other through **public Python interfaces** for synchronous operations.
- Independent downstream effects use **domain events**.
- Direct access to another module's repositories or tables is forbidden.
- Local transactions are preserved within a module.

### 5.10 Abstraction policy (proposed)

| Rule | Recommendation |
|---|---|
| One class per file | Only when needed |
| Interface for each use case | Not required |
| Interface for external dependency | Yes, when the contract is meaningful |
| Separate mapper per model | Only for real transformation |
| Repository per table | Not required |
| Repository for complex aggregate | Yes |
| DTO for public contract | Yes |
| Domain entity for each ORM object | Not required |
| Domain free of infrastructure dependencies | Yes |
| Dependency injection | Yes |
| Mandatory DI framework | No |
| Line-count limit per class | Treat as a signal to analyse, not a rule |

### 5.11 Architecture tests (proposed for CI)

1. No infrastructure imports in Domain.
2. No circular dependencies.
3. No access to internal implementations of neighbouring modules.
4. No access to another module's repositories.
5. AI SDK is isolated behind the provider library.
6. Platform Core has no dependency on Interview Runtime implementation.
7. Compatibility of inter-process contracts.

Source answer for round 5 Q7 was not given explicitly; recommendation is to approve the full set.

> **2026-12-16:** the full set was accepted as part of R1.

---

## 6. Approved decisions register

| # | Area | Decision | Source |
|---|---|---|---|
| D1 | Product | Personal + Corporate in one multi-tenant SaaS | Round 1 Q1 |
| D2 | Goal | Production-ready SaaS, MVP-limited | Round 1 Q2 |
| D3 | Design basis | From scratch, independent of existing code | Round 1 Q3 |
| D4 | Work order | Stage A (system) → Stage B (internal) → Stage C (migration) | Round 1 Q4 |
| D5 | Corporate unit | Logical Organization (Tenant) | Round 2 Q1 |
| D6 | Multi-space users | One account, several spaces | Round 2 Q2 |
| D7 | Personal features for employees | Optional, enabled by organisation | Round 2 Q3 |
| D8 | Candidate registration | Not in scope (no hiring flow) | Round 2 Q4, clarified |
| D9 | Data isolation | Strict, Claude Code-like separation | Round 2 Q5 |
| D10 | MVP scope | Both models, one complete scenario each | Round 2 Q6 |
| D11 | Load targets | Adopted as design guidelines | Round 2 Q7 |
| D12 | Training types | Five CV/vacancy/specialty/technology/adaptive scenarios through one engine | Round 3 Q1 |
| D13 | Corporate admin MVP | Assign training, see results | Round 3 Q2 |
| D14 | Admin data visibility | Statistics, progress, assigned results only | Round 3 Q3 |
| D15 | Knowledge Profile | Independent per Workspace | Round 3 Q4 |
| D16 | Pricing | Renewable limits + top-ups (user); internal credits (cost) | Round 3 Q5 |
| D17 | Interview formats | Text and voice in MVP | Round 3 Q6 |
| D18 | Employee departure | Loses corporate access; corporate history retained per policy; no automatic transfer | Round 3 Q7 |
| D19 | System architecture | Hybrid: Modular Monolith + Interview Runtime + Workers | Round 4 Q1 |
| D20 | Data store isolation | Shared PostgreSQL, `workspace_id`, RLS where justified | Round 4 Q2 |
| D21 | Database (target) | PostgreSQL as primary store, including JSONB and interview journal | Round 4 Q3 (A) |
| D22 | Database (migration) | Keep PostgreSQL and MongoDB until comparison study. **2026-12-16:** superseded by R7, [ADR-0002](adr/0002-replace-mongodb-with-postgresql.md) | Round 4 Q3 (C) |
| D23 | Practice placement | Platform Core module with separate AI workers. **2026-12-16:** `practice-service` was removed in `fad47eb`; see R6, R23 and R24 | Round 4 Q4 |
| D24 | AI integrations | Shared provider library; domain agents in modules; AI Gateway deferred | Round 4 Q5 |
| D25 | Migration strategy | Build new architecture in parallel, reuse proven logic | Round 4 Q6 |
| D26 | Internal architecture | DDD + Vertical Slice + selective Clean and Hexagonal (recommended; answer not explicit). **2026-12-16:** accepted as R1 | Round 5 Q1 (pending) |

Recommendations from round 5 that were not explicitly confirmed in the source are listed in section 11. **2026-12-16:** they were all accepted as R1.

---

## 7. Findings: problems identified

Priority reflects the review's assessment. "Static" means found by reading code, not reproduced at runtime.

### 7.1 From the first system-level review

| Priority | Problem | Evidence | Status |
|---|---|---|---|
| High | Possible loss of a CV analysis task between a PostgreSQL transaction and RabbitMQ publish | Dual write without outbox | Static finding |
| High | Starting Nginx depends on Practice, although the specification excludes Practice from the employer demo | Infra dependency | Static finding; the scope point applies to the corporate demo only. **2026-12-16:** obsolete, the service was removed in `fad47eb` and the current Infra has no such dependency |
| Medium | Interview recovery differs between reconnection and resend of an answer | Behaviour comparison | Static finding; expected behaviour must be verified |

### 7.2 From the internal review (Stage A follow-up and Stage B)

| Priority | Problem | Evidence | Status |
|---|---|---|---|
| High | **Incompatible interview contracts.** Frontend WebSocket uses the personal connection model. Backend WebSocket expects employer assessment and checks a corresponding feature flag | `use-interview-socket.ts` (line 163) vs `interview.py` (line 159) | Static finding |
| High | **Practice depends on Interview's internal storage.** Practice context reader reads the sessions collection directly and expects an embedded report. Assessment repository stores separate documents by `attempt_id` | `context_reader.py` (line 69); `assessment_repository.py` (line 20) | Static finding; data ownership violation. **2026-12-16:** `practice-service` was removed in `fad47eb`. Quizzes must not read Interview Runtime data (plan step 6.2) |
| High | **Voice architecture does not match requirements.** Frontend voice input works as one-shot dictation. Backend waits for full answer processing before reading the next message, so interruption of generation is not possible | `voice-input-toggle.tsx` (line 59); `interview.py` (line 188) | Static finding |
| Medium | **Outdated architecture documentation.** WebSocket runbook describes LangGraph checkpoints and `resume_session_id`. Current `InterviewSessionService` restores state through the event journal | `docs/runbooks/ws-sticky-sessions.md`; `interview_session_service.py` (line 85) | Static finding |
| Medium | **Quota race condition in Practice.** Counter is incremented in memory, reset happens in the repository, and saving is separate. Concurrent requests may lose one decrement | `quota_service.py` (line 12); `plan_use_cases.py` (line 33); `repositories.py` (line 189) | Code reading only; concurrent scenario **not reproduced**. **2026-12-16:** `practice-service` was removed in `fad47eb`. The new limits are covered by [ADR-0005](adr/0005-interview-limits-and-internal-credits.md) |
| Medium | **Duplicated models in Notification.** Reset-password use case, mapper, domain entity and local model coexist. The working path uses `shared_models` directly. No other representations found in sources and tests | `notification-service/src/...` | Candidate for simplification after compatibility check |
| Medium | **Duplicated authorisation rule in Organisations.** Admin check is inline in `add_member` and separate in role change and deactivation (`_require_active_admin`) | `organization_use_cases.py` (line 37) | Static finding |

### 7.3 Over-engineering risks (not defects)

- A full use case → interface → repository → ORM → domain → mapper → DTO chain for a simple list query adds cost to each change without adding value.
- Strict one-interface-per-class rules in the current Interview service may be too heavy outside complex domains.

---

## 8. Verification performed

### 8.1 Test results (selective, existing code)

| Test set | Result |
|---|---|
| Interview: architectural constraints and domain services | 82 passed |
| User Management: Organisation use cases | 3 passed |
| Practice: Core and Worker use cases | 21 passed (**2026-12-16:** these tests were removed with the service in `fad47eb`) |
| Analyze: CV analyze use case | **Collection error**: test imports `src.agent.errors.cv_parser`, which does not exist; the current code has `src/agent/errors.py` |
| **Total passed** | **106** |

Warnings and environment notes:

- Practice emits a warning: an `AsyncMock` was called but not awaited. (**2026-12-16:** obsolete, removed with the service in `fad47eb`.)
- The Interview working tree still contains previously deleted build files (`container.py`, `lifespan.py` referenced in the source). Running the Interview service tests in an isolated copy was blocked by these deletions and a missing `pydantic_ai` dependency.
- Two architecture tests passed with the local libraries connected.

### 8.2 Not run

- Full system run
- Integration tests
- Load and performance tests
- Concurrency reproduction (Practice quota). **2026-12-16:** no longer possible on current code, the service was removed in `fad47eb`
- Verification of expected interview recovery behaviour

### 8.3 Changes to project code

None. Only documentation (`GLOSSARY.md` in the Interview-Tutor repository) was updated during the review, as reported in the source.

---

## 9. Documentation updates

- `GLOSSARY.md` was updated with both subscription models (Personal and Corporate) and the Workspace terminology.
- Other documents (PRD, candidate-beta-spec, functional specification, mvp-gap-analysis, runbooks) were **not** rewritten. Their contradictions are listed in section 9.1.

### 9.1 Contradictions between documents and agreed direction

| Topic | Earlier in documentation | Agreed direction |
|---|---|---|
| Main product | Trainer or hiring system | Trainer |
| Monetisation | Free private beta | Personal and Corporate |
| Administration | Deferred | Part of Corporate MVP |
| Interview format | Voice or text depending on document | Both |
| Practice | Excluded from employer demo | Part of the main product. **2026-12-16:** the service was removed in `fad47eb`; quizzes and practice with code execution come after the MVP (R23, R24) |
| Knowledge profile | Shared per user | Independent per Workspace |
| Candidate assessment | Real hiring process | Assigned training interviews |
| Quotas | Trial and Beta Tester | Renewable limits and internal credits |

---

## 10. Recommended next steps

> **2026-12-16:** these steps are replaced by the [migration plan](migration-plan.md). Round 5 is closed (section 11.1). The items about Practice and its mock warning no longer apply because `practice-service` was removed in `fad47eb`.

1. **Close round 5** of the grill-me interview (Q1–Q8). See section 11.
2. **Stage B.2 — detailed internal design:** module structure of each domain, ORM choice, Unit of Work and transaction boundaries, dependency injection, AI agents, event handling (outbox, idempotency, retry, DLQ), exceptions and HTTP mapping, test organisation.
3. **Stage C — mapping and migration:**
   - map existing code to the target modules;
   - decide on MongoDB (requirements of the interview journal and cost of migration);
   - verify interview recovery behaviour and the reconnection contract;
   - fix contract incompatibilities (WebSocket personal vs employer assessment);
   - remove Practice's direct dependency on Interview storage;
   - decide on the voice pipeline (full-duplex, interruption);
   - add outbox for CV analysis dispatch;
   - fix the Practice quota race after reproduction;
   - synchronise architecture documentation.
4. **Establish architecture tests in CI** (section 5.11).
5. **Repair the test environment**: the Analyze test import, the missing Interview build files, and the un-awaited mock warning.

---

## 11. Open questions and pending decisions

### 11.1 Round 5 status

| Question | Recommendation | Resolution |
|---|---|---|
| Q1. Combination of approaches | B: DDD + Vertical Slice + selective Clean and Hexagonal | Accepted: [R1](migration-plan.md#2-принятые-решения) |
| Q2. Top-level structure of Platform Core | B: by business module | Accepted: [R1](migration-plan.md#2-принятые-решения) |
| Q3. Uniform module structure | B: common rules, adaptive internal structure | Accepted: [R1](migration-plan.md#2-принятые-решения) |
| Q4. Interfaces and DI | B: interfaces for significant external dependencies and public contracts. Later compare Protocol vs ABC | Accepted: [R1](migration-plan.md#2-принятые-решения). Ports stay ABC with the `I` prefix, and dependencies are wired by hand |
| Q5. Lightweight CQRS | B: separate commands and queries, shared PostgreSQL | Accepted: [R1](migration-plan.md#2-принятые-решения) |
| Q6. Inter-module interaction | B: public Python interfaces and domain events | Accepted: [R1](migration-plan.md#2-принятые-решения) |
| Q7. Architecture test enforcement | Approve the full set and add to CI | Accepted: [R1](migration-plan.md#2-принятые-решения) |
| Q8. Repository layout | A: one backend monorepo with `apps/`, `workers/`, `libs/` (Frontend and Infra stay separate) | Accepted: [R1](migration-plan.md#2-принятые-решения) |

> **2026-12-16:** the source conversation ends after `1.`, so these answers were open at the time of the review. They are now closed: R1 accepts all round 5 recommendations.

Related decisions recorded as ADRs: [ADR-0001](adr/0001-incremental-migration-to-platform-core.md) (migration approach, R2), [ADR-0002](adr/0002-replace-mongodb-with-postgresql.md) (MongoDB, R7), [ADR-0003](adr/0003-workspace-as-isolation-boundary.md) (Workspace, R8), [ADR-0004](adr/0004-core-creates-interview-sessions.md) (interview start, R9) and [ADR-0005](adr/0005-interview-limits-and-internal-credits.md) (limits, R11).

### 11.2 Unresolved technical questions

- MongoDB: keep, migrate or compare? Depends on interview journal requirements and migration cost.
- Interview recovery: what is the expected behaviour on reconnection versus resend of an answer?
- Voice pipeline: full-duplex and interruption support needed for MVP or later?
- Protocol vs ABC for Python ports.
- Exact Practice quota behaviour under concurrency.

> **2026-12-16:** MongoDB is decided in [ADR-0002](adr/0002-replace-mongodb-with-postgresql.md). Ports stay ABC ([plan, section 2](migration-plan.md#2-принятые-решения)). The Practice question no longer applies because the service was removed in `fad47eb`.

### 11.3 Product questions still implicit

- Exact limits and prices of the subscription tiers.
- Retention policy for corporate history after an employee leaves.
- Whether personal features for employees are included in the corporate plan or sold separately.

---

## 12. Caveats

- The review is an **engineering assessment of trade-offs**, not the result of load testing.
- Several findings are **static**: they come from reading code and must be reproduced or verified before fixing.
- Architecture proposals are **not yet approved** as a final target, except the decisions in section 6.
- The source conversation contains references to external HTML reports and local paths that are not included in this repository.
- Stage B round 5 answers are incomplete in the source. **2026-12-16:** resolved by R1, see section 11.1.
