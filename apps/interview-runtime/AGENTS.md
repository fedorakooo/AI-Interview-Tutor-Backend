# Interview Runtime (`interview-service` in Compose)

## 1. Purpose and boundaries

Runs the AI-led structured interview of a candidate over WebSocket and builds the assessment report.

| In scope | Out of scope |
|---|---|
| Interview session lifecycle, event journal, turn flow | Vacancies, templates, users, invitations (user-management-service) |
| Evidence collection, assessment report, candidate feedback | CV analysis (analyze-service) and the storage of its results (Platform Core, read over HTTP) |
| Template draft generation from recruiter text | Notifications (notification-service) |

Cross-service contracts live in `libs/contracts` (Python package `shared_models`) (template, context, `AssessmentCompleted`, views and requests, the `Verdict` and `EvidenceLevel` enums). The session journal, evidence and the assessment are the internal model of this service: the model lives in `domain` and the stored documents are described by pydantic schemas in `infrastructure/documents/`. The report views in `shared_models` (`EvidenceView`, `FocusAssessmentView` and others) are separate wire models with the same JSON shape.

## 2. Layer map

```
src/
  api/             HTTP and WebSocket endpoints, schemas, error mapping
  app/             composition root, lifespan
  application/     services, service interfaces, DTOs, mappers
  domain/          entities, value objects, enums, events, services, interfaces, exceptions
  agents/          LLM agents implementing domain ports
  infrastructure/  PostgreSQL, Redis, RabbitMQ, HTTP clients implementing domain ports
  config.py        settings; top-level module outside the layers
  logger.py        logging setup; top-level module outside the layers
  main.py          entry point; top-level module outside the layers
```

Allowed imports (row imports column):

| | domain | application | agents | infrastructure | api | app | shared_models | third-party |
|---|---|---|---|---|---|---|---|---|
| **domain** | yes | no | no | no | no | no | **no** | **no (stdlib only)** |
| **application** | yes | yes | no | no | no | no | views and requests only | no AI libraries, no drivers |
| **agents** | yes | no | yes | no | no | no | no | `ai_providers`, pydantic (no AI SDK) |
| **infrastructure** | yes | no | no | yes | no | no | contracts | drivers, httpx, pydantic |
| **api** | exceptions, entities | interfaces, DTOs | no | no | yes | no | yes | FastAPI, pydantic |
| **app** | yes | yes | yes | yes | no | yes | yes | yes |

Top-level modules `src/config.py`, `src/logger.py` and `src/main.py` stay where they are and are not part of the table:

- `src.config` may be imported by `api`, `infrastructure`, `app` and `src.logger`; `domain`, `application` and `agents` receive configuration through constructors.
- `src.logger` configures logging and is imported only by `src.main` and `app`.
- `src.main` is the entry point and may import any layer; nothing imports it.

- Libraries from `libs/` other than `shared_models` (for example `jwt_handler`) are imported only by `infrastructure` and `app`. Tokens are verified by an adapter behind a port.
- `api` receives services through the `ApiContainer` protocol in `api/dependencies/`, not by importing `app`.
- `api` maps service DTOs to contract schemas (for example the template draft DTO to `AssessmentTemplateSnapshot`), so `application` does not import the contract template.

`tests/unit_tests/test_architecture.py` enforces this table.

## 3. Where each kind of code goes

| Kind | Location | Notes |
|---|---|---|
| Entity | `domain/entities/` | Identity and behaviour, e.g. `InterviewConnection`, `SessionState` |
| Value object | `domain/value_objects/` | Frozen dataclass, e.g. `NextAction`, `InterviewTemplate`, `FocusArea`, `EvidenceDraft`, agent requests |
| Enum | `domain/enums/` | `StrEnum`, own copies of contract enums |
| Domain event | `domain/events/` | Session journal events, frozen dataclasses |
| Domain service | `domain/services/` | Pure rule, no I/O: `InterviewPlanner`, `EvidenceBuilder`, `AssessmentBuilder`, `FeedbackLeakDetector` |
| Port | `domain/interfaces/{repositories,ai,session,clients,messaging}/` | ABC with `I` prefix, accepts and returns domain types only |
| Domain exception | `domain/exceptions/` | All inherit `InterviewServiceError` |
| Application service | `application/services/` | One per area: `InterviewSessionService`, `ConnectionWatchService`, `AssessmentReportService`, `CandidateFeedbackService`, `TemplateDraftService`, `DataErasureService` |
| Service interface | `application/interfaces/` | `I…Service`, the only thing `api` depends on |
| Internal helper | `application/services/` | Turn flow steps, `ContextLoader`, `CompletionPublisher`, `ReportLoader`, `CompletionOutboxDispatcher`; not exposed to `api` |
| DTO | `application/dtos/` | Stream outputs such as `MessageDelta`, `SessionOutput` |
| Mapper | `application/mappers/` | Domain to contract views, draft to template, assessment to feedback digest |
| Repository | `infrastructure/postgres/repositories/` | Maps stored rows to domain objects. The repositories and their fakes pass the same `tests/integration_tests/test_storage_contract.py` |
| Storage | `app/storage.py` | All PostgreSQL repositories with `ping` and `close` of their engine |
| PostgreSQL table | `infrastructure/postgres/tables.py` | Schema `interview`; every change needs a migration in `migrations/`, applied by the `interview-migrations` job as the `migrator` role |
| Adapter | `infrastructure/{redis,rabbitmq,user_management,platform_core,jwt}/` | Implements a port; uses the mappers for contract types |
| Document schema | `infrastructure/documents/` | Pydantic schemas of the stored journal events, evidence and assessment; the document format is fixed, change it only with a migration |
| Infrastructure mapper | `infrastructure/mappers/` | Contract and document schemas to domain types and back, one class per aggregate (`to_model` builds a document schema, `to_domain` reads it); `AssessmentCompleted` has one mapper shared by the publisher and the outbox repository |
| LLM agent | `agents/<role>/` | `agent.py` and `prompts.py`; `schemas.py` (pydantic output schema) and `mapper.py` (schema to domain) only when the agent returns structured output |
| API schema | `api/v1/schemas/` | WebSocket protocol and HTTP bodies |
| Error mapping | `api/errors/error_mapping.py` | One table for HTTP and WebSocket |

Every write of the journal goes through `append_many`: one transaction checks the connection epoch, stores the events and puts outgoing messages into the outbox. Evidence is written together with the coverage change, and the closing message together with `SessionCompleted` and its message; the client hears about the end only after the commit. Because of this, no code recovers evidence without coverage, a closing message without `SessionCompleted` or a lost completion message: these states cannot be stored. A message that could not be published stays in the outbox, and `CompletionOutboxDispatcher` sends it later. Further message types join the `OutboundEvent` union and `OutboxMessageRowMapper`.

Core learns about its sessions from events that `CoreEventBuilder` creates with `uuid5` ids: `InterviewStarted` is stored with the first answer, and `InterviewCompleted`, `InterviewAbandoned` or `InterviewFailed` with the event that ends the session. `EventDispatcher` publishes them. `ModelUsageRecorded` has its own transaction without the epoch, because the tokens of a discarded reply cost money too. Sessions of the old path send none of these events.

Core creates the reports of its sessions. It reads the messages, the evidence and the coverage from `GET /api/internal/session-results/{session_id}`, which answers only for ended sessions of Core. The verdict rules exist here and in Core until step 5.12. `python -m tests.fakes.verdict_samples` writes the cases that both sides must pass, so run it after a change of the rules.

`InactiveSessionCloser` ends sessions after 24 hours without activity. It claims the epoch like a new connection, so several instances and a returning candidate cannot both write. `ReplyFailureHandler` defines when a session is `failed`; nothing else may refund an interview.

A hint and a reply after a skip must not reveal the answer. `HintRequest` has no field for a reference answer, so do not add one. `AnswerLeakDetector` checks the text of a hint, and `tests/fakes/control_set.py` holds the control set.

Only the newest connection of a session may write. `claim_epoch` increases `sessions.connection_epoch` on every connection, and the update of that row in `append_many` finds nothing for an older epoch, so a late reply or evaluation is discarded. `ConnectionWatchService` polls the epoch to close an idle replaced connection (`session_replaced`, close code 4409) and to stop its model call. The Redis lock only prevents parallel model calls: it is renewed while a turn runs and may be lost without harm. Erasure keeps the `sessions` row with `erased_at` and no other data, so neither a late write nor a new connection brings the session back.

The payload holds only the fields of the event type; the common fields have columns. JSONB cannot store the zero character, so `storable` replaces it by U+FFFD, and `AnswerText.normalize` does the same before an answer is compared with the stored one.

The engine does not know who ordered an interview. `ContextLoader` picks the source of the `InterviewContext` by the token type: `CoreSessionTokenVerifier` with `CoreInterviewContextClient`, or `LegacyAttemptTokenVerifier` with `LegacyAssessmentContextClient` (`TEMP(step-5.12)`, also holds the `EMPLOYER_ASSESSMENT_DEMO` flag). The words of the old path (vacancy, invitation, organization) stay in `infrastructure`. `SessionStarted` stores the context, and the stored one always wins over a newly fetched one. Inside `domain` and `application` the id is `session_id`; `attempt_id` remains only in stored documents and external messages of the old path.

## 4. Naming and file layout

- One entity, value object, port or exception group per file; file name is the snake_case class name without the `I` prefix.
- Ports: `I` prefix (`IInterviewEventRepository`). Service interfaces: `I…Service`.
- Domain services: classes, named by role (`…Builder`, `…Planner`, `…Detector`); stateless rules as static methods, configuration through the constructor.
- Mappers: classes with static methods, `…Mapper`.
- Agents: `…Agent`, no framework name in the class name.
- Infrastructure implementations keep the port name without the prefix (`InterviewEventRepository`).
- Application services do not call each other's public methods; shared logic goes to internal helpers.
- A service is split when it exceeds 6 public methods or 250 lines.
- A service shared by several areas is not called through its public methods; the shared part is an internal helper (`ReportLoader`).

## 5. Error handling and logging

- Services and domain raise only `InterviewServiceError` subclasses; never `HTTPException` or library errors.
- Library exceptions (`TokenError`, driver errors) are translated to domain exceptions at the boundary. Driver errors become `DependencyUnavailableError` only in the adapters whose failure the caller handles (event repository, session lock, outbox repository); other driver errors are logged and returned as 500 by the common exception handler.
- `api/security.py` raises `HTTPException` for the internal service token; this is the one allowed exception to the rule above.
- `api/errors/error_mapping.py` maps each exception to `ErrorSpec(http_status, detail, ws_code, ws_close_code, retryable)`; endpoints do not use `except` chains. An unmapped `InterviewServiceError` is logged and returned as 500 / `INTERNAL_ERROR`. `EventSeqConflictError` maps to 409 / `SESSION_BUSY` (retryable).
- Domain does not log. Other layers use `logger = logging.getLogger(__name__)`; logging is configured once in `src/logger.py`.
- Never log tokens, candidate answers, CV content or personal data; log identifiers. A swallowed exception is logged with `logger.exception`.
- Observability (JSON logs, traces, GenAI spans) follows the platform contract and is a separate task.

## 6. Testing rules

- `tests/unit_tests/` mirrors `src/`; fakes live in `tests/fakes/`, one file per port group.
- Domain services are tested directly; application services through the public `I…Service` methods on fakes; agents with a substituted model; WebSocket through a container built by `build_container(...)` with fakes.
- `error_mapping` has a completeness test: every `InterviewServiceError` subclass is mapped or explicitly excluded.
- `tests/integration_tests/` needs PostgreSQL and Redis; the database name must end in `_test`, because the tests erase it.
- No network, no real LLM in unit tests. pytest with pytest-asyncio.

## 7. Code style, docstrings and commits

- Python 3.12, full type hints, async I/O, black and ruff, line length 120.
- No module docstrings. Comments are rare.
- Docstrings: ports and service interfaces (class and methods) and domain exceptions. None on entities, value objects, enums, dataclasses, domain services, mappers, schemas, settings or implementations. One plain sentence, no markdown or backticks: imperative for methods, a short noun phrase for a port or interface class, `Raised when …` for an exception and `Base for …` for the base exception of a group.
- Commits: `type(scope): Capitalized imperative summary`, one line, no body, no `Co-Authored-By` trailer. Branches `feat/…`, `bugfix/…`, `refactor/…`.

## 8. Checklist before finishing a change

- Imports follow the table in section 2; `test_architecture.py` passes.
- New domain code uses only the standard library.
- New port in the right `interfaces/` group, with a fake in `tests/fakes/`.
- New exception inherits `InterviewServiceError` and has an `error_mapping` entry.
- No logging in `domain`; no personal data in logs.
- Docstring and comment rules from section 7 hold (grep for `"""` and backticks in new files).
- Tests mirror the changed layer; ruff and black pass. Report what was not run.

## 9. Known deviations

| Deviation | Reason or plan |
|---|---|
| No Unit of Work, unlike the default | Append-only journal with unique `(session_id, seq)` and a connection epoch; `append_many` covers what has to be atomic |
| Observability not wired | Separate task; `agents/` is the place for GenAI instrumentation |

## Code Comments & Documentation Policy

- **Code as Source of Truth:** Write self-documenting code using clear, descriptive variable and function names instead of relying on comments.
- **No Obvious Comments:** NEVER write comments that merely narrate or summarize what the code is doing (e.g., `// increment counter`, `// fetch user data`).
- **Explain "Why", Not "What":** Only add comments when explaining *why* a non-obvious decision was made (e.g., workarounds for external API quirks, specific business constraints, performance optimizations).
- **Keep Comments Synced:** If you modify existing logic, you MUST update or delete any adjacent comments that become outdated. Outdated comments are worse than no comments.
- **No AI Chatter:** Do not leave placeholder comments, conversational notes, or section dividers like `// --- Methods ---` in the final code.
- **Types & Docstrings:** Rely on strict type annotations (TypeScript, Python type hints, etc.) rather than verbose docstrings. Write docstrings/JSDoc only for complex public APIs or non-trivial data structures.
