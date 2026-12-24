from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from platform_core.billing.application.interfaces import IBillingUnitOfWork
from platform_core.billing.application.payments import PaymentTools
from platform_core.billing.application.plan_assignment import assign_plan, lock_workspace, stop_checkout
from platform_core.billing.domain.errors import PlanRequestNotFoundError
from platform_core.billing.domain.plan_request import PlanRequest, PlanRequestStatus
from platform_core.billing.domain.plans import Plan
from platform_core.billing.domain.subscription import PlanTerms, check_plan_is_available
from platform_core.workspaces.public import Permission, Workspace, WorkspaceKind, get_workspaces, require_access


@dataclass(frozen=True)
class RequestedPlan:
    request: PlanRequest
    is_new: bool


@dataclass(frozen=True)
class PlanRequestDetails:
    request: PlanRequest
    workspace: Workspace


class RequestPlan:
    """A repeated request returns the open one."""

    def __init__(self, unit_of_work: Callable[[], IBillingUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(self, workspace_id: UUID, user_id: UUID, plan: Plan) -> RequestedPlan:
        async with self._unit_of_work() as uow:
            access = await require_access(workspace_id, user_id, Permission.REQUEST_PLAN, uow, for_update=True)
            check_plan_is_available(plan, is_organization=access.workspace.kind == WorkspaceKind.ORGANIZATION)
            if found := await uow.plan_requests.get_open(workspace_id, plan):
                return RequestedPlan(found, is_new=False)
            request = PlanRequest(workspace_id, plan, created_at=datetime.now(UTC))
            await uow.plan_requests.add(request)
            _record(uow, "billing.plan_requested", request, user_id)
        return RequestedPlan(request, is_new=True)


class ListPlanRequests:
    """For the platform team."""

    def __init__(self, unit_of_work: Callable[[], IBillingUnitOfWork]) -> None:
        self._unit_of_work = unit_of_work

    async def __call__(
        self, status: PlanRequestStatus | None, *, page: int, limit: int
    ) -> tuple[list[PlanRequestDetails], int]:
        async with self._unit_of_work() as uow:
            requests, total = await uow.plan_requests.find(status, limit=limit, offset=(page - 1) * limit)
            workspaces = await get_workspaces([item.workspace_id for item in requests], uow)
        # A personal workspace can be deleted with its requests between the two queries.
        found = [(item, workspaces.get(item.workspace_id)) for item in requests]
        return [PlanRequestDetails(item, workspace) for item, workspace in found if workspace is not None], total


class ClosePlanRequest:
    """Gives the requested plan and closes the request in one transaction."""

    def __init__(self, tools: PaymentTools) -> None:
        self._tools = tools

    async def __call__(self, request_id: UUID, terms: PlanTerms, *, actor_user_id: UUID) -> PlanRequestDetails:
        async with self._tools.unit_of_work() as uow:
            workspace_id = (await _get_request(request_id, uow)).workspace_id
        async with self._tools.lock.hold(workspace_id) as unit_of_work:
            await stop_checkout(workspace_id, self._tools, unit_of_work)
            async with unit_of_work() as uow:
                workspace = await lock_workspace(workspace_id, uow)
                request, now = await _get_request(request_id, uow), self._tools.clock()
                request.approve(actor_user_id, now)
                await uow.plan_requests.save(request)
                _record(uow, "billing.plan_request_approved", request, actor_user_id)
                await assign_plan(
                    uow,
                    workspace,
                    request.requested_plan,
                    terms,
                    self._tools.limits,
                    actor_user_id=actor_user_id,
                    now=now,
                )
        return PlanRequestDetails(request, workspace)


async def _get_request(request_id: UUID, uow: IBillingUnitOfWork) -> PlanRequest:
    request = await uow.plan_requests.get(request_id)
    if request is None:
        raise PlanRequestNotFoundError()
    return request


def _record(uow: IBillingUnitOfWork, action: str, request: PlanRequest, user_id: UUID) -> None:
    uow.audit.record(
        action,
        actor_user_id=user_id,
        target_type="plan_request",
        target_id=request.id,
        workspace_id=request.workspace_id,
        details={"plan": request.requested_plan},
    )
