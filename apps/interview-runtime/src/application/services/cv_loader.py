from src.domain.enums.cv_policy import CvPolicy
from src.domain.exceptions.interview_context_errors import InterviewNotReadyError
from src.domain.interfaces.repositories.candidate_cv_repository import ICandidateCvRepository
from src.domain.value_objects.candidate_cv import CandidateCv
from src.domain.value_objects.interview_context import InterviewContext


class CvLoader:
    def __init__(self, cv_repository: ICandidateCvRepository) -> None:
        self._cv_repository = cv_repository

    async def load(self, context: InterviewContext) -> CandidateCv | None:
        if context.cv is not None or context.cv_reference is None:
            return context.cv
        cv = await self._cv_repository.get(context.cv_reference)
        if cv is None and context.cv_policy == CvPolicy.REQUIRED:
            raise InterviewNotReadyError()
        return cv
