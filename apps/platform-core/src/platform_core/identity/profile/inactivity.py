"""An account that nobody uses is deleted after 24 months, and an email comes 30 days before."""

import logging
from collections.abc import AsyncIterator, Callable
from datetime import datetime
from uuid import UUID

from shared_models.messaging.delayed_retry import describe_error

from platform_core.identity.emails import AccountEmails
from platform_core.identity.entities import (
    ACTIVITY_PRECISION,
    INACTIVE_ACCOUNT_LIFETIME,
    INACTIVITY_NOTICE_PERIOD,
    DeletionReason,
    User,
)
from platform_core.identity.profile.deletion import BATCH_SIZE, DeleteAccount
from platform_core.identity.unit_of_work import IdentityUnitOfWork
from platform_core.platform.clock import Clock

logger = logging.getLogger(__name__)


class RecordActivity:
    """A sign-in and a renewed session count as activity. It writes at most once a day, and it cancels a deletion."""

    def __init__(self, unit_of_work: Callable[[], IdentityUnitOfWork], clock: Clock) -> None:
        self._unit_of_work = unit_of_work
        self._clock = clock

    async def __call__(self, user: User) -> None:
        now = self._clock()
        if user.inactivity_notice_at is None and user.last_active_at > now - ACTIVITY_PRECISION:
            return
        async with self._unit_of_work() as uow:
            await uow.users.record_activity(user.id, now)


class DeleteInactiveAccounts:
    """A step of a background task. Every account has its own transaction, so one failure stops no other.

    ``delete_account.is_allowed`` spares the owners of organizations. A blocked account waits for the platform team.
    """

    def __init__(
        self,
        unit_of_work: Callable[[], IdentityUnitOfWork],
        delete_account: DeleteAccount,
        emails: AccountEmails,
        clock: Clock,
    ) -> None:
        self._unit_of_work = unit_of_work
        self._delete_account = delete_account
        self._emails = emails
        self._clock = clock

    async def __call__(self) -> bool:
        now = self._clock()
        async for user_id in self._find(now - INACTIVE_ACCOUNT_LIFETIME + INACTIVITY_NOTICE_PERIOD):
            try:
                await self._handle(user_id, now)
            except Exception as error:
                logger.error("Inactive account was not handled user_id=%s error=%s", user_id, describe_error(error))
        return False

    async def _find(self, last_active_before: datetime) -> AsyncIterator[UUID]:
        after: UUID | None = None
        while True:
            async with self._unit_of_work() as uow:
                user_ids = await uow.users.find_inactive(last_active_before, after=after, limit=BATCH_SIZE)
            for user_id in user_ids:
                yield user_id
            if len(user_ids) < BATCH_SIZE:
                return
            after = user_ids[-1]

    async def _handle(self, user_id: UUID, now: datetime) -> None:
        async with self._unit_of_work() as uow:
            # A sign-in changes the row, so it either comes before this lock or finds no account any more.
            user = await uow.users.get(user_id, for_update=True)
            if user is None or user.is_blocked or not await self._delete_account.is_allowed(user_id, uow):
                return
            if user.inactivity_notice_at is None:
                if user.last_active_at <= now - INACTIVE_ACCOUNT_LIFETIME + INACTIVITY_NOTICE_PERIOD:
                    await self._warn(user, now, uow)
            elif user.deletes_at(user.inactivity_notice_at) <= now:
                await self._delete_account.delete(user_id, DeletionReason.INACTIVE, uow)

    async def _warn(self, user: User, now: datetime, uow: IdentityUnitOfWork) -> None:
        await uow.users.set_inactivity_notice(user.id, now)
        await self._emails.send_deletion_notice(uow.outbox, user, user.deletes_at(now))
        logger.info("Owner of an inactive account is warned user_id=%s", user.id)
