from dataclasses import dataclass
from uuid import UUID

from src.domain.value_objects.interview_context import InterviewContext


@dataclass(frozen=True)
class InterviewConnection:
    session_id: UUID
    context: InterviewContext
    # Grows with every connection of the session. Only the newest one may write; zero means not registered.
    epoch: int = 0

    @property
    def language(self) -> str:
        return self.context.template.language

    @property
    def question_count(self) -> int:
        return self.context.template.question_count

    @property
    def duration_minutes(self) -> int:
        return self.context.template.duration_minutes
