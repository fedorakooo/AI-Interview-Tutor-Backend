from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final
from uuid import UUID, uuid4

from platform_core.assessment.domain.scoring import ALGORITHM_VERSION, OverallScore

# Runtime can be down for long, so its result is requested until it comes. Only an unknown session is given up.
FIRST_RETRY: Final = timedelta(seconds=10)
LONGEST_RETRY: Final = timedelta(minutes=5)
MAX_UNKNOWN_SESSION_REQUESTS: Final = 10
# The worker repeats a failed task for about 8 minutes, so a longer silence means that the task or its result is lost.
TEXTS_TIMEOUT: Final = timedelta(minutes=15)
MAX_TEXT_REQUESTS: Final = 2


class AssessmentStatus(StrEnum):
    """``collecting`` and ``generating`` are in work. A report can be read from ``generating`` on, with its scores."""

    COLLECTING = "collecting"
    GENERATING = "generating"
    READY = "ready"
    READY_WITHOUT_NARRATIVE = "ready_without_narrative"
    # Not one answer was assessed, so there is no report.
    NOT_ASSESSED = "not_assessed"
    FAILED = "failed"


FINISHED_REPORTS: Final = (AssessmentStatus.READY, AssessmentStatus.READY_WITHOUT_NARRATIVE)


@dataclass(kw_only=True)
class Assessment:
    """The state of one report. One session has at most one.

    ``due_at`` is the time of the next request to Runtime or, later, the end of waiting for the worker. ``requests``
    counts the requests of the current status. ``user_id`` becomes empty when the account is deleted.
    """

    id: UUID = field(default_factory=uuid4)
    session_id: UUID
    workspace_id: UUID
    user_id: UUID | None
    created_at: datetime
    status: AssessmentStatus = AssessmentStatus.COLLECTING
    due_at: datetime | None
    requests: int = 0
    overall_score: int | None = None
    is_partial: bool | None = None
    template_version: int | None = None
    algorithm_version: str | None = None
    failure_code: str | None = None
    finished_at: datetime | None = None

    @property
    def accepts_texts(self) -> bool:
        """Late texts are still better than none. After the account is deleted nobody needs them."""
        return self.user_id is not None and self.status in (
            AssessmentStatus.GENERATING,
            AssessmentStatus.READY_WITHOUT_NARRATIVE,
        )

    @property
    def is_finished_report(self) -> bool:
        return self.status in FINISHED_REPORTS

    def plan_retry(self, now: datetime) -> None:
        """Set the next request before this one starts, so a crash does not lose the report."""
        self.due_at = now + min(FIRST_RETRY * 2 ** min(self.requests, 10), LONGEST_RETRY)
        self.requests += 1

    def set_scores(self, overall: OverallScore, template_version: int) -> None:
        self.overall_score, self.is_partial = overall.value, overall.is_partial
        self.template_version, self.algorithm_version = template_version, ALGORITHM_VERSION
        self.status, self.requests = AssessmentStatus.GENERATING, 0

    def request_texts(self, now: datetime) -> bool:
        """Return False when the worker has had all its attempts."""
        if self.requests >= MAX_TEXT_REQUESTS:
            return False
        self.requests += 1
        self.due_at = now + TEXTS_TIMEOUT
        return True

    def finish(self, status: AssessmentStatus, now: datetime, failure_code: str | None = None) -> None:
        self.status, self.due_at, self.failure_code = status, None, failure_code
        self.finished_at = self.finished_at or now


@dataclass(kw_only=True)
class Feedback:
    """A complaint about a report. It never changes the report. A new one of the same person replaces the old one."""

    id: UUID = field(default_factory=uuid4)
    assessment_id: UUID
    user_id: UUID
    comment: str = field(repr=False)
    transcript_access_granted: bool
    created_at: datetime
