from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Final, Literal
from uuid import UUID, uuid4

from platform_core.training.domain.errors import SessionExpiredError, SessionFinishedError

START_WINDOW: Final = timedelta(minutes=30)
# The message about a start just before the deadline needs some time to come.
EXPIRY_GRACE: Final = timedelta(minutes=5)
CONNECTION_TOKEN_LIFETIME: Final = timedelta(minutes=10)


class SessionStatus(StrEnum):
    CREATED = "created"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    ABANDONED = "abandoned"
    FAILED = "failed"
    EXPIRED = "expired"


type SessionOutcome = Literal[SessionStatus.COMPLETED, SessionStatus.ABANDONED, SessionStatus.FAILED]

# A person has at most one of these in a workspace. An index of the table enforces it.
ACTIVE_STATUSES: Final = (SessionStatus.CREATED, SessionStatus.IN_PROGRESS)
OUTCOMES: Final = (SessionStatus.COMPLETED, SessionStatus.ABANDONED, SessionStatus.FAILED)


@dataclass(frozen=True)
class SessionSource:
    """What started the session when the person did not. Core stores it and never looks inside."""

    kind: str
    id: UUID


@dataclass(kw_only=True)
class InterviewSession[ContextT]:
    """An interview as a business object. Its messages belong to Interview Runtime.

    ``context`` never changes. It and ``user_id`` become empty when the account is deleted. ``template_version_id`` is
    empty when the questions do not come from a stored template. ``topic_reasons`` comes from the draft.

    The messages of Runtime come in any order and more than once. One session has one outcome, so every order gives
    the same final state.
    """

    id: UUID = field(default_factory=uuid4)
    workspace_id: UUID
    user_id: UUID | None
    title: str
    template_version_id: UUID | None
    source: SessionSource | None = None
    context: ContextT | None = field(repr=False)
    topic_reasons: Mapping[str, Mapping[str, Any]] | None = field(default=None, repr=False)
    idempotency_key: str
    request_hash: str
    created_at: datetime
    start_deadline: datetime
    status: SessionStatus = SessionStatus.CREATED
    started_at: datetime | None = None
    finished_at: datetime | None = None

    @property
    def is_open(self) -> bool:
        """The interview can start or go on. An expired one goes on when its start became known too late."""
        return self.status in ACTIVE_STATUSES or (self.status == SessionStatus.EXPIRED and self.started_at is not None)

    def check_open(self) -> None:
        if not self.is_open:
            raise SessionExpiredError() if self.status == SessionStatus.EXPIRED else SessionFinishedError()

    def check_connection(self) -> None:
        """A finished interview lets a person back who lost the connection together with the last message."""
        if self.status not in OUTCOMES:
            self.check_open()

    def start(self, started_at: datetime, *, has_other_active: bool) -> bool:
        """Record the first answer. Return False when it changes nothing.

        An expired session becomes active again only without ``has_other_active``, because the person may already have
        a new one. It then keeps its status until the outcome comes.
        """
        if self.started_at is not None or started_at > self.start_deadline:
            return False
        self.started_at = started_at
        if self.status == SessionStatus.CREATED or (self.status == SessionStatus.EXPIRED and not has_other_active):
            self.status = SessionStatus.IN_PROGRESS
        return True

    def finish(self, outcome: SessionOutcome, finished_at: datetime) -> bool:
        """The outcome can come before the start, and also after the session has expired."""
        if self.status in OUTCOMES:
            return False
        self.status, self.finished_at = outcome, finished_at
        return True

    def expire(self, now: datetime) -> bool:
        if self.status != SessionStatus.CREATED or now < self.start_deadline + EXPIRY_GRACE:
            return False
        self.status = SessionStatus.EXPIRED
        return True
