---
type: Reference
description: How long every store keeps personal data, and what is left after an account is deleted
status: active
---

# Data retention

The terms are read from the code on 2026-12-26. The owner of an installation has to set two more: backups and
container logs.

## Terms

| Data | Term |
|---|---|
| Personal workspace | Until the person deletes it, or 731 days without activity. A notice goes out 30 days before |
| Interviews of an organization | `retention_days` of the organization, 365 by default |
| Texts of a former member, data of a closed organization | 30 days |
| Invitation | 7 days |
| Data export, its download link | 1 day, 5 minutes |
| CV file without a record | 1 day |
| Published messages in the outbox of Core and Runtime | 14 days. The body of an email or a CV job is erased when it is published |
| Messages in the task queues, the result queues and every `*.dlq` queue | 7 days in each queue. A task that fails goes to the `*.dlq` queue, where a new term of 7 days starts |
| Event queues of Core | No term. An event is not sent again, and it names no person |
| `notification.deliveries`, inbox of consumed events | No term. They hold no address and no text |
| Container logs | By size, 3 files of 10 MB for each container. Some lines hold a user id |
| **Backups** | **Not set. The owner decides, see below** |

## After an account is deleted

PostgreSQL, Redis and S3 hold no content and no contact data of the person. Bare ids stay on purpose:

- The user id stays in `account_deletions`, `audit_records` and as the author of a template of an organization.
- The id of the personal workspace stays in `audit_records`, `credit_ledger`, `outbox_messages`,
  `paid_subscriptions` and `payment_checkouts`.
- The id of an erased interview stays in `interview.sessions` with the time of the deletion, so a late write cannot
  bring the interview back.

A message that is already in a queue disappears within 7 days. If a worker takes it at the end of this term and fails,
it stays in the `*.dlq` queue for up to 7 days more, so the longest time is about 14 days. A backup keeps the data until
it is deleted.

## Backups

`scripts/ops/backup.sh` never deletes an old copy. Choose a term, delete older copies on a schedule and name the term
in the privacy notice. `scripts/ops/restore.sh` keeps the replaced database next to the restored one. It holds personal
data too, so drop it when the restored application works.

## Code anchors

- `apps/platform-core/src/platform_core/workspaces/policies.py`
- `apps/platform-core/src/platform_core/identity/entities.py`
- `apps/platform-core/src/platform_core/data_export/entities.py`
- `apps/platform-core/src/platform_core/candidate_profile/policies.py`
- `apps/platform-core/src/platform_core/platform/messaging/cleanup.py`
- `libs/contracts/contracts/messaging/delayed_retry.py`
- `docker-compose.yaml`
- `apps/platform-core/tests/integration_tests/assessment/test_account_erasure.py`
