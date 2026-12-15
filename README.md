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
- **Assessment reports.** The reporting pipeline extracts evidence from candidate answers, verifies quotes against the transcript, and uses structured evidence to compute assessment scores.
- **PDF CV analysis.** A background worker fetches uploaded PDFs from S3-compatible storage, extracts text with Docling, and stores structured CV data in MongoDB.
- **Accounts and notifications.** User management handles authentication and assessment invitations. Transactional emails are delivered asynchronously through AWS SES.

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

Set `PUBLIC_KEY` and `PRIVATE_KEY` in `.env` to a matching RSA PEM key pair for JWT signing, using quoted values for multiline PEMs. Add the LLM provider key, such as `OPENAI_API_KEY` for the default configuration. Set `ASSESSMENT_INTERNAL_SERVICE_TOKEN` to a shared secret for the assessment services. Configure `SES_*` to exercise email delivery. See the [backend environment template](.env.example) and [interview model settings](interview-service/.env.example).

Start the application services and their dependencies from the backend repository root. The [direct-access override](docker-compose.dev-direct.yaml) publishes User Management on port 8000 and Interview on port 8001.

```bash
docker compose -f docker-compose.yaml -f docker-compose.dev-direct.yaml up --build -d \
  user-management interview-service analyze-service notification-service

docker compose ps
curl --fail http://localhost:8000/health
curl --fail http://localhost:8001/health/ready
```

User Management applies its database migrations [on startup](infra/user-management/entrypoint.sh).

---

## Architecture

User Management exposes the REST API, and Interview streams interview sessions over WebSocket. RabbitMQ carries background jobs and events between services.

| Component | Responsibility |
| --- | --- |
| [User Management](user-management-service/) | Authentication, accounts, organizations, assessment invitations and attempts, and CV uploads |
| [Interview](interview-service/) | Live interviews, session recovery, transcript evidence, and assessment reports |
| [Analyze](analyze-service/) | PDF text extraction and structured CV analysis |
| [Notification](notification-service/) | Transactional email delivery |
| [Shared libraries](libs/) | JWT handling and shared data and message contracts |

For CV analysis, User Management places the PDF in object storage and publishes a job to `cv-analyze-stream`. Analyze processes the PDF and publishes a result on `cv-analysis-results`. Interview completion is propagated separately through the `assessment-completed` event.

## Tech stack

| Layer | Technologies |
| --- | --- |
| Backend | Python 3.12, FastAPI, Pydantic |
| AI and document processing | Pydantic AI, LangChain, Docling |
| Persistence | PostgreSQL, MongoDB, Redis, S3-compatible object storage |
| Messaging and email | RabbitMQ, AWS SES |
| Local development | Docker Compose |

The [production Compose overlay](docker-compose.prod.yaml) hides infrastructure ports. The direct-access setup above starts the backend without a gateway.

## API access

These routes belong to the current backend. The live interview route serves employer assessment attempts.

| Interface | Entry point |
| --- | --- |
| User Management health | `GET /health` |
| Interview readiness | `GET /health/ready` |
| Authentication | `POST /api/v1/auth/token` |
| Candidate invitation | `GET /api/public/invitations/{token}` |
| Live interview | `/api/v1/interview/ws` |

The interview socket starts with a `hello` message carrying an assessment attempt's interview token. See the [WebSocket protocol models](interview-service/src/api/v1/schemas/interview_protocol.py) for message types.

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

See the [CI workflow](.github/workflows/ci.yml) and [local integration test dependencies](user-management-service/docker-compose.test.yaml).

## License

The backend is licensed under the [Apache License 2.0](LICENSE).
