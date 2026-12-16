from uuid import UUID

from src.domain.interfaces.clients.interview_context_client import IInterviewContextClient
from src.domain.value_objects.interview_context import InterviewContext


class FakeContextClient(IInterviewContextClient):
    def __init__(self, context: InterviewContext, error: Exception | None = None) -> None:
        self.context = context
        self.error = error
        self.requested: list[UUID] = []

    async def get_context(self, session_id: UUID) -> InterviewContext:
        self.requested.append(session_id)
        if self.error is not None:
            raise self.error
        return self.context
