---
type: ADR
description: Move business modules to Platform Core while keeping a single writer per table
status: accepted
date: 2026-12-16
---

# ADR-0001: Migrate incrementally into a new Platform Core

## Status

Accepted. See [migration progress](../migration-plan.md#ход-работ) for implementation and verification.

Sources: R2, R3 and R5 in [migration plan, section 2](../migration-plan.md#2-принятые-решения), and its [section 4](../migration-plan.md#4-правила-миграции) and steps 2.1 and 5.12; D19 and D25 in the [architecture review](../architecture-review-summary.md#6-approved-decisions-register).

## Context

- The target is a hybrid: a modular monolith (Platform Core), Interview Runtime and workers (D19).
- The review chose to build the new architecture in parallel and reuse proven logic after checking it (D25).
- `user-management-service` is too broad for its name, and its responsibilities belong to Platform Core.
- There is no data that must not be lost (R3).

## Decision

1. Create a new application skeleton, `apps/platform-core`, and move modules into it one at a time.
2. Keep one database and one Alembic history. From step 2.1, only Core runs migrations for the `public` schema.
3. Allow one writer per table. When a module moves, writing from the old code is turned off in the same PR.
4. Expand first, remove later: old tables and columns are dropped only when no application uses them.
5. Switch each route to Core through Nginx in a separate small PR.
6. Mark temporary code with `TEMP(step-5.12)`.

## Consequences

- A route can be rolled back by restoring its previous Nginx upstream.
- Two applications coexist until step 5.12. During that time `user-management-service` receives only fixes.
- The hiring flow keeps working through temporary copies and adapters until the new flow is accepted, and is then removed (R5).
- Code moves together with its behaviour tests, and ORM classes must not reach use cases.
- If real data turns out to exist, R3 no longer holds: steps 3.2, 3.5 and 4.2 then need data transfer, count reconciliation and a rollback plan.

## Code anchors

- `apps/platform-core/src/platform_core/main.py`
- `apps/platform-core/src/platform_core/migrate.py`
- `tests/architecture/checker.py`
