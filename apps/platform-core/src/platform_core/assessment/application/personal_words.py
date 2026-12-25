from collections.abc import Callable, Sequence
from uuid import UUID

from platform_core.assessment.application.interfaces import IAssessmentUnitOfWork, IInterviewResults, IPersonalWords
from platform_core.assessment.domain.errors import RuntimeUnavailableError, SessionResultNotFoundError
from platform_core.assessment.domain.leaks import has_name, repeats_words
from platform_core.training.public import get_session_details

PERSON = "candidate"


class PersonalWords(IPersonalWords):
    """The quotes of a report are only a part of the answers, so the whole transcript comes from Interview Runtime."""

    def __init__(self, unit_of_work: Callable[[], IAssessmentUnitOfWork], interviews: IInterviewResults) -> None:
        self._unit_of_work = unit_of_work
        self._interviews = interviews

    async def are_in(self, text: str, session_ids: Sequence[UUID]) -> bool:
        async with self._unit_of_work() as uow:
            assessments = await uow.assessments.find_by_sessions(session_ids)
            assessment_ids = [item.id for item in assessments.values()]
            scores = await uow.assessments.find_scores(assessment_ids)
            details = await uow.assessments.find_details(assessment_ids)
            sessions = [await get_session_details(session_id, uow) for session_id in session_ids]
        # The person often repeats the words of the template, and they give nothing away.
        own_terms = [score.title for found in scores.values() for score in found]
        own_terms += [point for item in details.values() for topic in item.topics for point in topic.points]
        employers = [
            experience.company
            for session in sessions
            if session and session.context and session.context.cv
            for experience in session.context.cv.experience
            if experience.company
        ]
        if has_name(text, employers, own_terms):
            return True
        for session_id in session_ids:
            if repeats_words(text, await self._get_answers(session_id), own_terms):
                return True
        return False

    async def _get_answers(self, session_id: UUID) -> list[str]:
        try:
            result = await self._interviews.get(session_id)
        except SessionResultNotFoundError:
            raise RuntimeUnavailableError("The transcript is unknown") from None
        # A skipped question holds a standard phrase of the application.
        return [item.text for item in result.messages.values() if item.role == PERSON and not item.is_skipped]
