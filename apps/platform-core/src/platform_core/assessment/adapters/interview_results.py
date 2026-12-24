from uuid import UUID

import httpx
from contracts.assessment import SessionResultView
from pydantic import ValidationError

from platform_core.assessment.application.interfaces import IInterviewResults
from platform_core.assessment.domain.errors import RuntimeUnavailableError, SessionResultNotFoundError
from platform_core.assessment.domain.session_result import Evidence, EvidenceLevel, Message, Quote, SessionResult


class RuntimeInterviewResults(IInterviewResults):
    """The internal API of Interview Runtime. Its answers hold a transcript, so no error quotes them."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        """``client`` has the address, the token and the timeout."""
        self._client = client

    async def get(self, session_id: UUID) -> SessionResult:
        try:
            response = await self._client.get(f"/api/internal/session-results/{session_id}")
        except httpx.HTTPError as error:
            raise RuntimeUnavailableError(type(error).__name__) from None
        if response.status_code == httpx.codes.NOT_FOUND:
            raise SessionResultNotFoundError()
        if response.status_code != httpx.codes.OK:
            raise RuntimeUnavailableError(f"HTTP {response.status_code}")
        try:
            return _to_result(SessionResultView.model_validate_json(response.content))
        except ValidationError:
            raise RuntimeUnavailableError("The answer has another format") from None


def _to_result(view: SessionResultView) -> SessionResult:
    return SessionResult(
        session_id=view.session_id,
        template_version=view.template_version,
        messages={item.seq: Message(item.seq, item.role, item.text, item.is_skipped) for item in view.messages},
        evidence=tuple(
            Evidence(
                topic_id=item.focus_id,
                question_seq=item.question_seq,
                answer_seq=item.answer_seq,
                level=EvidenceLevel(item.level.value),
                matched_signals=tuple(item.matched_signals),
                quotes=tuple(Quote(quote.event_seq, quote.start, quote.end, quote.text) for quote in item.quotes),
                reasoning=item.reasoning,
                is_assisted=item.is_assisted,
                is_side=item.is_side,
            )
            for item in view.evidence
        ),
        covered={item.focus_id: tuple(item.covered_must_cover) for item in view.coverage},
    )
