from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from uuid import UUID, uuid4

from platform_core.billing.domain.errors import PlanRequestNotOpenError
from platform_core.billing.domain.plans import Plan


class PlanRequestStatus(StrEnum):
    OPEN = "open"
    APPROVED = "approved"
    # The organization was closed before the answer.
    CANCELLED = "cancelled"


@dataclass
class PlanRequest:
    workspace_id: UUID
    requested_plan: Plan
    created_at: datetime
    status: PlanRequestStatus = PlanRequestStatus.OPEN
    resolved_by: UUID | None = None
    resolved_at: datetime | None = None
    id: UUID = field(default_factory=uuid4)

    def approve(self, user_id: UUID, now: datetime) -> None:
        if self.status != PlanRequestStatus.OPEN:
            raise PlanRequestNotOpenError()
        self.status, self.resolved_by, self.resolved_at = PlanRequestStatus.APPROVED, user_id, now
