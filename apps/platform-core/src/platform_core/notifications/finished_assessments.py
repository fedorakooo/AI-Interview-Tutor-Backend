"""TEMP(step-5.12): tells an organization of the old hiring flow that a candidate has finished the interview."""

import logging
from datetime import UTC, datetime, timedelta
from uuid import uuid5

from shared_models.messaging.envelope import EventEnvelope
from shared_models.messaging.hiring_events import (
    CandidateAssessmentCompleted,
    CandidateAssessmentCompletedPayload,
)
from shared_models.messaging.send_email import EmailCategory, EmailTemplate, SendEmailRequested

from platform_core.identity.public import get_accounts
from platform_core.notifications.preferences import get_preferences
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.platform.messaging.consumer import EventHandler
from platform_core.platform.messaging.outbox import SqlAlchemyOutbox
from platform_core.workspaces.public import WorkspaceNotFoundError, get_active_member_ids, get_open_workspace

logger = logging.getLogger(__name__)

# A later email about a finished interview is useless. The body holds an address, so it must not stay either.
EMAIL_LIFETIME = timedelta(days=1)


class NotifyAboutFinishedAssessment:
    """Writes to every active member, because each of them may read the report. The email names no candidate."""

    def __init__(self, queue: str) -> None:
        self._queue = queue

    def handler(self) -> EventHandler[CandidateAssessmentCompletedPayload]:
        return EventHandler("candidate_assessment.completed", CandidateAssessmentCompleted, self.handle)

    async def handle(
        self, event: EventEnvelope[CandidateAssessmentCompletedPayload], uow: SqlAlchemyUnitOfWork
    ) -> None:
        workspace_id = event.payload.organization_id
        try:
            workspace = await get_open_workspace(workspace_id, uow)
        except WorkspaceNotFoundError:
            logger.info("Nobody is notified about a closed organization workspace_id=%s", workspace_id)
            return
        accounts = await get_accounts(await get_active_member_ids(workspace_id, uow), uow)
        preferences = await get_preferences(accounts, uow.session)
        outbox, expires_at = SqlAlchemyOutbox(uow.session), datetime.now(UTC) + EMAIL_LIFETIME
        for account in accounts.values():
            # An address that is not verified can belong to another person.
            if account.is_blocked or not account.is_email_verified:
                continue
            if not preferences[account.id].email_interview_complete:
                continue
            email = SendEmailRequested(
                message_id=uuid5(event.event_id, str(account.id)),
                to=account.email,
                template=EmailTemplate.ASSESSMENT_COMPLETED,
                params={"workspace_name": workspace.name},
                category=EmailCategory.NOTIFICATION,
            )
            await outbox.add_task(self._queue, email, email.message_id, secret_expires_at=expires_at)
