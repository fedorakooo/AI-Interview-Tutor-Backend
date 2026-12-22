"""Looks for close topics after an interview, so a report never waits for a model."""

import hashlib
import logging
from collections import Counter
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import datetime
from typing import Final
from uuid import UUID, uuid4

from ai_providers import ModelCall
from shared_models.messaging.envelope import EventEnvelope
from shared_models.messaging.interview_events import (
    InterviewAbandoned,
    InterviewAbandonedPayload,
    InterviewCompleted,
    InterviewCompletedPayload,
)

from platform_core.assessment.public import WeakTopic, get_weak_topics
from platform_core.billing.public import IInterviewUsage, ModelUsage
from platform_core.learning.entities import MatchRequest, TopicMatch
from platform_core.learning.interfaces import ILearningUnitOfWork, ITopicMatcher, TopicMatchError
from platform_core.platform.clock import Clock
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.platform.messaging.consumer import EventHandler, Subscription
from platform_core.training.public import SessionTemplate, get_catalogue_topic_names, get_session_template

logger = logging.getLogger(__name__)

# The titles of these topics can repeat private text, so the demand only counts them. A key of a system topic has a dot.
ORGANIZATION_TOPICS: Final = "organization_templates"
PASTED_TOPICS: Final = "pasted_texts"


@dataclass(frozen=True)
class _Task:
    """``gaps`` have no sources of their own. The model is asked only about ``unknown``, which is a part of them."""

    session: SessionTemplate
    gaps: dict[str, WeakTopic]
    unknown: dict[str, str]
    offered: dict[str, str]


class RequestMatches:
    """Notes that an interview has ended. The scores appear later, so they are read in the background."""

    def __init__(self, join: Callable[[SqlAlchemyUnitOfWork], ILearningUnitOfWork], clock: Clock) -> None:
        self._join = join
        self._clock = clock

    def subscription(self, queue: str) -> Subscription:
        return Subscription(
            queue,
            (
                EventHandler("interview.completed", InterviewCompleted, self.record),
                EventHandler("interview.abandoned", InterviewAbandoned, self.record),
            ),
        )

    async def record(
        self, event: EventEnvelope[InterviewCompletedPayload | InterviewAbandonedPayload], uow: SqlAlchemyUnitOfWork
    ) -> None:
        session_id = event.payload.session_id
        if await get_session_template(session_id, uow) is None:
            return
        now = self._clock()
        await self._join(uow).matches.add_request(MatchRequest(session_id=session_id, created_at=now, due_at=now))


class MatchTopics:
    """A step of a background task. It handles the weak topics of one interview.

    No transaction is open during the call of the model. The next attempt is planned before it, so after a crash or a
    failure of the model the links are only late.
    """

    def __init__(
        self,
        unit_of_work: Callable[[], ILearningUnitOfWork],
        matcher: ITopicMatcher,
        usage: IInterviewUsage,
        clock: Clock,
    ) -> None:
        self._unit_of_work = unit_of_work
        self._matcher = matcher
        self._usage = usage
        self._clock = clock

    async def __call__(self) -> bool:
        now = self._clock()
        async with self._unit_of_work() as uow:
            request = await uow.matches.take_due_request(now)
            if request is None:
                return False
            task = await self._prepare(request, uow, now)
        if task is None:
            return True
        matches: list[TopicMatch] = []
        if task.unknown and task.offered:
            try:
                matches = await self._match(task)
            except TopicMatchError as error:
                logger.warning("Close topics were not found session_id=%s reason=%s", request.session_id, error)
                if not request.is_expired(now):
                    return True
        await self._finish(request.session_id, task, matches)
        return True

    async def _prepare(self, request: MatchRequest, uow: ILearningUnitOfWork, now: datetime) -> _Task | None:
        """Return None when nothing is left to do or the scores are not there yet."""
        session = await get_session_template(request.session_id, uow)
        weak = await get_weak_topics(request.session_id, uow) if session else []
        if session is not None and weak is None and not request.is_expired(now):
            request.plan_retry(now)
            await uow.matches.plan_request(request)
            return None
        topics = {session.topic_key(item.topic_id): item for item in weak or []} if session else {}
        if session is None or not topics:
            await uow.matches.delete_request(request.session_id)
            return None

        exact = await uow.sources.find(topics, session.level, session.language)
        gaps = {key: item for key, item in topics.items() if key not in exact}
        if not gaps:
            await uow.matches.delete_request(request.session_id)
            return None
        request.plan_retry(now)
        await uow.matches.plan_request(request)

        names = await get_catalogue_topic_names(session.language, uow)
        keys = await uow.sources.find_topic_keys(session.level, session.language)
        offered = {key: names[key] for key in keys if key in names}
        known = await uow.matches.find(gaps, session.level, session.language)
        offer = identify_offer(offered)
        unknown = {
            key: names.get(key, item.title)
            for key, item in gaps.items()
            if key not in known or known[key].offer != offer
        }
        return _Task(session, gaps, unknown, offered)

    async def _match(self, task: _Task) -> list[TopicMatch]:
        keys = list(task.unknown)
        calls: list[ModelCall] = []
        try:
            choices = await self._matcher.match(list(task.unknown.values()), task.offered, calls)
        finally:
            if calls:
                await self._record_usage(task.session.workspace_id, calls)
        session, offer = task.session, identify_offer(task.offered)
        matches = []
        for number, key in enumerate(keys):
            choice = choices.get(number)
            if choice is not None and choice not in task.offered:
                logger.warning("The model chose a topic that is not in the source catalogue")
                choice = None
            matches.append(
                TopicMatch(
                    topic_key=key,
                    level=session.level,
                    language=session.language,
                    workspace_id=None if session.catalogue_key else session.workspace_id,
                    matched_key=choice,
                    offer=offer,
                )
            )
        return matches

    async def _finish(self, session_id: UUID, task: _Task, matches: list[TopicMatch]) -> None:
        session, now = task.session, self._clock()
        async with self._unit_of_work() as uow:
            # The deletion also decides which of two instances counts the demand.
            if not await uow.matches.delete_request(session_id):
                return
            await uow.matches.save(matches, now)
            demand = Counter(_name_demand(session, key) for key in task.gaps)
            await uow.demand.add(demand, session.level, session.language, now.date())

    async def _record_usage(self, workspace_id: UUID, calls: list[ModelCall]) -> None:
        """It has no operation, so it never changes the number of the interviews."""
        now = self._clock()
        async with self._unit_of_work() as uow:
            for call in calls:
                usage = ModelUsage(
                    usage_id=uuid4(),
                    workspace_id=workspace_id,
                    provider=call.provider,
                    model=call.model,
                    input_tokens=call.input_tokens,
                    output_tokens=call.output_tokens,
                    occurred_at=now,
                )
                await self._usage.record_model_usage(usage, uow)


def identify_offer(topic_keys: Collection[str]) -> str:
    """A remembered answer is used again only while the model would choose from the same list."""
    return hashlib.sha256("\n".join(sorted(topic_keys)).encode()).hexdigest()


def _name_demand(session: SessionTemplate, topic_key: str) -> str:
    if session.catalogue_key is not None:
        return topic_key
    return ORGANIZATION_TOPICS if session.template_id is not None else PASTED_TOPICS
