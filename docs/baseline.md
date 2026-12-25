---
type: Document
description: Test baseline recorded for migration step 0.2
status: done
---

# Test baseline (migration step 0.2)

| Item | Value |
|---|---|
| Date | 2026-12-16 |
| "Before" | `dev` at `4b2c801dff499b9d5f45f5ff5dff307fa8bc300c` |
| "After" | Uncommitted working tree on `feat/migration-stage-0`, including the step 0.3 changes |
| Environment | Local `python:3.12-slim` container, Poetry 2.1.3, Docker 29.8.2 on Windows 11 |
| Services | `postgres:12`, `redis:8.0` (CI uses `redis:8`), `rabbitmq:4.1-management` |
| Keys | Development RSA fixtures from `tests/fixtures` |

**Status: all test suites and the lint job pass locally.** The hosted CI has not run on these changes.

## Test results

| Suite | Before: passed / failed / skipped | After: passed / failed / skipped |
|---|---|---|
| shared_models | 114 / 0 / 0 | 114 / 0 / 0 |
| jwt_handler | Did not run: `Command not found: pytest` | 17 / 0 / 0 |
| user-management, unit | 141 / 1 / 0 | 142 / 0 / 0 |
| user-management, integration, with the old CI database name | 0 / 43 errors / 0 | Not applicable: name changed |
| user-management, integration, with a `*_test` database | 43 / 0 / 0 | 53 / 0 / 0 |
| interview, unit | 236 / 0 / 0 | 236 / 0 / 0 |
| analyze, unit | 0 tests run, 4 modules failed to import | 25 / 0 / 0 |
| notification, unit | 18 / 0 / 0 | 18 / 0 / 0 |

The ten extra integration tests come from step 0.3. No test was skipped or disabled.

## Failures and resolutions

| Failure | Cause | Resolution |
|---|---|---|
| analyze: two modules import `src.agent.errors.cv_parser` | `4d02673` turned the package into the module `src/agent/errors.py` | Imports updated |
| analyze: three modules import `ExtractionQualityError` (one is also in the row above) | `4d02673` replaced the length and keyword heuristic with a check for empty text, and deleted `extraction_quality.py`, but left its tests | Tests moved to the current behaviour, see below |
| jwt_handler: `pytest` not found | `pytest` was neither declared in `pyproject.toml` nor locked | Added a dev group with `pytest` and regenerated the lock; versions already locked did not change |
| user-management: login test finds no log record | Missing code, not test isolation: `a4b0fe1` removed `print(username, password)` without adding a safe log record | `LoginUserUseCase` logs a warning with the user ID only; the no-password-leak assertions are unchanged |
| user-management: integration job | Fixtures drop tables, so they refuse databases not named `test_*` or `*_test`; CI used `user_management` | `ci.yml` now uses `user_management_test`; the guard is unchanged |

### Analyze tests that changed meaning

The three `TestExtractionQuality` tests called a function that no longer exists, so they were removed.
Their inputs are now cases of the use-case success test. Short unstructured text (`"abc"`) used to be
rejected and is now expected to be **accepted**, which is what the code does. Empty and whitespace-only
text is expected to fail with `EXTRACTION_EMPTY`. If the old quality gate was removed by mistake,
restore it in the source and revert this expectation.

## Lint

`poetry run pre-commit run --all-files`, run on clean copies that include untracked files and exclude `tests/e2e`
(step 0.4, in progress):

| Hook | Before | After |
|---|---|---|
| trailing-whitespace, check-added-large-files | Pass | Pass |
| end-of-file-fixer | 1 file | Pass |
| black | 32 files | Pass |
| ruff | 19 findings, 3 needed a manual fix | Pass |
| mypy, user-management | 5 errors in 4 files | Pass |
| mypy, interview | 38 errors in 14 files | Pass |

- The hook configuration was not changed and no new `type: ignore` or `noqa` was added.
- Automatic fixes touched 34 files. 32 of them have the same syntax tree as before apart from import order; the other
  two lost an unused import and the quotes around an annotation.
- 21 files were edited by hand, two of which also had automatic fixes.
- None of the six mypy errors in production code was a runtime bug. The annotations were too narrow or too wide for
  correct code. One changed a port: `IAssessmentCompletedPublisher` now declares `close()`, which the service already
  called at shutdown and the RabbitMQ implementation already had.
- One test became stricter: `test_start_token_cannot_open_an_interview` expects `InvalidTokenError`, not any exception.

## Image builds

| Image | Result |
|---|---|
| user-management-service | Built, including step 0.3 changes |
| interview-service | Built |
| notification-service | Built |
| analyze-service | Built in about 21 minutes, 9.43 GB because it includes the CUDA build of torch; may be tight on a hosted runner (not checked) |

## Compose images (for step 0.4)

| Image | Result |
|---|---|
| `bitnami/mongodb:latest` | Pulled (MongoDB 9.0.9). Healthy in about 8 s with the compose environment and health check; the app user can write, and data survives container re-creation |
| `localstack/localstack:2.1` | Pull confirmed |
| `postgres:12`, `redis:8.0`, `rabbitmq:4.1-management` | Available in the registry; already present locally and running during the tests |

`latest` is not pinned, so the MongoDB major version can change without a commit. `docker-compose.yaml` was not changed.

## Other finding

When Uvicorn loads user-management, `dictConfig` disables the existing `uvicorn.error` and `uvicorn.access`
loggers, because `config.yaml` does not set `disable_existing_loggers: false`. Not changed here.

## Not verified

- The images after the lint cleanup: they were built before it.
- Hosted GitHub Actions: nothing was pushed, so the `ci.yml` change has not run there.
- CI with the `CI_PUBLIC_KEY` and `CI_PRIVATE_KEY` secrets, and integration tests against `redis:8`.
- The full compose stack, and starting the built service images as running services.
- The service-level compose files, including `bitnami/mongodb:5.0` in `analyze-service/docker-compose.yaml`.
