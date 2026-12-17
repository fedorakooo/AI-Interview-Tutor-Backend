from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing
from dataclasses import replace
from datetime import datetime
from uuid import UUID, uuid4

from src.application.dtos.session_entry import SessionEntry
from src.application.dtos.session_output import SessionOutput
from src.application.interfaces.interview_session_service import IInterviewSessionService
from src.application.mappers.session_output_mapper import SessionOutputMapper
from src.application.services.candidate_turn import CandidateTurn
from src.application.services.context_loader import ContextLoader
from src.application.services.cv_loader import CvLoader
from src.application.services.evidence_recorder import EvidenceRecorder
from src.application.services.interviewer_turn import InterviewerTurn
from src.domain.entities.interview_connection import InterviewConnection
from src.domain.enums.pause_reason import PauseReason
from src.domain.enums.session_status import SessionStatus
from src.domain.events.candidate_message import CandidateMessage
from src.domain.events.session_event import SessionEvent
from src.domain.events.session_paused import SessionPaused
from src.domain.events.session_started import SessionStarted
from src.domain.exceptions.session_errors import SessionErasedError, SessionReplacedError
from src.domain.interfaces.repositories.interview_event_repository import IInterviewEventRepository
from src.domain.interfaces.session.session_lock import ISessionLock
from src.domain.services.interview_planner import InterviewPlanner
from src.domain.services.journal_folder import JournalFolder
from src.domain.services.session_rules import SessionRules


class InterviewSessionService(IInterviewSessionService):
    def __init__(
        self,
        context_loader: ContextLoader,
        lock: ISessionLock,
        event_repository: IInterviewEventRepository,
        cv_loader: CvLoader,
        evidence_recorder: EvidenceRecorder,
        interviewer_turn: InterviewerTurn,
        candidate_turn: CandidateTurn,
        clock: Callable[[], datetime],
    ) -> None:
        self._context_loader = context_loader
        self._lock = lock
        self._event_repository = event_repository
        self._cv_loader = cv_loader
        self._evidence_recorder = evidence_recorder
        self._interviewer_turn = interviewer_turn
        self._candidate_turn = candidate_turn
        self._clock = clock

    async def open_connection(self, token: str) -> InterviewConnection:
        # The source is asked on every connection because it decides whether the interview is still allowed.
        context = await self._context_loader.load(token)
        connection = InterviewConnection(session_id=context.session_id, context=context)
        return SessionRules.pinned(connection, await self._event_repository.list_events(connection.session_id))

    async def register_connection(self, connection: InterviewConnection) -> InterviewConnection:
        return replace(connection, epoch=await self._event_repository.claim_epoch(connection.session_id))

    async def transcript(self, connection: InterviewConnection, last_event_id: UUID | None) -> list[SessionEntry]:
        events = await self._event_repository.list_events(connection.session_id)
        await self._event_repository.require_epoch(connection.session_id, connection.epoch)
        return self._entries_after(events, last_event_id)

    async def open_session(
        self, connection: InterviewConnection, last_event_id: UUID | None
    ) -> AsyncGenerator[SessionOutput, None]:
        session_id = connection.session_id
        async with self._lock.hold(session_id):
            events = await self._event_repository.list_events(session_id)
            await self._event_repository.require_epoch(session_id, connection.epoch)
            if not events:
                SessionRules.require_in_time(connection.context, has_answers=False, now=self._clock())
                events = [await self._start(connection)]
            connection = SessionRules.pinned(connection, events)
            # A previous connection may have stored messages after the transcript was read and before the lock was free.
            for entry in self._entries_after(events, last_event_id):
                yield entry
            state = JournalFolder.fold(events)
            if state.status == SessionStatus.COMPLETED:
                return
            SessionRules.require_not_broken_off(state)
            SessionRules.require_in_time(connection.context, has_answers=state.has_answers, now=self._clock())
            if InterviewPlanner(connection.context.template).pending_question(state) is not None:
                return
            turn_id = uuid4()
            last_message_seq = max(state.messages, default=None)
            if last_message_seq is not None and state.messages[last_message_seq].role == "candidate":
                answer = next(
                    e for e in reversed(events) if isinstance(e, CandidateMessage) and e.seq == last_message_seq
                )
                await self._evidence_recorder.record(connection, events, answer)
                turn_id = answer.turn_id
            async with aclosing(self._interviewer_turn.run(connection, events, turn_id)) as outputs:
                async for output in outputs:
                    yield output

    async def answer(
        self, connection: InterviewConnection, turn_id: UUID, text: str
    ) -> AsyncGenerator[SessionOutput, None]:
        async with aclosing(self._candidate_turn.run(connection, turn_id, text)) as outputs:
            async for output in outputs:
                yield output

    async def pause(self, connection: InterviewConnection) -> None:
        session_id = connection.session_id
        try:
            # A newer connection may hold the lock for a long reply, so a replaced one does not wait for it.
            await self._event_repository.require_epoch(session_id, connection.epoch)
            async with self._lock.hold(session_id):
                events = await self._event_repository.list_events(session_id)
                if not events or JournalFolder.fold(events).status != SessionStatus.IN_PROGRESS:
                    return
                paused = SessionPaused(
                    event_id=uuid4(),
                    session_id=session_id,
                    seq=events[-1].seq + 1,
                    occurred_at=self._clock(),
                    reason=PauseReason.DISCONNECT,
                )
                await self._event_repository.append_many(session_id, connection.epoch, [paused])
        except (SessionReplacedError, SessionErasedError):
            return

    async def _start(self, connection: InterviewConnection) -> SessionStarted:
        cv = await self._cv_loader.load(connection.context)
        started = SessionStarted(
            event_id=uuid4(),
            session_id=connection.session_id,
            seq=1,
            occurred_at=self._clock(),
            template_version=connection.context.template_version,
            cv_attached=cv is not None,
            context=replace(connection.context, cv=cv, cv_reference=None),
        )
        await self._event_repository.append_many(connection.session_id, connection.epoch, [started])
        return started

    @staticmethod
    def _entries_after(events: list[SessionEvent], last_event_id: UUID | None) -> list[SessionEntry]:
        known = {event.event_id for event in events}
        skipping = last_event_id is not None and last_event_id in known
        entries: list[SessionEntry] = []
        for event in events:
            if skipping:
                skipping = event.event_id != last_event_id
                continue
            entry = SessionOutputMapper.transcript_entry(event)
            if entry is not None:
                entries.append(entry)
        return entries
