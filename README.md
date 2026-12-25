# AI Interview Tutor Backend

**Python services for AI-assisted technical interviews.** This repository contains the accounts, workspaces and interview API, the interview engine, PDF CV analysis, and transactional email delivery.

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

The private beta needs backend support for voice interviews, evidence-based feedback, and progress across sessions. The interview records when a person takes a hint, the report recommends practice based on demonstrated gaps, and a new unaided interview shows whether a gap is closed.

## What the backend provides today

- **Interview practice.** Platform Core creates interviews from ready-made templates, templates of an organization or the description of a job. Interview Runtime conducts them over a WebSocket with hints and skipped questions, tracks topic coverage, question limits and time, and stores every event, so a lost connection loses nothing. The [migration plan](docs/migration-plan.md#ход-работ) tracks the state of the work.
- **Interview reports.** Interview Runtime extracts evidence from the answers and verifies the quotes against the transcript. Platform Core computes the scores from this evidence, and a worker writes the texts. A person reads the history, the report and the transcript of their own interviews.
- **Learning after an interview.** The knowledge profile shows the level of every skill with its evidence. From it a person can start an adaptive interview about the weak and outdated skills. Quizzes practise single topics and never change the scores.
- **Plans.** Every plan has a number of interviews and quizzes. Online payments and packs of extra interviews are built, but they are off by default and were never run against the real Stripe.
- **Organizations.** An organization invites members, publishes its own templates and has a plan with seats.
- **PDF CV analysis.** A background worker fetches uploaded PDFs from S3-compatible storage, extracts text with Docling, and returns structured CV data, which Platform Core stores in PostgreSQL.
- **Accounts and notifications.** Platform Core handles authentication and accounts. Transactional emails are delivered asynchronously through AWS SES or a mail server of your own (SMTP).

## Editions

All editions run the same Platform Core. The open repositories hold everything that a company needs to train its people on its own server.

| | Self-hosted, open | Hosted by us | Corporate, paid modules |
| --- | --- | --- | --- |
| Interviews, reports, history, CV analysis, knowledge profile, quizzes | Yes | Yes | Yes |
| Organization with members, roles and own templates | One | Any number | Yes |
| Limits | The usage is counted, not limited. No plans | Plans with interviews, quizzes and seats | Plans with interviews, quizzes and seats |
| Online payments and interview packs | No | When a payment provider is configured | When a payment provider is configured |
| AI provider | Your own key | Ours | Ours |
| Emails | Your SMTP server or AWS SES | AWS SES | AWS SES |
| File storage | Any S3-compatible server | S3 | S3 |
| Assignments to members with a due date, and their results for managers | No | No | Yes |
| Insights about the training of the organization | No | No | Yes |
| Source code | Public | Public | Closed repository |

A company that wants to assign interviews to its people and to compare results needs the paid modules. They load through `EXTENSIONS`, and no image or source of this repository holds them. CI runs [a check](scripts/release/check_open_edition.py) of this for every build.

`SINGLE_ORGANIZATION=true` turns the self-hosted mode on. The default is the hosted one. To install the self-hosted edition, follow [the instructions of the Infra repository](https://github.com/fedorakooo/AI-Interview-Tutor-Infra/blob/dev/self-hosted/README.md).

The licence of future versions is still open, see [ADR-0006](docs/adr/0006-open-core-licence-and-editions.md). The version in this repository is under the [LICENSE](LICENSE) file.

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

Set `PUBLIC_KEY` and `PRIVATE_KEY` in `.env` to a matching RSA PEM key pair for JWT signing, using quoted values for multiline PEMs. Add the LLM provider key, such as `OPENAI_API_KEY` for the default configuration. Set `ASSESSMENT_INTERNAL_SERVICE_TOKEN` to a shared secret, which the services use to call the internal routes of each other. Configure `SES_*`, or `EMAIL_PROVIDER=smtp` and `SMTP_*`, to exercise email delivery. See the [backend environment template](.env.example) and [interview model settings](apps/interview-runtime/.env.example).

Start the application services and their dependencies from the backend repository root. The [direct-access override](docker-compose.dev-direct.yaml) publishes Interview on port 8001 and Platform Core on port 8002.

```bash
docker compose -f docker-compose.yaml -f docker-compose.dev-direct.yaml up --build -d \
  platform-core interview-service analyze-service ai-processing-service notification-service

docker compose ps
curl --fail http://localhost:8001/health/ready
curl --fail http://localhost:8002/health/ready
```

The one-off `platform-core-migrations` job applies the [database migrations](apps/platform-core/migrations/) and those of the [delivery journal](workers/notification/migrations/) before the applications start. The one-off `interview-migrations` job does the same for the [interview schema](apps/interview-runtime/migrations/).

Interview Runtime stores the events of its sessions in PostgreSQL.

Each container receives only the variables that are listed for it in [docker-compose.yaml](docker-compose.yaml), not the whole `.env` file. When a service needs a new variable, add it to that list too.

### Optional settings

The [environment template](.env.example) explains every variable. These change what the installation does:

| Variables | Effect |
| --- | --- |
| `OPENROUTER_DATA_COLLECTION`, `OPENROUTER_ZDR` | Which providers behind OpenRouter may get the texts. By default the ones that store prompts or train on them are left out |
| `QUIZ_MODELS`, `REPORT_MODELS`, `TEXT_MODELS` | Models of the AI Processing worker |
| `BILLING_*_QUIZZES`, `BILLING_TEAM_QUIZZES_PER_SEAT` | Quizzes of a billing period in every plan |
| `PAYMENTS_*` | Online payments and packs. Without `PAYMENTS_PROVIDER` a person asks for a plan instead |
| `SINGLE_ORGANIZATION` | The self-hosted mode for one organization without limits. It does not start together with `PAYMENTS_PROVIDER` |
| `EMAIL_PROVIDER`, `SMTP_*`, `SES_*` | How emails are sent |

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

### Update from a version with the hiring flow

The migrations of this version delete the tables of the hiring flow, and with them the vacancies, invitations, attempts and reports of candidates. **This cannot be undone**, so first stop the applications, keep PostgreSQL running, and make a checked copy:

```bash
bash scripts/ops/backup.sh ../before-update.dump --check
```

With the Infra repository, set `COMPOSE_PROJECT_NAME` to the name of its stack for this script. The files of the CVs are in S3 and are not in the copy. `scripts/ops/files.sh save` copies them, and `scripts/ops/restore.sh` puts a copy of the database back.

1. The migration of Platform Core stops when an organization or a member of the hiring flow has no copy in the workspaces. Nothing is changed then.
2. Remove the container of the old service with `docker compose down --remove-orphans`. This keeps all volumes.
3. Administrators of the platform must log in again, because their role has a new name.

To go back, restore the copy and start the previous images. The downgrade of the migrations creates the tables again, but they are empty.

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

Platform Core exposes the REST API, and Interview Runtime holds the live interviews over a WebSocket. RabbitMQ carries background jobs and events between them and three workers.

```mermaid
flowchart LR
    client[Browser] -->|REST| core[Platform Core]
    client -->|WebSocket| runtime[Interview Runtime]
    runtime -->|context of an interview| core
    core -->|journal and erasure| runtime
    runtime -->|interview events| mq{{RabbitMQ}}
    core <-->|tasks and results| mq
    mq <--> cv[CV Analysis]
    mq <--> ai[AI Processing]
    ai -->|quotes of a report| core
    mq --> mail[Notification]
    core --> pg[(PostgreSQL)]
    runtime --> pg
    mail --> pg
    core --> s3[(S3)]
    cv --> s3
    runtime --> redis[(Redis)]
    core --> redis
```

| Component | Responsibility |
| --- | --- |
| [Platform Core](apps/platform-core/) | Authentication, accounts and their administration, workspaces with their members and invitations, plans, seats, plan requests and payments, interview reports with scores and complaints, knowledge profiles and adaptive interviews, quizzes, CVs of users with their analysis, consents, notification settings and the decision who gets an email, database migrations, and the common outbox, inbox and events. `EXTENSIONS` lists external packages to load at the start |
| [Interview](apps/interview-runtime/) | Live interviews, session recovery, and transcript evidence |
| [Analyze](workers/cv-analysis/) | PDF text extraction and structured CV analysis |
| [AI Processing](workers/ai-processing/) | Writes the texts of the interview reports and the quizzes, and checks the open answers of a quiz. It reads the quotes from the internal API of Platform Core and has no database |
| [Notification](workers/notification/) | Renders and delivers the emails from the `send-email-requested` queue. It keeps only a delivery journal in PostgreSQL, without addresses and links |
| [Shared libraries](libs/) | Calls to AI providers, JWT handling, and the contracts between the components ([contracts](libs/contracts/)) |

For CV analysis, Platform Core places the PDF in object storage and sends a job to `cv-analyze-stream` through its outbox. Analyze has no database: it publishes `cv_analysis.completed` or `cv_analysis.failed` to the `platform.events` exchange. Platform Core stores the extracted data of every CV in PostgreSQL. The queues delete these messages after 7 days. Interview Runtime reads the context of every interview, with the data of the CV, from Platform Core over an internal route, so `ASSESSMENT_INTERNAL_SERVICE_TOKEN` must be set; without it no interview starts. The start and the end of an interview reach Platform Core as events.

## Tech stack

| Layer | Technologies |
| --- | --- |
| Backend | Python 3.12, FastAPI, Pydantic |
| AI and document processing | Pydantic AI, Docling |
| Persistence | PostgreSQL, Redis, S3-compatible object storage |
| Messaging and email | RabbitMQ, AWS SES or SMTP |
| Local development | Docker Compose |

The [production Compose overlay](docker-compose.prod.yaml) hides infrastructure ports. The direct-access setup above starts the backend without a gateway.

## API access

| Interface | Entry point |
| --- | --- |
| Platform Core readiness | `GET /health/ready` |
| Interview readiness | `GET /health/ready` |
| Authentication (Platform Core) | `POST /api/v1/auth/token` |
| Workspaces (Platform Core) | `GET /api/v1/workspaces` |
| CVs (Platform Core) | `POST /api/v1/workspaces/{workspace_id}/cvs` |
| Interviews (Platform Core) | `POST /api/v1/workspaces/{workspace_id}/interview-sessions` |
| Live interview | `/api/v1/interview/ws` |

The interview socket starts with a `hello` message carrying the token of `POST /api/v1/workspaces/{workspace_id}/interview-sessions/{session_id}/connection-token`. See the [WebSocket protocol models](apps/interview-runtime/src/api/v1/schemas/interview_protocol.py) for message types.

## Contributing

For backend development, use Python 3.12 and Poetry. From the backend root:

```bash
poetry install
poetry run pre-commit install
poetry run pre-commit run --all-files
```

Run tests from the service directory. For example, the following commands run the unit tests of Platform Core.

```bash
cd apps/platform-core
poetry install
poetry run pytest tests/unit_tests
```

Run the [end-to-end tests](tests/e2e/README.md) from the repository root with `bash scripts/run_e2e.sh`.

`bash scripts/run_failures.sh` kills every service in the middle of an interview and checks that nothing is lost or charged twice. `bash scripts/run_load.sh` measures many interviews at the same time, see the [results](docs/load-test.md).

## Operations

| Script | Purpose |
| --- | --- |
| [monitor.sh](scripts/ops/monitor.sh) | Checks the services, the queues and the outbox |
| [backup.sh](scripts/ops/backup.sh) | Saves PostgreSQL, and with `--check` compares a restored copy |
| [trace_interview.sh](scripts/ops/trace_interview.sh) | Collects the path of one interview |
| [add-core-service-role.sh](infra/postgres/add-core-service-role.sh) | Adds the role `core_service` to an existing database before the migration |

See the [CI workflow](.github/workflows/ci.yml).

## License

The backend is licensed under the [Apache License 2.0](LICENSE).
