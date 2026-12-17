from collections.abc import Sequence
from dataclasses import dataclass

from src.domain.exceptions.interview_context_errors import InterviewContextUnavailableError
from src.domain.exceptions.session_token_error import InvalidSessionTokenError
from src.domain.interfaces.clients.interview_context_client import IInterviewContextClient
from src.domain.interfaces.clients.session_token_verifier import ISessionTokenVerifier
from src.domain.value_objects.interview_context import InterviewContext


@dataclass(frozen=True)
class ContextSource:
    token_verifier: ISessionTokenVerifier
    context_client: IInterviewContextClient


class ContextLoader:
    def __init__(self, sources: Sequence[ContextSource]) -> None:
        self._sources = tuple(sources)

    async def load(self, token: str) -> InterviewContext:
        # Each verifier accepts one token type, so a token reaches only the source that its type belongs to.
        for source in self._sources:
            try:
                session_id = source.token_verifier.verify(token)
            except InvalidSessionTokenError:
                continue
            context = await source.context_client.get_context(session_id)
            if context.session_id != session_id:
                raise InterviewContextUnavailableError()
            return context
        raise InvalidSessionTokenError()
