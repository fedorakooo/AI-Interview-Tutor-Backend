---
type: ADR
description: Create sessions in Core and pass immutable context to Runtime
status: accepted
date: 2026-12-16
---

# ADR-0004: Create interview sessions in Core and give Runtime an immutable context

## Status

Accepted. See [migration progress](../migration-plan.md#ход-работ) for implementation and verification.

Sources: R9 in [migration plan, section 2](../migration-plan.md#2-принятые-решения), and its [section 3.4](../migration-plan.md#34-взаимодействие) and steps 4.1, 5.3 and 5.4; D12 and D19 and [section 4.6](../architecture-review-summary.md#46-target-data-ownership) of the architecture review; Q24 in the [MVP specification](../mvp-spec.md).

## Context

- All training types use one interview engine (D12), which runs in a separate application because of its long-lived connections (D19).
- Starting an interview involves access, template, CV and limit checks. Splitting them across services would create a distributed transaction.
- The frontend and backend WebSocket contracts are incompatible: the frontend uses the personal connection model, while the backend expects an employer assessment.

## Decision

1. Core creates the session. One local transaction checks access, template and CV, reserves one interview, saves the session with its context and writes the audit record.
2. Runtime receives an immutable context through Core's internal HTTP API. It stores the context in the journal at the start and never replaces it with different content.
3. The context is neutral: the engine does not know whether the session is personal, corporate or from the old flow.
4. The backend WebSocket protocol stays, and the frontend adapts to it.
5. The connection token contains only `session_id`, purpose and expiry.
6. Runtime reports the start, completion, abandonment and failure of an interview to Core through events.

## Consequences

- An error at any stage of creation leaves neither a session nor a reservation. Creation requires an `Idempotency-Key`.
- Changing a template does not affect a session already in progress. The session also keeps its workspace and funding source when the user switches workspace.
- Runtime checks access again on reconnection, so a removed member cannot continue.
- An interview in progress continues while Core is stopped; its events arrive after Core restarts. Core must accept events repeated or out of order.
- The name and contacts from the CV are not included in the context (Q24).
- The internal API must not be reachable through Nginx.
- Step 5.4 extends the kept protocol with `end_session`, `request_hint` and `skip_question`.
- The old flow needs a temporary context adapter until step 5.12.

## Code anchors

- `apps/platform-core/src/platform_core/training/application/sessions.py`
- `apps/platform-core/src/platform_core/training/api/session_routes.py`
- `apps/interview-runtime/src/api/v1/endpoints/interview.py`
