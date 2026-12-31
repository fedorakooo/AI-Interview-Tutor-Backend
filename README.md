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

For direct access from this repository, create your local configuration once. `make env` writes `.env` with a new pair of
RSA keys, random passwords and the models of one provider: `openai` (default), `openrouter` or `google`.
It needs OpenSSL, which Git Bash has, and never changes a file that exists.

```bash
make env PROVIDER=openrouter
```

Then edit `.env`. Keep it out of Git.

1. Set the key of the provider: `OPENAI_API_KEY`, `OPENROUTER_API_KEY` or `GOOGLE_API_KEY`.
2. Choose how emails are sent. The template selects AWS SES with empty keys, so **no email leaves**, and an account without
   a confirmed address cannot start an interview. For local work use a mail catcher, see below.

To change the provider later, change `LLM_PROVIDER` and every variable that ends in `_MODELS`: `INTERVIEW_EVALUATOR_MODELS`,
`INTERVIEW_INTERVIEWER_MODELS`, `INTERVIEW_HINT_MODELS`, `REPORT_MODELS`, `TRAINING_DRAFT_MODELS` and
`LEARNING_MATCH_MODELS`. A value is `provider:model`, for example `openrouter:openai/gpt-4o-mini`. `TEXT_MODELS` and
`QUIZ_MODELS` follow `REPORT_MODELS` while they are empty. A model must support structured output.

If you reuse a database volume, read the [storage upgrade instructions](docs/reference/2026-12-25-local-storage.md) first.

```bash
make dev
docker compose ps
curl --fail http://localhost:8001/health/ready
curl --fail http://localhost:8002/health/ready
```

The two HTTP services answer after about a minute. The three workers have no health check and nothing waits for them:
they are ready when `docker compose logs analyze-service ai-processing-service notification-service` shows
`Consumer started` for each. Tasks that come earlier wait in the queue.

The first build downloads several gigabytes. The image of `analyze-service` alone has 2.8 GB, and the worker may use up to
4 GB of memory, so give Docker at least 8 GB. The first CV takes minutes longer than the next ones, because the worker then
downloads the Docling models from Hugging Face. They stay in the container, so a new container downloads them again.

Stop the direct stack with `docker compose -f docker-compose.yaml -f docker-compose.dev-direct.yaml down`.
Named volumes remain. The direct overlay publishes application ports for local development.

### Emails in local work

A mail catcher takes every email and shows it on a page. Any SMTP server without a login works, for example Mailpit.
Start it after `make dev`, in the network of the stack:

```bash
docker run --detach --name mailpit --network ai-interview-tutor_backend --publish 127.0.0.1:8025:8025 axllent/mailpit
```

Set these values in `.env` and repeat `make dev`. The emails are at http://localhost:8025.

```dotenv
EMAIL_PROVIDER=smtp
SMTP_HOST=mailpit
SMTP_PORT=1025
SMTP_SECURITY=none
SMTP_SENDER_EMAIL=noreply@example.com
```

The links in the emails open the frontend at `http://localhost:3000`. Without it, send the token of the link yourself:
`curl -X POST http://localhost:8002/api/v1/auth/verify-email/<token>`.

### Administrator and plans

No route makes an administrator of the platform. Sign up, then run this command and sign in again, because the role is a
part of the token:

```bash
docker compose exec platform-core python -m platform_core.make_administrator <username>
```

A new organization has no interviews until an administrator gives it a plan, `team` or `team_pilot`. A personal workspace
starts with a trial and gets `pro` the same way.

```bash
curl --fail -X PUT http://localhost:8002/api/v1/billing/admin/workspaces/<workspace id>/subscription \
  -H "Authorization: Bearer <access token>" -H "Content-Type: application/json" \
  -d '{"plan": "team", "seats": 5, "period_end": "2027-12-31T00:00:00Z"}'
```

With `SINGLE_ORGANIZATION=true` there are no plans, and this step is not needed.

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

Use the [project map](CLAUDE.md), [coding rules](AGENTS.md#naming-and-structure), [documentation index](docs/index.md), [glossary](GLOSSARY.md) and
[WebSocket protocol](apps/interview-runtime/src/api/v1/schemas/interview_protocol.py).
The [migration plan](docs/migration-plan.md#ход-работ) tracks unfinished work and verification.

`bash scripts/run_failures.sh` kills every service in the middle of an interview and checks that nothing is lost or charged twice. `bash scripts/run_load.sh` measures many interviews at the same time, see the [results](docs/load-test.md).

`scripts/release/build_images.sh <version> [service...]` builds `$IMAGE_REGISTRY/<service>:<version>`, by default under `ai-interview-tutor`, and publishes nothing.

`scripts/cv_comparison/run.sh openai|openrouter|google` compares CV analysis with the former LangChain version in Docker. The replies come from a local server. With `--live` the synthetic CVs go to the provider, with the key from the environment. The results stay in `cv-comparison-results`.

## Operations

| Script | Purpose |
| --- | --- |
| [monitor.sh](scripts/ops/monitor.sh) | Checks the services, the queues, the outbox and the reports |
| [backup.sh](scripts/ops/backup.sh) | Saves PostgreSQL, and with `--check` compares a restored copy |
| [restore.sh](scripts/ops/restore.sh) | Replaces the database with a copy, and keeps the replaced one |
| [files.sh](scripts/ops/files.sh) | Saves the CV files from the S3 storage and puts them back |
| [trace_interview.sh](scripts/ops/trace_interview.sh) | Collects the path of one interview |
| [add-core-service-role.sh](infra/postgres/add-core-service-role.sh) | Adds the role `core_service` to an existing database before the migration |

They work with the Compose project `ai-interview-tutor`. Set `COMPOSE_PROJECT_NAME` for a stack with another name.

- `backup.sh <file> [--check]` leaves out the CV files, which are in S3. The copy holds personal data, so encrypt it and
  delete it after the retention period of the backups.
- `restore.sh <file> --yes` needs a stack where only PostgreSQL runs. The copy must come from the same or an older version
  of the application, because migrations only go forward.
- `files.sh save|restore <file.tar>` needs a running Platform Core, which has the storage settings. To move the files to
  another storage, save them, change `S3_*`, start the stack and restore them. The archive holds personal data.
- `trace_interview.sh <session id>` prints no texts and no addresses.

### Monitoring

Nothing runs `monitor.sh` by itself, so schedule it on the server. It prints a line with `ALERT` for every problem and ends
with the code 1. It notices a service that does not run, a message in a dead letter queue, a queue without a consumer,
messages that are not sent for 2 minutes and reports that are not ready after 10 minutes. The argument is the period in
minutes for the logs, so make it a little longer than the time between two runs.

| Variable | Default | Purpose |
| --- | --- | --- |
| `MONITOR_SERVICES` | The applications, PostgreSQL, Redis and RabbitMQ | Services that must run |
| `MAX_OUTBOX_AGE` | 120 | Age of the oldest unsent message in seconds |
| `MAX_REPORT_AGE` | 600 | Age of the oldest unfinished report in seconds |

With cron, `MAILTO` gets the output of a run only when the check fails:

```cron
MAILTO=admin@example.com
*/5 * * * * cd /opt/AI-Interview-Tutor-Backend && { out="$(scripts/ops/monitor.sh 6 2>&1)" || echo "$out"; }
```

With systemd, the timer starts the check, and a failed unit starts your notification through `OnFailure`:

```ini
# /etc/systemd/system/ait-monitor.service
[Unit]
OnFailure=<your notification unit>
[Service]
Type=oneshot
WorkingDirectory=/opt/AI-Interview-Tutor-Backend
ExecStart=/opt/AI-Interview-Tutor-Backend/scripts/ops/monitor.sh 6

# /etc/systemd/system/ait-monitor.timer
[Timer]
OnCalendar=*:0/5
[Install]
WantedBy=timers.target
```

`systemctl enable --now ait-monitor.timer` turns it on.

See the [CI workflow](.github/workflows/ci.yml).

## License

The backend is licensed under the [Apache License 2.0](LICENSE).
