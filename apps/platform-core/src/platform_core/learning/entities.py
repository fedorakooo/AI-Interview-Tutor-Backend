from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final
from uuid import UUID

from shared_models.interview import InterviewLanguage, InterviewLevel

LEVELS: Final = (InterviewLevel.JUNIOR, InterviewLevel.MIDDLE, InterviewLevel.SENIOR)

MATCH_FIRST_RETRY: Final = timedelta(seconds=10)
MATCH_LIFETIME: Final = timedelta(days=7)

CHECK_INTERVAL: Final = timedelta(days=7)
CHECK_RETRY: Final = timedelta(days=1)
FAILURES_TO_HIDE: Final = 3


class SourceFormat(StrEnum):
    BOOK = "book"
    ARTICLE = "article"
    DOCUMENTATION = "documentation"


@dataclass(frozen=True, kw_only=True)
class Source:
    """A link to a material that is stored elsewhere."""

    id: UUID
    url: str
    title: str
    format: SourceFormat
    level: InterviewLevel
    language: InterviewLanguage


def suitable_levels(level: InterviewLevel) -> Sequence[InterviewLevel]:
    """A weak answer can come from a gap in the basics, so easier materials fit too. Harder ones do not."""
    return LEVELS[: LEVELS.index(level) + 1]


def order_sources(sources: Iterable[Source], preferred: SourceFormat | None) -> list[Source]:
    """The preferred format comes first and then the closest level. Nothing is left out."""
    return sorted(
        sources, key=lambda item: (item.format != preferred, -LEVELS.index(item.level), item.title, str(item.id))
    )


@dataclass(frozen=True, kw_only=True)
class TopicMatch:
    """The answer of a model about one topic, already checked. ``matched_key`` is empty when nothing is close.

    ``workspace_id`` is empty for a topic of a system template, whose match serves everybody. ``offer`` identifies the
    list of topics that the model chose from.
    """

    topic_key: str
    level: InterviewLevel
    language: InterviewLanguage
    workspace_id: UUID | None
    matched_key: str | None
    offer: str


@dataclass(kw_only=True)
class MatchRequest:
    """A finished interview whose weak topics may need a close topic."""

    session_id: UUID
    created_at: datetime
    due_at: datetime

    def plan_retry(self, now: datetime) -> None:
        """Every pause is as long as the time that has passed, so a long failure of the model costs few calls."""
        self.due_at = now + max(MATCH_FIRST_RETRY, now - self.created_at)

    def is_expired(self, now: datetime) -> bool:
        return now - self.created_at >= MATCH_LIFETIME


class LinkResult(StrEnum):
    AVAILABLE = "available"
    # The site answered that there is no such page, or it sends the reader to an unknown address.
    UNAVAILABLE = "unavailable"
    # The reason can also be on our side.
    NO_ANSWER = "no_answer"
    # The site refuses robots, which says nothing about a reader.
    UNKNOWN = "unknown"


@dataclass(kw_only=True)
class SourceLink:
    """The state of the regular check of one link. Only a person can show a hidden link again."""

    source_id: UUID
    url: str = field(repr=False)
    next_check_at: datetime
    checked_at: datetime | None = None
    available_at: datetime | None = None
    failing_since: datetime | None = None
    failures: int = 0
    hidden_at: datetime | None = None

    def record(self, result: LinkResult, now: datetime, *, others_work: bool) -> None:
        """``others_work`` tells that another link has opened since this one began to fail."""
        self.checked_at = now
        if result == LinkResult.AVAILABLE:
            self.available_at, self.failing_since, self.failures = now, None, 0
            self.next_check_at = now + CHECK_INTERVAL
            return
        self.next_check_at = now + CHECK_RETRY
        if result == LinkResult.UNKNOWN:
            return
        self.failures += 1
        self.failing_since = self.failing_since or now
        if self.failures >= FAILURES_TO_HIDE and (result == LinkResult.UNAVAILABLE or others_work):
            self.hidden_at = now
