# End-to-end tests

The suite runs the personal flow, the interviews, the organizations, the OpenAPI checks and the checks of the
database roles against a disposable Compose stack.
It guards current behaviour, so a failure means that behaviour or a public contract changed.

## Run

You need Docker with Compose v2.24 or later and Bash (Git Bash on Windows). Python is not needed on the host.

```bash
bash scripts/run_e2e.sh
```

| Option | Effect |
| --- | --- |
| `--runs 3` | Run three times in a row, each time from empty volumes |
| `--build-only`, `--no-build` | Build the images and exit, or use the images that exist |
| `--stop SERVICE` | Stop a service before the tests; the script must then exit with an error |
| `--check-outage SERVICE` | Check that the tests pass with the service and fail without it, see below |
| `--update-snapshots` | Save the current OpenAPI schemas, see below |

The first build takes long because the analyze-service image is about 2.8 GB.
Set `E2E_IMAGE_TAG` to use images with a tag other than `e2e`.

The Compose project is `ait-e2e`. The script always removes its containers and volumes, also after a failure.
The stack publishes no ports, has no route to the internet and does not read your `.env` file.
After a failure, redacted container logs are in `e2e-logs/`.

Before the tests, the script compares the names of the secret variables in each container with a list of allowed names.
If a service needs a new secret, add it to `check_credentials` in `scripts/run_e2e.sh`.

After the suite, the script does the checks that a test cannot do alone:

1. The tests with the markers `core_outage` and `runtime_outage` run alone. They print lines such as `CORE_OUTAGE: stop`,
   and the script stops, kills, pauses or starts a container at these lines. The first one ends an interview while Platform
   Core is stopped. The second one kills Interview Runtime in the middle of a reply and goes on after its restart. Their
   output is in `e2e-logs/core-outage.txt` and `e2e-logs/runtime-outage.txt`.
2. `log_check.py` reads the logs of all services and looks for tokens, passwords, email addresses, accounts and the texts of
   the interviews and the CV. It prints the kind and the line of a finding, never the value.
3. `scripts/ops/monitor.sh` must be quiet. Then the script sends a broken message, and the monitor must report the dead
   letter queue.

## Update the OpenAPI snapshots

`test_openapi_snapshots.py` compares `/openapi.json` of the HTTP services with `snapshots/` and prints the diff.
If the contract change is intended, update the files and review their diff with the code change:

```bash
bash scripts/run_e2e.sh --update-snapshots
git diff tests/e2e/snapshots
```

OpenAPI does not describe the interview WebSocket. `test_interview_reconnect.py` checks that protocol.

## What replaces the external services

| Dependency | Replacement |
| --- | --- |
| OpenAI API | `fakes/llm_server.py`, reached through `OPENAI_BASE_URL`. It answers from `scenario.py` and records every request that it does not expect, which fails the tests. `GET /calls` lists the tokens of its replies. |
| Amazon SES | `fakes/ses_server.py`, reached through `AWS_ENDPOINT_URL_SES`. It keeps emails in memory. |
| Amazon S3 | LocalStack, as in the main Compose file |
| Docling model download | The `docling-models` image, with the revision and checksum of the model pinned |

The tokens of the email verification, the password reset and the workspace invitation exist only in the emails, so the
tests read them from the fake SES server.
Production code has no test hooks.

`test_interview_lifecycle.py` also checks that the report is ready within 60 seconds after the end of an interview.
After the tests the script searches the logs for secrets, follows one interview with `scripts/ops/trace_interview.sh` and
checks that `scripts/ops/monitor.sh` reports a dead letter.

## A missing service fails the suite

Nothing here skips. A run in which a test is skipped fails, and the tests do not restart a stopped service.
CI checks it with `bash scripts/run_e2e.sh --no-build --check-outage interview-service`. It runs the tests of the service,
stops it and runs them again. The command succeeds only when the tests pass first and pytest reports failed tests after the
stop, so a wrong name or a stack that does not start is an error. For a service without its own fast tests it runs the whole
suite twice.

## Limits

- OCR and table recognition are off, because they need more models. The CV is a generated PDF with a text layer.
- The fake LLM checks the wiring and the stored results, not the quality of prompts.
- `test_interview_reconnect.py` reconnects once after a TCP reset and once while the server still holds the old connection. If a reply takes
  more than 2 seconds after such a reconnect, the server answers with the retryable error `session_busy` instead, and
  the client must send the turn again or reconnect. The suite does not cover that case.
- CI frees disk space before the build and removes the build cache after it, because of the analyze-service image.
  If the hosted runner still runs out of space, build that image separately and pull it from a registry.
