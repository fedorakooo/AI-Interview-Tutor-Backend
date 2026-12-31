# AI Interview Tutor Backend

@AGENTS.md

## Project map

See [naming and structure](AGENTS.md#naming-and-structure) for code conventions.

### Directory structure

```text
apps/
  platform-core/         Business modules, public API and all data except the interview journal
  interview-runtime/     Live interviews over WebSocket, the journal and model usage
workers/
  ai-processing/         Report texts, quizzes and other text tasks
  cv-analysis/           CV parsing with Docling and structured extraction
  notification/          Email delivery through SMTP or AWS SES
libs/
  contracts/             Messages and data shared by the components
  ai_providers/          The only package that imports AI SDKs
  jwt_handler/           Creation and validation of tokens
infra/                   Initialization of PostgreSQL and LocalStack
scripts/                 Test stacks, operations and releases
tests/                   Checks that span several components
docs/                    Decisions, plans and reference, listed in docs/index.md
analysis/                Dated investigations
```

## Commit scopes

| Scope | Path |
| --- | --- |
| platform-core | apps/platform-core |
| interview-runtime | apps/interview-runtime |
| cv-analysis-worker | workers/cv-analysis |
| ai-processing-worker | workers/ai-processing |
| notification-worker | workers/notification |
| contracts | libs/contracts |
| ai-providers | libs/ai_providers |
| jwt-handler | libs/jwt_handler |

## Components

| Component | Compose service | Entry point |
| --- | --- | --- |
| Platform Core | `platform-core` | `apps/platform-core/src/platform_core/main.py` |
| Interview Runtime | `interview-service` | `apps/interview-runtime/src/main.py` |
| CV Analysis Worker | `analyze-service` | `workers/cv-analysis/src/main.py` |
| AI Processing Worker | `ai-processing-service` | `workers/ai-processing/src/main.py` |
| Notification Worker | `notification-service` | `workers/notification/src/main.py` |

Interviews, CVs, quizzes and emails cross components as RabbitMQ messages defined in `libs/contracts`. Core and Runtime
write them to an outbox in the transaction of the change.

## Platform Core

Paths are relative to `apps/platform-core/src/platform_core`. `container.py` and `lifespan.py` wire the modules.

| Module | Responsibility |
| --- | --- |
| `identity` | Accounts, sessions, MFA, passwords and administration |
| `workspaces` | Personal and organization workspaces, members, roles and retention |
| `training` | Templates, drafts from job texts, interview sessions and their context |
| `assessment` | Verdicts, scores and report texts |
| `candidate_profile` | CV upload, storage and analysis results |
| `knowledge` | Skill profile and adaptive interviews |
| `learning` | Sources for weak topics |
| `quizzes` | Quiz creation, grading and history |
| `billing` | Plans, limits, usage, credits and payments |
| `notifications` | Emails sent through the outbox |
| `text_tasks` | Text generation requested by other modules and extensions |
| `data_export` | Copy of the personal data of an account |
| `platform` | Database, messaging, HTTP, extensions and background tasks. Every module may use it |

| File | Purpose |
| --- | --- |
| `<module>/public.py` | Public interface for other modules where one is exposed |
| `<module>/module.py` | Wiring for modules that register routes, handlers or dependencies |
| `public.py` | Names available to extensions |
| `migrate.py` | Alembic with the migrations of the configured extensions |
| `make_administrator.py` | Command that grants the administrator role |

## Interview Runtime

Paths are relative to `apps/interview-runtime/src`.

| Directory | Responsibility |
| --- | --- |
| `domain` | Entities, events, rules and `I`-prefixed ports |
| `application` | Session services and DTOs |
| `infrastructure` | PostgreSQL, Redis, RabbitMQ and the Core client |
| `agents` | Interviewer, answer evaluator and hint writer |
| `api` | WebSocket protocol, internal routes and error mapping |
| `app` | Composition root and lifespan |

## Content catalogues

Paths are relative to `apps/platform-core/src/platform_core`.

| File | Rules |
| --- | --- |
| `training/catalogue/*.toml` | System templates. Raise `version` with every change |
| `learning/catalogue/sources.toml` | The only source of links in reports. `topics` holds `<template key>.<topic id>`. Every topic needs a junior source in every language. Raise `version` with every change |
| `knowledge/catalogue/skills.toml` | Full synonyms of a skill. Case, spaces and punctuation make no difference |

A regular check hides a source link that does not open. After reviewing such a link, add `reviewed_on = YYYY-MM-DD` to
its entry and raise `version`.

## Tests

| Path | Scope |
| --- | --- |
| `<component>/tests/unit_tests` | Rules with fakes. Libraries keep them directly in `tests` |
| `<component>/tests/integration_tests` | Disposable PostgreSQL, Redis, RabbitMQ and S3. `*_races.py` runs parallel transactions |
| `<component>/tests/live` | Checks against a paid model. pytest does not collect them |
| `tests/architecture` | Import rules, unused contracts and removed hiring terms |
| `tests/conventions` | File headers, comments and documentation links |
| `tests/ops` | Operation scripts with a stub of Docker |
| `tests/e2e` | The whole stack with a fake LLM and a fake email service |
| `tests/failures` | One stopped service per interview |
| `tests/load` | Many interviews with paced model replies |

Run the live checks from the component with a provider key:

| Component | Command |
| --- | --- |
| `apps/interview-runtime` | `python -m tests.live.check_answer_leaks` and `python -m tests.live.check_answer_levels` |
| `apps/platform-core` | `PYTHONPATH=src:. python tests/live/check_attack_texts.py [repeats]` |

## Scripts

| Path | Purpose |
| --- | --- |
| `scripts/create_env.sh` | Writes a new `.env` |
| `scripts/run_e2e.sh`, `run_failures.sh`, `run_load.sh` | Disposable test stacks. Each accepts `--help`. `test_stack.sh` holds what they share |
| `scripts/ops/` | Backup, restore, CV files, monitoring and tracing. `common.sh` holds shared functions |
| `scripts/release/build_images.sh` | Builds and checks versioned images without publishing them |
| `scripts/release/check_open_edition.py` | Rejects paid modules in sources and images |
| `scripts/cv_comparison/run.sh` | Compares CV analysis with the former LangChain version |

## Compose files

| File | Purpose |
| --- | --- |
| `docker-compose.yaml` | Base stack |
| `docker-compose.dev-direct.yaml` | Publishes application ports, used by `make dev` |
| `docker-compose.prod.yaml` | Hides infrastructure ports |
| `docker-compose.e2e.yaml` | Test stack without published ports, internet access or `.env` |
| `tests/failures/docker-compose.failures.yaml` | Restart policy of production for the failure check |
| `tests/load/docker-compose.load.yaml` | Fake LLM with pacing and the statement log for the load test |
