---
type: ADR
description: Keep the Runtime journal in PostgreSQL under its own schema
status: accepted
date: 2026-12-16
---

# ADR-0002: Replace MongoDB with PostgreSQL

## Status

Accepted. See [migration progress](../migration-plan.md#ход-работ) for implementation and verification. Implements D21 and supersedes D22.

Sources: R7 and R3 in [migration plan, section 2](../migration-plan.md#2-принятые-решения), and its [section 3.3](../migration-plan.md#33-владение-данными) and steps 1.2 and 4.2-4.5; D20, D21 and D22 in the [architecture review](../architecture-review-summary.md#6-approved-decisions-register).

## Context

- MongoDB holds the interview journal and documents. PostgreSQL holds transactional business data.
- The review set PostgreSQL, including JSONB and the interview journal, as the target (D21), but kept both databases until a comparison study (D22).
- There is no data that must not be lost (R3).

## Decision

1. Move fully to PostgreSQL in milestone 1 and remove MongoDB in step 4.5.
2. Replace the D22 study with contract tests and a load measurement. One contract suite runs against MongoDB, PostgreSQL and the fake implementation.
3. Store the interview journal in the `interview` schema, with event payloads in JSONB. `(session_id, seq)` is the primary key and `event_id` is unique.
4. Give each schema its own database user without rights to other schemas.
5. Select the implementation with `JOURNAL_BACKEND` during the transition. Do not write to both stores and do not transfer MongoDB data.

## Consequences

- Several events can be written in one transaction, which step 4.3 uses for atomic evidence and completion.
- Until step 4.5, `JOURNAL_BACKEND=mongo` is the rollback. Sessions created in PostgreSQL then become unavailable, which is acceptable for test data.
- Step 4.4 must confirm the choice with numbers before MongoDB is removed. The load has not been measured yet.
- If the thresholds are missed, the cause is investigated first. Returning to MongoDB is considered only if measurements show that PostgreSQL itself is the limit.
- After step 4.5 the system no longer needs the MongoDB service, volume or client libraries.

## Code anchors

- `apps/interview-runtime/src/infrastructure/postgres/tables.py`
- `apps/interview-runtime/migrations/versions/`
- `infra/postgres/init/01-roles-and-schemas.sh`
