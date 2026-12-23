# AI Interview Tutor Backend

**Python services for AI-assisted technical interviews.** This repository contains the authentication and assessment APIs, the interview engine, PDF CV analysis, and transactional email delivery.

[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![Docker Compose](https://img.shields.io/badge/Local%20stack-Docker%20Compose-2496ED?logo=docker&logoColor=white)](docker-compose.yaml)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache%202.0-blue)](LICENSE)

<p align="center">
  <a href="#private-beta-goals"><strong>Backend goals</strong></a> &nbsp;·&nbsp;
  <a href="#quick-start"><strong>Run locally</strong></a> &nbsp;·&nbsp;
  <a href="#architecture"><strong>Architecture</strong></a> &nbsp;·&nbsp;
  <a href="https://github.com/fedorakooo/AI-Interview-Tutor-Backend/issues"><strong>Issues</strong></a>
</p>

---

## Private beta goals

The candidate beta needs backend support for voice interviews, evidence-based feedback, and progress across sessions. The planned assessment flow records when a candidate receives help, recommends practice based on demonstrated gaps, and uses fresh, unaided answers to update readiness for each target role.

## What the backend provides today

- **Employer assessment interviews.** Recruiter-defined assessments use invitation links and a text WebSocket protocol. The interview engine tracks topic coverage, question limits, and time, and stores conversation events for replay.
- **Interview practice (no user interface yet).** Platform Core creates interviews from ready-made templates, templates of an organization or the description of a job. Interview Runtime conducts them with hints and skipped questions, and Platform Core computes the report. A person reads the history, the report and the transcript of their own interviews. The [migration plan](docs/migration-plan.md#ход-работ) tracks its state.
- **Assessment reports.** The reporting pipeline extracts evidence from candidate answers, verifies quotes against the transcript, and uses structured evidence to compute assessment scores.
- **PDF CV analysis.** A background worker fetches uploaded PDFs from S3-compatible storage, extracts text with Docling, and returns structured CV data, which Platform Core stores in PostgreSQL.
- **Accounts and notifications.** Platform Core handles authentication and accounts, and User Management handles assessment invitations. Transactional emails are delivered asynchronously through AWS SES.

---

## Quick start

For gateway and frontend integration, see [Interview Tutor Infra](https://github.com/fedorakooo/AI-Interview-Tutor-Infra).

### Backend with Docker Compose

Install Git and Docker with the Compose plugin. Have an API key available for your configured LLM provider.

```bash
git clone https://github.com/fedorakooo/AI-Interview-Tutor-Backend.git
cd AI-Interview-Tutor-Backend
cp .env.example .env
```

Set `PUBLIC_KEY` and `PRIVATE_KEY` in `.env` to a matching RSA PEM key pair for JWT signing, using quoted values for multiline PEMs. Add the LLM provider key, such as `OPENAI_API_KEY` for the default configuration. Set `ASSESSMENT_INTERNAL_SERVICE_TOKEN` to a shared secret for the assessment services. Configure `SES_*` to exercise email delivery. See the [backend environment template](.env.example) and [interview model settings](apps/interview-runtime/.env.example).

Start the application services and their dependencies from the backend repository root. The [direct-access override](docker-compose.dev-direct.yaml) publishes User Management on port 8000, Interview on port 8001 and Platform Core on port 8002.

```bash
docker compose -f docker-compose.yaml -f docker-compose.dev-direct.yaml up --build -d \
  user-management interview-service platform-core analyze-service ai-processing-service \
  notification-service

docker compose ps
curl --fail http://localhost:8000/health
curl --fail http://localhost:8001/health/ready
curl --fail http://localhost:8002/health/ready
```

The one-off `platform-core-migrations` job applies the [database migrations](apps/platform-core/migrations/) and those of the [delivery journal](workers/notification/migrations/) before the applications start. The one-off `interview-migrations` job does the same for the [interview schema](apps/interview-runtime/migrations/).

The interview stores its sessions, reports and feedback in PostgreSQL.

Each container receives only the variables that are listed for it in [docker-compose.yaml](docker-compose.yaml), not the whole `.env` file. When a service needs a new variable, add it to that list too.

### PostgreSQL roles and the local volume

The stack runs PostgreSQL 18.7. [The init script](infra/postgres/init/01-roles-and-schemas.sh) creates one schema and one role per application:

| Role | Access | Password variable |
| --- | --- | --- |
| `migrator` | Owns all schemas and tables, runs the migrations | `POSTGRES_MIGRATOR_PASSWORD` |
| `core_app` | Reads and writes data in `public`. Row-level security shows it one workspace at a time | `POSTGRES_CORE_APP_PASSWORD` |
| `core_service` | The background work of Platform Core over all workspaces | `POSTGRES_CORE_SERVICE_PASSWORD` |
| `interview_app` | Reads and writes data in `interview` | `POSTGRES_INTERVIEW_APP_PASSWORD` |
| `notification_app` | Reads and writes data in `notification` | `POSTGRES_NOTIFICATION_APP_PASSWORD` |

Compose does not start without these passwords. The values in `.env.example` are for development only.

The init script runs only on an empty volume, so recreate the volume when you:

- update from PostgreSQL 12, whose volume PostgreSQL 18 refuses to start with;
- change the init script or one of these passwords.

**This deletes all data in the local database.** If you have an older `.env`, add the new variables from `.env.example` first.

```bash
docker compose down
docker volume rm ai-interview-tutor_postgres_data
```

Then start the stack again. With the Infra repository, the volume is `interview-tutor-infra_postgres_data`; stop that stack first with its own `down` command.

### Update from a version with MongoDB

The stack no longer uses MongoDB. Interviews that were stored there are not copied to PostgreSQL, and the services no longer show them. The old container and volume stay until you remove them.

1. Delete `JOURNAL_BACKEND`, `COMPOSE_PROFILES=mongo` and the `MONGODB_*` lines from your `.env`. The services ignore `JOURNAL_BACKEND` and `MONGODB_*`.
2. Remove the containers of this project that are no longer in the Compose file. This keeps all volumes:

   ```bash
   docker compose down --remove-orphans
   ```

3. When you no longer need the old interviews, remove the volume. **This deletes them permanently:**

   ```bash
   docker volume rm ai-interview-tutor_mongodb_data
   ```

With the Infra repository, add `--remove-orphans` to its `down` command. The volume is `interview-tutor-infra_mongodb_data`.

---

## Architecture

Platform Core and User Management expose the REST API, and Interview streams interview sessions over WebSocket. RabbitMQ carries background jobs and events between services.

| Component | Responsibility |
| --- | --- |
| [Platform Core](apps/platform-core/) | Authentication, accounts and their administration, workspaces with their members and invitations, plans, seats and plan requests, interview reports with scores and complaints, CVs of users with their analysis, consents, notification settings and the decision who gets an email, database migrations, and the common outbox, inbox and events. The other business modules move here from User Management. `EXTENSIONS` lists external packages to load at the start |
| [User Management](user-management-service/) | Vacancies, assessment invitations and attempts, and the CV files of candidates. It only reads the accounts and the organizations |
| [Interview](apps/interview-runtime/) | Live interviews, session recovery, transcript evidence, and assessment reports |
| [Analyze](workers/cv-analysis/) | PDF text extraction and structured CV analysis |
| [AI Processing](workers/ai-processing/) | Writes the texts of the interview reports. It reads the quotes from the internal API of Platform Core and has no database |
| [Notification](workers/notification/) | Renders and delivers the emails from the `send-email-requested` queue. It keeps only a delivery journal in PostgreSQL, without addresses and links |
| [Shared libraries](libs/) | Calls to AI providers, JWT handling, and shared data and message contracts |

For CV analysis, Platform Core places the PDF in object storage and sends a job to `cv-analyze-stream` through its outbox. User Management does the same for the candidates of an assessment, without an outbox. Analyze has no database: it publishes `cv_analysis.completed` or `cv_analysis.failed` to the `platform.events` exchange. Platform Core stores the extracted data of every CV in PostgreSQL, and User Management updates only the state of the attempt. The queues delete these messages after 7 days. Interview reads the data from Platform Core over an internal route, so `ASSESSMENT_INTERNAL_SERVICE_TOKEN` must be set; without it an interview cannot use a CV. Interview completion is propagated separately through the `assessment-completed` event.

## Tech stack

| Layer | Technologies |
| --- | --- |
| Backend | Python 3.12, FastAPI, Pydantic |
| AI and document processing | Pydantic AI, Docling |
| Persistence | PostgreSQL, Redis, S3-compatible object storage |
| Messaging and email | RabbitMQ, AWS SES |
| Local development | Docker Compose |

The [production Compose overlay](docker-compose.prod.yaml) hides infrastructure ports. The direct-access setup above starts the backend without a gateway.

## API access

These routes belong to the current backend. The live interview route serves employer assessment attempts.

| Interface | Entry point |
| --- | --- |
| User Management health | `GET /health` |
| Platform Core readiness | `GET /health/ready` |
| Interview readiness | `GET /health/ready` |
| Authentication (Platform Core) | `POST /api/v1/auth/token` |
| Workspaces (Platform Core) | `GET /api/v1/workspaces` |
| CVs (Platform Core) | `POST /api/v1/workspaces/{workspace_id}/cvs` |
| Candidate invitation | `GET /api/public/invitations/{token}` |
| Live interview | `/api/v1/interview/ws` |

The interview socket starts with a `hello` message carrying an assessment attempt's interview token. See the [WebSocket protocol models](apps/interview-runtime/src/api/v1/schemas/interview_protocol.py) for message types.

## Contributing

For backend development, use Python 3.12 and Poetry. From the backend root:

```bash
poetry install
poetry run pre-commit install
poetry run pre-commit run --all-files
```

Run tests from the service directory. For example, the following commands run User Management's unit tests.

```bash
cd user-management-service
poetry install
poetry run pytest tests/unit_tests
```

Run the [end-to-end tests](tests/e2e/README.md) from the repository root with `bash scripts/run_e2e.sh`.

`bash scripts/run_failures.sh` kills every service in the middle of an interview and checks that nothing is lost or charged twice.

## Operations

| Script | Purpose |
| --- | --- |
| [monitor.sh](scripts/ops/monitor.sh) | Checks the services, the queues and the outbox |
| [backup.sh](scripts/ops/backup.sh) | Saves PostgreSQL, and with `--check` compares a restored copy |
| [trace_interview.sh](scripts/ops/trace_interview.sh) | Collects the path of one interview |
| [add-core-service-role.sh](infra/postgres/add-core-service-role.sh) | Adds the role `core_service` to an existing database before the migration |

See the [CI workflow](.github/workflows/ci.yml) and [local integration test dependencies](user-management-service/docker-compose.test.yaml).

## License

The backend is licensed under the [Apache License 2.0](LICENSE).
