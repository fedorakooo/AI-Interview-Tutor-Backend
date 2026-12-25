---
type: ADR
description: Scope membership and access to a workspace
status: accepted
date: 2026-12-16
---

# ADR-0003: Use Workspace as the boundary for data, access and subscription

## Status

Accepted. See [migration progress](../migration-plan.md#ход-работ) for implementation and verification.

Sources: R8 in [migration plan, section 2](../migration-plan.md#2-принятые-решения), and its steps 3.2, 3.3 and 5.10; D5, D6, D7, D9 and D20 in the [architecture review](../architecture-review-summary.md#6-approved-decisions-register); Q7, Q8 and Q10 in the [MVP specification](../mvp-spec.md).

## Context

- The product serves individuals and companies on one platform (D1, D5).
- One account can have a personal space and belong to several organizations, with independent roles (D6).
- Data, roles and limits of different spaces must not mix (D9). Data is isolated logically by `workspace_id` in a shared PostgreSQL (D20).
- When this was recorded, the subscription tier was stored on the user, and the admin check was duplicated between organization use cases.

## Decision

1. Introduce a `workspaces` table with two kinds, `personal` and `organization`. An organization is one kind of workspace, not another name for it.
2. Create the personal workspace in the same transaction as registration. A user creates an organization explicitly.
3. Store the role in the membership, not in the account: `owner`, `admin` or `member` (Q7). An organization has exactly one `owner`, and there is no team lead role in the MVP (Q8).
4. Only `owner` grants and removes `admin`.
5. Pass the workspace in the request path: `/api/v1/workspaces/{workspace_id}/...`.
6. Check access in one place, `workspaces.public.require_access`, which every module uses.
7. Attach the subscription and limits to the workspace.

## Consequences

- Existing organizations move to `workspaces` with the same `id`, and existing users receive a personal workspace through a migration.
- A foreign workspace returns 404. Missing rights inside the user's own workspace return 403.
- Repositories of workspace data require `workspace_id`. Step 5.10 adds Row-Level Security to selected tables and an automatic access test for every workspace route.
- An exhausted organization limit never consumes the personal one.
- Self-training in an organization is off by default. When enabled, it uses the organization's pool (D7, Q10).
- The old hiring flow needs a temporary copy of organizations and members until step 5.12.
- Invitation lifetime (U2), inactive owners (U6) and deletion of organizations (U7) follow the MVP specification, section 10.1. The owner confirmed them on 2026-12-16.

## Code anchors

- `apps/platform-core/src/platform_core/workspaces/public.py`
- `apps/platform-core/src/platform_core/workspaces/members/membership.py`
