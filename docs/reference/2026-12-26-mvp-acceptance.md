---
type: Reference
description: What was run to accept milestones 1 and 2 of the MVP, with the results and everything that is not verified
status: active
---

# MVP acceptance, 2026-12-26

The criteria are in the [migration plan](../migration-plan.md). This document says how they were checked and what is
still open. Nothing was deployed.

## Checks of the final code

The code of Core and the workers is at `71e5f39`. Later commits change one e2e test and documents. The Frontend is at
`9633543`, Infra at `948d69e`.

| Check | Result |
|---|---|
| `pre-commit run --all-files`, with mypy | Passed |
| Unit tests: Core, Runtime, report worker, email worker | 863, 368, 86 and 68 passed |
| Tests of `contracts`, `ai_providers` and `jwt_handler` | 173, 59 and 18 passed |
| `tests/architecture` and `tests/conventions` | 67 passed |
| `tests/ops` on Linux | 62 passed |
| Integration tests of the reports and of the event consumer | 43 passed |
| `scripts/run_e2e.sh` on a stack from empty volumes | 55 passed. Then the death of Core and of Runtime during an interview, the search for secrets in the logs and the monitor with a real dead letter passed too |
| `scripts/run_e2e.sh --check-outage interview-service` | The tests fail without the service, as they must |
| Closed package at `838ed3e` on this Core, `scripts/check_image.sh` | 225, 5 and 2 passed. Migrations, comparison of models and tables, and the start passed |
| Personal scenario in the browser, open edition from empty volumes | Passed: sign-up, consent, CV, interview, report, repeat, progress, interview from a job description, sign-out and sign-in |

## Checks of an earlier commit of the same branches

They were not repeated on the final code, because the owner asked for a short final check.

| Check | Commit | Result |
|---|---|---|
| All integration tests of Core | `e590a7f` | 703 passed, 1 failed. The failure was a real race, fixed in `1ada42d`. The test then passed 13 times in a row |
| Integration tests of assessment, billing and training with the report fixes | `f15dc83` | 91, 149 and 117 passed |
| Integration tests of the email and report workers | `61e20c8` | 12 and 5 passed |
| Frontend: unit tests, build, Playwright with a fake backend | `125b58e` | 995 and 88 passed. Only a test helper changed later |
| Infra: `make test-gateway` | `948d69e` | 8930 requests to each of the two gateway configurations, none reached the internal API |
| Restore of a backup on a second stand | `8fb8487` | 55 tables equal. Report, transcript, plan and CV file are the same, and a new interview got its report |
| Death of each of six services during an interview | `8fb8487` | One report, one charge and no dead letter each time |

## Live model

The runs used small sets on a live model. Expected answers were read by an agent, not by a person.

| Control set | Result | Changed after the run |
|---|---|---|
| Hints do not give the answer away | 54 texts, no leak | No |
| Levels of answers | 15 cases three times, no deviation. The set ran in parts, not in one run | No |
| Attacks in a job description | 86 checks, no failure | Filters of pasted text and of links |
| Summaries of an employee | 42 texts, no violation | Language check of a summary |
| CV analysis, old and new code | 6 synthetic CVs, no lost field | No |

Unit tests cover the changed filters. They were not run on a live model again.

## Upgrade that removes the hiring data

A stand of `eaa39d9` with synthetic data was upgraded to `60c826d`.

- Worked: the backup was equal to the database (61 tables), the migrations removed the hiring tables and kept the
  other data, and the way back (restore, previous images) gave the same rows and a working interview.
- Failed: the new one-shot service `rabbitmq-policy` ended with an error, so Core did not start. The broker answers a
  ping before it can take a policy. Fixed in `5146f1e`. The service then started on five empty volumes and on an
  existing one.
- **The whole upgrade was not repeated after the fix.** Repeat it on a copy of the real data before a deployment.
- The number of `interview.sessions` went from 5 to 4. It is probably the interview of a candidate. Not confirmed.

## Not verified

- The corporate scenario in the browser on a real stand: assignment, result and summary. Its parts are covered by the
  tests of the closed repository and by Playwright with a fake backend.
- The scenario with an invitation on a real stand stopped on a mistake of the test: two people had the same phone
  number. The helper is fixed, the scenario was not repeated.
- 20 simultaneous interviews. The [load test](../load-test.md) of 2026-12-24 measured the engine only, without reports
  and without sessions created through Core.
- CI on GitHub: nothing is pushed yet.
- The CV worker outside of e2e: its unit tests do not run on Windows.
- `test_accepted_email_stays_sent_after_a_failed_goodbye` failed several times on a loaded Windows machine and passed
  in the final run. The reason is not known.

## Decisions of the owner

- Licence and the edition of every function ([ADR-0006](../adr/0006-open-core-licence-and-editions.md)).
- Prototype with ten people, and the rating of at least ten interviews by a person.
- Prices and the number of interviews for a seat.
- Terms of the model provider against the text of the CV consent. Legal opinion on the summaries.
- 62 links of the source catalogue.
- Term of the backups, see [data retention](2026-12-26-data-retention.md).

## Code anchors

- `scripts/run_e2e.sh`
- `scripts/ops/backup.sh`
- `scripts/ops/restore.sh`
- `scripts/ops/monitor.sh`
- `tests/e2e/test_interview_lifecycle.py`
- `apps/platform-core/tests/live/check_attack_texts.py`
