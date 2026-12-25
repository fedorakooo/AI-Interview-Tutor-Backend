from src.domain.exceptions.interview_context_errors import InterviewContextUnavailableError
from src.domain.interfaces.clients.interview_context_client import IInterviewContextClient
from src.domain.interfaces.clients.session_token_verifier import ISessionTokenVerifier
from src.domain.value_objects.interview_context import InterviewContext


class ContextLoader:
    def __init__(self, token_verifier: ISessionTokenVerifier, context_client: IInterviewContextClient) -> None:
        self._token_verifier = token_verifier
        self._context_client = context_client

    async def load(self, token: str) -> InterviewContext:
        session_id = self._token_verifier.verify(token)
        context = await self._context_client.get_context(session_id)
        if context.session_id != session_id:
            raise InterviewContextUnavailableError()
        return context
