# AI Interview Tutor Backend

Python applications for interview practice, assessment, CV analysis and notifications.

## Requirements

Use Python 3.12, Poetry 2, Bash and GNU Make. Docker Compose is required for the local stack.
For Next.js and Nginx, follow [Infra](https://github.com/fedorakooo/AI-Interview-Tutor-Infra).

## Quick start

For direct access from this repository, create your local configuration once.

```bash
test -f .env || cp .env.example .env
```

Set matching RSA PEM keys in PUBLIC_KEY and PRIVATE_KEY, the selected model providers' API keys,
ASSESSMENT_INTERNAL_SERVICE_TOKEN and all four PostgreSQL role passwords. Configure SES for email.
Keep local credentials out of Git. See the [template](.env.example) and
[storage upgrade instructions](docs/reference/2026-12-25-local-storage.md) before reusing a database volume.

```bash
make dev
docker compose ps
curl --fail http://localhost:8000/health
curl --fail http://localhost:8001/health/ready
curl --fail http://localhost:8002/health/ready
```

Stop the direct stack with `docker compose -f docker-compose.yaml -f docker-compose.dev-direct.yaml down`.
Named volumes remain. The direct overlay publishes application ports for local development.

## Development

Run `make help` for targets and service names. Install one component or omit SERVICE for all nine.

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

## License

[Apache License 2.0](LICENSE).
