from abc import ABC, abstractmethod
from collections.abc import Mapping
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from platform_core.platform.audit.models import AuditRecordORM


class IAuditLog(ABC):
    """Records who did what. The record is stored in the transaction of the action, so neither exists alone."""

    @abstractmethod
    def record(
        self,
        action: str,
        *,
        actor_user_id: UUID,
        target_type: str,
        target_id: UUID,
        workspace_id: UUID | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        """``details`` must not hold personal data: name a changed field instead of quoting its value."""


class SqlAlchemyAuditLog(IAuditLog):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def record(
        self,
        action: str,
        *,
        actor_user_id: UUID,
        target_type: str,
        target_id: UUID,
        workspace_id: UUID | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        self._session.add(
            AuditRecordORM(
                action=action,
                actor_user_id=actor_user_id,
                target_type=target_type,
                target_id=target_id,
                workspace_id=workspace_id,
                details=dict(details or {}),
            )
        )
