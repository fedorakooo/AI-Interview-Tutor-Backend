from uuid import UUID

from shared_models.assessment import SessionResultView

from src.application.interfaces.session_result_service import ISessionResultService
from src.application.mappers.session_result_mapper import SessionResultMapper
from src.domain.enums.session_status import SessionStatus
from src.domain.exceptions.report_errors import SessionNotCompletedError, SessionResultNotFoundError
from src.domain.interfaces.repositories.interview_event_repository import IInterviewEventRepository
from src.domain.services.journal_folder import JournalFolder

ENDED_STATUSES = (SessionStatus.COMPLETED, SessionStatus.ABANDONED)


class SessionResultService(ISessionResultService):
    def __init__(self, event_repository: IInterviewEventRepository) -> None:
        self._event_repository = event_repository

    async def get(self, session_id: UUID) -> SessionResultView:
        # An erased session has no events left.
        events = await self._event_repository.list_events(session_id)
        context = JournalFolder.stored_context(events)
        if context is None or not context.is_reported_to_core:
            raise SessionResultNotFoundError()
        state = JournalFolder.fold(events)
        if state.status not in ENDED_STATUSES:
            raise SessionNotCompletedError()
        return SessionResultMapper.to_view(state)
