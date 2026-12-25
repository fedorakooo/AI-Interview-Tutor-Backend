---
type: ADR
description: Reserve interviews separately from internal model costs
status: accepted
date: 2026-12-16
---

# ADR-0005: Show limits in interviews and account for cost in credits

## Status

Accepted. See [migration progress](../migration-plan.md#ход-работ) for implementation and verification.

Sources: R11, R16, R26 and R27 in [migration plan, section 2](../migration-plan.md#2-принятые-решения), and its steps 5.1, 5.3 and 5.4; D16 in the [architecture review](../architecture-review-summary.md#6-approved-decisions-register); Q2, Q3, Q4, Q15, Q18 and Q22 in [section 2 of the MVP specification](../mvp-spec.md#2-тарифы).

## Context

- Users need a limit they can understand, while the service needs to account for its actual AI cost (D16).
- Parallel requests and redelivered messages must not exceed a limit or charge twice.
- Opening an interview without answering should not use it up.

## Decision

1. Show users a number of interviews. An interview of any duration counts as one (Q18).
2. Account for actual cost internally in credits, which users do not see.
3. Reserve one interview when the session is created, and charge it after the first answer.
4. Release the reservation if the interview does not start in time. Refund the interview if it fails through our fault.
5. Check and increase the counter atomically, under the condition `used + reserved + amount <= limit`. A unique `operation_id` makes repeats return the same reservation.
6. Charge the period in which the reservation was created.

## Consequences

- Leaving after the first answer still uses the interview.
- `skip_question` counts as an answer and can be the first one. `request_hint` does not.
- The start event can arrive after the reservation was released. If the interview started before the deadline, Core charges it once.
- The credit ledger is immutable. Usage without a known price is kept and marked `unpriced`.
- Limits follow the plan: 3 one-time interviews for the trial, 30 a month for Pro, 10 for the whole Team pilot, and 20 per seat a month for Team. The number 20 is preliminary because the cost of an interview has not been measured.
- The value of one credit, 0.001 USD of cost, is still a proposal in step 5.1.
- Counting an assignment attempt together with the charge (U4) follows the MVP specification, section 10.1. The owner confirmed it on 2026-12-16.

## Code anchors

- `apps/platform-core/src/platform_core/billing/application/interview_usage.py`
- `apps/platform-core/src/platform_core/billing/domain/credits.py`
