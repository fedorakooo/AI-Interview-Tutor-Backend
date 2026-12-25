# AI Interview Tutor Backend

Python applications for interview practice, assessment, CV analysis and notifications.

## Requirements

Use Python 3.12, Poetry 2, Bash and GNU Make. Docker Compose is required for the local stack.
For Next.js and Nginx, follow [Infra](https://github.com/fedorakooo/AI-Interview-Tutor-Infra).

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

## Quick start

**Upgrading an existing deployment?** Startup migrations permanently remove hiring records. Follow the [backup and migration procedure](docs/reference/2026-12-25-local-storage.md#update-from-a-version-with-the-hiring-flow) before starting.

For direct access from this repository, create your local configuration once.

```bash
test -f .env || cp .env.example .env
```

Set matching RSA PEM keys in PUBLIC_KEY and PRIVATE_KEY, the selected model providers' API keys,
ASSESSMENT_INTERNAL_SERVICE_TOKEN and all five PostgreSQL role passwords. Configure SMTP or SES for email.
Keep local credentials out of Git. See the [template](.env.example) and
[storage upgrade instructions](docs/reference/2026-12-25-local-storage.md) before reusing a database volume.

```bash
make dev
docker compose ps
curl --fail http://localhost:8001/health/ready
curl --fail http://localhost:8002/health/ready
```

Stop the direct stack with `docker compose -f docker-compose.yaml -f docker-compose.dev-direct.yaml down`.
Named volumes remain. The direct overlay publishes application ports for local development.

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

## Development

Run `make help` for targets and service names. Install one component or omit SERVICE for all eight.

```bash
make setup SERVICE=platform-core
make check-fast
make check SERVICE=platform-core
```

Each component has its own Poetry environment. Run `poetry run pre-commit install` for optional local hooks.
Use `make format` to apply formatting. The check targets leave source files unchanged.

## Testing

- `make test-unit SERVICE=contracts` runs one suite. Omit SERVICE to run all unit suites.
- `make architecture` and `make conventions` check imports, source conventions and local document links.
- `make test-integration SERVICE=platform-core` resets a component-specific test database.
  Use disposable local dependencies matching the [CI services](.github/workflows/ci.yml).
  Never point these suites at shared databases or brokers.
- `make test-e2e` starts a disposable Compose stack. See the [E2E prerequisites](tests/e2e/README.md).

## Documentation

Use the [documentation index](docs/index.md), [glossary](GLOSSARY.md) and
[WebSocket protocol](apps/interview-runtime/src/api/v1/schemas/interview_protocol.py).
The [migration plan](docs/migration-plan.md#ход-работ) tracks unfinished work and verification.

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
