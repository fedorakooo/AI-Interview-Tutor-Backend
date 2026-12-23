"""Turns a finished report into the evidence of the profile. Nothing else can write evidence.

A visit to learning material sends no report, so it never raises a level.
"""

from collections.abc import Callable, Mapping
from uuid import UUID

from shared_models.messaging.envelope import EventEnvelope

from platform_core.assessment.public import (
    InterviewReportReady,
    InterviewReportReadyPayload,
    ScoredReport,
    get_scored_report,
)
from platform_core.identity.public import get_account
from platform_core.knowledge.dictionary import SkillDictionary
from platform_core.knowledge.entities import EvidenceSource, Result, SkillEvidence
from platform_core.knowledge.interfaces import IKnowledgeUnitOfWork
from platform_core.platform.clock import Clock
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.platform.messaging.consumer import EventHandler, Subscription
from platform_core.training.public import (
    SessionTemplate,
    TopicReasons,
    get_catalogue_topic_names,
    get_session_template,
    get_topic_reasons,
)

MAX_TITLE_LENGTH = 400


class RecordReport:
    """It reads the current scores and replaces the evidence of the interview.

    So a repeated event changes nothing, and a report of a new version of the algorithm updates its skills.
    """

    def __init__(
        self,
        join: Callable[[SqlAlchemyUnitOfWork], IKnowledgeUnitOfWork],
        dictionary: SkillDictionary,
        clock: Clock,
    ) -> None:
        self._join = join
        self._dictionary = dictionary
        self._clock = clock

    def subscription(self, queue: str) -> Subscription:
        return Subscription(queue, (EventHandler("interview_report.ready", InterviewReportReady, self.record),))

    async def record(self, event: EventEnvelope[InterviewReportReadyPayload], uow: SqlAlchemyUnitOfWork) -> None:
        session_id = event.payload.session_id
        session = await get_session_template(session_id, uow)
        # The deletion of the account may have waited for this lock or may have just ended.
        if session is None or await get_account(session.user_id, uow, for_update=True) is None:
            return
        report = await get_scored_report(session_id, uow)
        if report is None:
            return
        names = await get_catalogue_topic_names(session.language, uow) if session.catalogue_key else {}
        await self._join(uow).profiles.replace_evidence(
            session.workspace_id,
            session.user_id,
            session_id,
            self._to_evidence(session_id, session, report, names, await get_topic_reasons(session_id, uow)),
            self._clock(),
        )

    def _to_evidence(
        self,
        session_id: UUID,
        session: SessionTemplate,
        report: ScoredReport,
        names: Mapping[str, str],
        reasons: TopicReasons,
    ) -> list[SkillEvidence]:
        evidence = []
        for topic in report.topics:
            topic_key = session.topic_key(topic.topic_id)
            if session.catalogue_key:
                skill_key = topic_key
            elif reason := reasons.get(topic.topic_id):
                # An adaptive interview checks the same skill again, whatever the name of its topic is.
                skill_key = reason["skill_key"]
            else:
                skill_key = self._dictionary.find_key(topic.title)
            evidence.append(
                SkillEvidence(
                    session_id=session_id,
                    topic_id=topic.topic_id,
                    skill_key=skill_key,
                    title=names.get(topic_key, topic.title)[:MAX_TITLE_LENGTH],
                    result=Result(topic.verdict.value),
                    is_assisted=topic.is_assisted,
                    source=_get_source(session),
                    interview_level=session.level,
                    checked_at=report.interview_ended_at,
                    algorithm_version=report.algorithm_version,
                )
            )
        return evidence


def _get_source(session: SessionTemplate) -> EvidenceSource:
    if session.catalogue_key is not None:
        return EvidenceSource.SYSTEM_TEMPLATE
    return EvidenceSource.GENERATED if session.template_id is None else EvidenceSource.ORGANIZATION_TEMPLATE
