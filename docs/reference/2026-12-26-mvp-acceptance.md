---
type: Reference
description: What was run to accept milestones 1 and 2 of the MVP, with the results and everything that is not verified
status: active
---

# MVP acceptance

The criteria are in the [migration plan](../migration-plan.md). This document says how they were checked and what is
still open. The first check was on 2026-12-26, the second on 2026-12-28. Nothing was deployed.

## Checks of 2026-12-28

`3c3ea2d` is the state of `dev` after the first check. The commits after it are on the branch
`test/mvp-acceptance-final`.

| Check | Commit | Result |
|---|---|---|
| `pre-commit run --all-files`, with mypy | `a4220d9` | Passed |
| Unit tests of Core | `a4220d9` | 881 passed |
| Architecture, conventions and the order of the Compose services | `a4220d9` | 68 passed |
| Unit tests of Runtime, report worker, `contracts`, `ai_providers` and `jwt_handler` | `6dbb4c7` | 368, 86, 173, 59 and 18 passed |
| All integration tests of Core, in the three parts of CI | `6dbb4c7` | 180, 255 and 275 passed |
| Integration tests of Runtime, report worker and email worker | `6dbb4c7` | 67, 5 and 12 passed |
| CV worker, all tests with a broker of its own | `6dbb4c7` | 66 passed |
| Unit tests of the email worker | `304c642` | 68 passed three times |
| `tests/ops` on Linux | `6dbb4c7` | 62 passed |
| `scripts/run_e2e.sh` from empty volumes, with the search for secrets in the logs and the trace of an interview | `6dbb4c7` | Passed |
| `scripts/run_failures.sh`: death of RabbitMQ, Redis, Core, Runtime and three workers | `6dbb4c7` | No lost event and no double charge |
| Frontend: lint, types and unit tests | `e043789` | Passed, 1005 tests |
| Frontend: Playwright with a fake backend | `73813ad` | 87 passed |
| Infra: `make test` | `2052a38` | Passed |
| Infra: `make test-gateway`, with the search for tokens in the logs | `b361612` | 8943 checks passed twice |
| Closed repository: `scripts/check_image.sh` | `d6823c9` | 228, 5 and 2 passed, with migrations, the comparison of models and tables, and the start |
| Closed repository: web application with the paid screens, lint, types and unit tests | Frontend `e043789` | Passed, 1177 tests |

### Scenarios in the browser

They ran on stands from empty volumes, with Core at `3c3ea2d`, Infra at `948d69e` and the paid edition. The answers came
from a **stand-in for the model**, so they prove the flow and say nothing about the quality of texts and scores.

| Scenario | Frontend | Result |
|---|---|---|
| Personal: sign-up, consent, CV, interview with a reload, a hint and a skipped question, report, repeat, progress, interview from a job description, history, log-out in two tabs | `a38d327` | Passed |
| Corporate: organization, invitation, sign-up of the member, roles | `b63f358` | Passed |
| Assignment: template, assignment, interview of the member, report, result, dashboard. Both people read the same summary, and the admin gets no transcript | `b63f358` | Passed |

### After the review

An independent review by agents found no critical defect. The confirmed remarks were fixed with tests: a restored tab
that opened the session of the previous person, a dropped CV file, an order inside a list in generated guidance, links
without a scheme, and Russian words that counted as Bulgarian. **The stands and the browser scenarios were not run again
after these fixes.** Unit tests cover them.

### CI on GitHub

CI failed on `dev` at `3c3ea2d`, because the integration tests of Core reached the limit of 15 minutes. They now run in
three jobs of 4 to 7 minutes. On 2026-12-30 all checks passed with the review fixes and the MFA changes of `dev`:

| Repository | Commit | Run |
|---|---|---|
| Backend, with e2e and the builds of the images | `5e7cc3d` | [52627108720](https://github.com/fedorakooo/AI-Interview-Tutor-Backend/actions/runs/52627108720) |
| Frontend, with Playwright and a fake backend | `0f765e6` | [52627005923](https://github.com/fedorakooo/AI-Interview-Tutor-Frontend/actions/runs/52627005923) |

## Checks of 2026-12-26 that were not repeated

| Check | Commit | Result |
|---|---|---|
| `scripts/run_e2e.sh --check-outage interview-service` | `71e5f39` | The tests fail without the service, as they must |
| Personal scenario in the browser, open edition from empty volumes | `71e5f39` | Passed |
| Restore of a backup on a second stand | `8fb8487` | 55 tables equal. Report, transcript, plan and CV file are the same, and a new interview got its report |

## Live model

The runs were before 2026-12-28 and used small sets. Expected answers were read by an agent, not by a person.

| Control set | Result | Changed after the run |
|---|---|---|
| Hints do not give the answer away | 54 texts, no leak | No |
| Levels of answers | 15 cases three times, no deviation. The set ran in parts, not in one run | No |
| Attacks in a job description | 86 checks, no failure | Filters of pasted text and of links |
| Summaries of an employee | 42 texts, no violation | Language check of a summary |
| CV analysis, old and new code | 6 synthetic CVs, no lost field | No |

Unit tests cover the changed filters. They were not run on a live model again.

### CV analysis, old and new code

No required field was lost. CVs 01, 02 and 06 gave the same result. The others differ:

| CV | Difference |
|---|---|
| 03 | The description of a project is shorter |
| 04 | Other words in the responsibilities, the role is filled, and Playwright is a framework instead of a tool |
| 05 | Spark is in the category "other" instead of "framework", and the levels of languages start with a capital letter |

## Upgrade that removes the hiring data

On 2026-12-28 a stand of `eaa39d9` with synthetic data was upgraded to `3c3ea2d`. The result was **failed**: the
database was right, but the procedure of that day was not.

- Worked: the new version started. The migrations removed 16 tables of Core and 3 tables of the Runtime. The accounts and
  reports that stay were equal. The way back gave the same 61 tables. Migrations on an empty database gave 55 tables.
- `interview.sessions` went from 10 to 7. The three sessions belong to the hiring flow, checked by their ids. All six
  interviews of workspaces stayed the same. This also explains the smaller number of the rehearsal on 2026-12-26.
- Failed: LocalStack lost the files of the CVs when its container was removed. The procedure now saves and restores them.
- Failed: three queues without a consumer stayed and made `monitor.sh` report an alert. The procedure now deletes them.
- Failed: the Runtime deleted its hiring data although Core refused the update. Its migrations now wait for those of
  Core, see `tests/ops/test_compose.py`.

**The corrected [procedure](2026-12-25-local-storage.md#update-from-a-version-with-the-hiring-flow) and the new order of
the migrations were not rehearsed.** Repeat the whole upgrade on a copy of the real data before a deployment.

## Not verified

The owner runs these checks:

- Both browser scenarios with a real model, and on the commits after the review.
- 20 simultaneous interviews with sessions from Core and with reports. The [load test](../load-test.md) of 2026-12-24
  measured the engine only.
- The rehearsal of the corrected upgrade.
- The control sets on a live model after the changes of the filters, and the cost of interviews of 15, 30, 45 and 60
  minutes.
- MFA in the browser on a real stand. It came to `dev` on 2026-12-29, after the scenarios.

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
- `scripts/run_failures.sh`
- `scripts/ops/files.sh`
- `tests/ops/test_compose.py`
