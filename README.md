# AI Interview Tutor

**A personal AI interview tutor for developers preparing for their next role.** The private beta aims to help candidates find out what they can demonstrate independently, practice a specific weakness, and verify their improvement in a later interview.

[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![Next.js](https://img.shields.io/badge/Frontend-Next.js-000000?logo=nextdotjs)](https://github.com/fedorakooo/AI-Interview-Tutor-Frontend)
[![Docker Compose](https://img.shields.io/badge/Local%20stack-Docker%20Compose-2496ED?logo=docker&logoColor=white)](docker-compose.yaml)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache%202.0-blue)](LICENSE)

<p align="center">
  <a href="#private-beta-goals"><strong>Private beta goals</strong></a> &nbsp;·&nbsp;
  <a href="#quick-start"><strong>Run locally</strong></a> &nbsp;·&nbsp;
  <a href="https://github.com/fedorakooo/AI-Interview-Tutor-Frontend"><strong>Frontend</strong></a> &nbsp;·&nbsp;
  <a href="#architecture"><strong>Architecture</strong></a> &nbsp;·&nbsp;
  <a href="https://github.com/fedorakooo/AI-Interview-Tutor/issues"><strong>Issues</strong></a>
</p>

---

## Private beta goals

The beta is designed for junior and mid-level developers targeting **Python Backend Engineer**, **AI Engineer**, **ML Engineer**, or **Data Scientist** roles. Python is the programming language for the beta, and English is used for the interface, interviews, feedback, and learning materials.

| Stage | Planned candidate experience |
| --- | --- |
| Set a goal | Join with a beta registration code, select a role and seniority, and optionally add a CV or a target job description. Keep a separate roadmap for each goal and carry relevant skill evidence across goals. |
| Take an interview | Start with a spoken diagnostic. Return for a one-click Smart Interview, configure a Custom Interview, or use a job description for a Vacancy Interview. Choose Strict, Flexible, or Guided mode to control when the tutor can offer help. Voice sessions aim to support hands-free turn-taking, thinking pauses, and the ability to interrupt the tutor. |
| Review the evidence | See the questions, answers, and help received alongside the evaluation. The report gives a session score. Each goal has a separate readiness verdict based on skill coverage, independent answers, and consistency across sessions. |
| Practice a gap | Follow a recommended learning module with references and exercises, or choose a topic to practice independently. |
| Confirm improvement | Answer a fresh question without assistance. Use the resulting evidence to update the shared knowledge profile and the next action for each goal. |

For example, a backend candidate asks for a hint about database transactions during a flexible interview. The report records the hint and suggests an exercise. In a later interview, the tutor presents a different transaction scenario so the candidate can demonstrate the skill independently.

The beta plans to retain transcripts and reports for review and discard audio after live processing.

The pilot will test whether candidates voluntarily return for another interview after targeted practice. It will also track first-interview completion, feedback usefulness, practice uptake, and unaided improvement.

## What the backend provides today

- **Employer assessment interviews.** Recruiter-defined assessments use invitation links and a text WebSocket protocol. The interview engine tracks topic coverage, question limits, and time, and stores conversation events for replay.
- **Assessment reports.** The reporting pipeline extracts evidence from candidate answers, verifies quotes against the transcript, and uses structured evidence to compute assessment scores.
- **PDF CV analysis.** A background worker fetches uploaded PDFs from S3-compatible storage, extracts text with Docling, and stores structured CV data in MongoDB.
- **Accounts and notifications.** User management handles authentication and assessment invitations. Transactional emails are delivered asynchronously through AWS SES.

---

## Quick start

### Backend with Docker Compose

Install Git and Docker with the Compose plugin. Have an API key available for your configured LLM provider.

```bash
git clone https://github.com/fedorakooo/AI-Interview-Tutor.git
cd AI-Interview-Tutor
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

### Web app

With the backend running, use Node.js 20.9 or later and run these commands from the **parent directory** of the backend checkout.

```bash
git clone https://github.com/fedorakooo/AI-Interview-Tutor-Frontend.git
cd AI-Interview-Tutor-Frontend
cp .env.local.example .env.local
npm ci
```

For the direct-access setup, set these values in `.env.local` before running `npm run dev`:

```dotenv
NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
NEXT_PUBLIC_WS_BASE_URL=ws://localhost:8001
```

Run `npm run dev` and open [localhost:3000](http://localhost:3000). The current backend interview socket serves employer assessment attempts. The candidate beta workflow described above is a product goal.

---

## Architecture

The Next.js frontend uses REST for API requests and WebSocket for interview sessions. A configured gateway can route both through one address. RabbitMQ carries background work and events between services.

| Component | Responsibility |
| --- | --- |
| [User Management](user-management-service/) | Authentication, accounts, organizations, assessment invitations and attempts, and CV uploads |
| [Interview](interview-service/) | Live interviews, session recovery, transcript evidence, and assessment reports |
| [Analyze](analyze-service/) | PDF text extraction and structured CV analysis |
| [Notification](notification-service/) | Transactional email delivery |
| [Shared libraries](libs/) | JWT handling, shared data and message contracts, and observability helpers |

For CV analysis, User Management places the PDF in object storage and publishes a job to `cv-analyze-stream`. Analyze processes the PDF and publishes a result on `cv-analysis-results`. Interview completion is propagated separately through the `assessment-completed` event.

## Tech stack

| Layer | Technologies |
| --- | --- |
| Web | Next.js, React, TypeScript |
| Backend | Python 3.12, FastAPI, Pydantic |
| AI and document processing | Pydantic AI, LangChain, Docling |
| Persistence | PostgreSQL, MongoDB, Redis, S3-compatible object storage |
| Messaging and email | RabbitMQ, AWS SES |
| Local development | Docker Compose |

The [production Compose overlay](docker-compose.prod.yaml) hides infrastructure ports. Starting the `nginx` service also requires a gateway configuration at the paths mounted by the [base Compose file](docker-compose.yaml).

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
