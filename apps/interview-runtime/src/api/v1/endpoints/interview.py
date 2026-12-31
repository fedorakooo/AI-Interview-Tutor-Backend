import asyncio
import logging
from collections.abc import AsyncGenerator, Awaitable
from contextlib import aclosing
from uuid import UUID

from anyio import CancelScope
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status
from pydantic import ValidationError
from starlette.websockets import WebSocketState

from src.api.dependencies.container import ApiContainer
from src.api.errors.error_mapping import ErrorSpec, resolve_error_spec
from src.api.v1.schemas.interview_protocol import (
    PROTOCOL_VERSION,
    ClientCandidateMessage,
    ClientEndSession,
    ClientHello,
    ClientMessage,
    ClientMessageAdapter,
    ClientPing,
    ClientRequestHint,
    ClientSkipQuestion,
    ErrorCode,
    ServerError,
    ServerHint,
    ServerInterviewerMessageCompleted,
    ServerInterviewerMessageDelta,
    ServerInterviewerMessageStarted,
    ServerMessage,
    ServerPong,
    ServerReady,
    ServerSessionCompleted,
    ServerTranscriptEntry,
)
from src.application.dtos.hint_message import HintMessage
from src.application.dtos.message_completed import MessageCompleted
from src.application.dtos.message_delta import MessageDelta
from src.application.dtos.session_entry import SessionEntry
from src.application.dtos.session_output import SessionOutput
from src.application.dtos.transcript_entry import TranscriptEntry
from src.config import settings
from src.domain.entities.interview_connection import InterviewConnection
from src.domain.exceptions.interview_service_error import InterviewServiceError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/interview", tags=["Interview"])


async def _send(websocket: WebSocket, message: ServerMessage) -> None:
    await websocket.send_text(message.model_dump_json())


async def _reject(websocket: WebSocket, code: ErrorCode, message: str, close_code: int) -> None:
    await _send(websocket, ServerError(code=code, message=message))
    await websocket.close(code=close_code)


def _parse_client_message(raw: str) -> ClientMessage | None:
    try:
        return ClientMessageAdapter.validate_json(raw)
    except ValidationError:
        return None


async def _receive_hello(websocket: WebSocket) -> ClientHello | None:
    try:
        raw = await asyncio.wait_for(websocket.receive_text(), timeout=settings.interview_hello_timeout_seconds)
    except TimeoutError:
        await _reject(websocket, ErrorCode.INVALID_MESSAGE, "Hello message timed out", status.WS_1008_POLICY_VIOLATION)
        return None

    message = _parse_client_message(raw)
    if not isinstance(message, ClientHello):
        await _reject(websocket, ErrorCode.INVALID_MESSAGE, "Expected a hello message", status.WS_1008_POLICY_VIOLATION)
        return None
    if message.protocol_version != PROTOCOL_VERSION:
        await _reject(
            websocket,
            ErrorCode.UNSUPPORTED_PROTOCOL_VERSION,
            f"Supported protocol version is {PROTOCOL_VERSION}",
            status.WS_1008_POLICY_VIOLATION,
        )
        return None
    return message


async def _send_error(websocket: WebSocket, exc: BaseException) -> ErrorSpec:
    spec = resolve_error_spec(exc)
    await _send(
        websocket,
        ServerError(code=spec.ws_code or ErrorCode.INTERNAL_ERROR, message=spec.detail, retryable=spec.retryable),
    )
    return spec


async def _close_with_error(websocket: WebSocket, exc: BaseException) -> None:
    spec = await _send_error(websocket, exc)
    await websocket.close(code=spec.ws_close_code or status.WS_1011_INTERNAL_ERROR)


async def _connected_or_closed(
    websocket: WebSocket, connecting: Awaitable[InterviewConnection]
) -> InterviewConnection | None:
    try:
        return await connecting
    except InterviewServiceError as exc:
        await _close_with_error(websocket, exc)
        return None


async def _send_entry(websocket: WebSocket, entry: SessionEntry) -> None:
    if isinstance(entry, TranscriptEntry):
        await _send(
            websocket,
            ServerTranscriptEntry(
                event_id=entry.event_id,
                seq=entry.seq,
                role=entry.role,
                text=entry.text,
                occurred_at=entry.occurred_at,
            ),
        )
    elif isinstance(entry, HintMessage):
        await _send(
            websocket, ServerHint(turn_id=entry.turn_id, event_id=entry.event_id, seq=entry.seq, text=entry.text)
        )
    else:
        await _send(websocket, ServerSessionCompleted(event_id=entry.event_id, seq=entry.seq))


async def _stream(websocket: WebSocket, outputs: AsyncGenerator[SessionOutput, None]) -> None:
    started: set[UUID] = set()
    # A client can leave in the middle of a reply. Its model call and the session lock must not stay open.
    async with aclosing(outputs):
        async for output in outputs:
            if isinstance(output, MessageDelta):
                if output.message_id not in started:
                    started.add(output.message_id)
                    await _send(
                        websocket, ServerInterviewerMessageStarted(turn_id=output.turn_id, message_id=output.message_id)
                    )
                await _send(
                    websocket,
                    ServerInterviewerMessageDelta(
                        turn_id=output.turn_id, message_id=output.message_id, delta=output.delta
                    ),
                )
            elif isinstance(output, MessageCompleted):
                await _send(
                    websocket,
                    ServerInterviewerMessageCompleted(
                        turn_id=output.turn_id,
                        message_id=output.event_id,
                        event_id=output.event_id,
                        seq=output.seq,
                        text=output.text,
                    ),
                )
            else:
                await _send_entry(websocket, output)


async def _stream_guarded(websocket: WebSocket, outputs: AsyncGenerator[SessionOutput, None]) -> bool:
    try:
        await _stream(websocket, outputs)
    except WebSocketDisconnect:
        raise
    except Exception as exc:
        spec = await _send_error(websocket, exc)
        if spec.ws_close_code is not None:
            await websocket.close(code=spec.ws_close_code)
            return False
    return True


def _start_command(
    container: ApiContainer, connection: InterviewConnection, message: ClientMessage | None
) -> AsyncGenerator[SessionOutput, None] | None:
    commands = container.interview_command_service
    if isinstance(message, ClientCandidateMessage):
        return container.interview_session_service.answer(connection, message.turn_id, message.text)
    if isinstance(message, ClientRequestHint):
        return commands.request_hint(connection, message.turn_id)
    if isinstance(message, ClientSkipQuestion):
        return commands.skip_question(connection, message.turn_id)
    if isinstance(message, ClientEndSession):
        return commands.end_session(connection)
    return None


async def _serve(
    websocket: WebSocket, container: ApiContainer, connection: InterviewConnection, last_event_id: UUID | None
) -> None:
    service = container.interview_session_service
    for entry in await service.transcript(connection, last_event_id):
        await _send_entry(websocket, entry)
        last_event_id = entry.event_id
    if not await _stream_guarded(websocket, service.open_session(connection, last_event_id)):
        return
    while True:
        message = _parse_client_message(await websocket.receive_text())
        if isinstance(message, ClientPing):
            await _send(websocket, ServerPong())
            continue
        outputs = _start_command(container, connection, message)
        if outputs is None:
            await _send(websocket, ServerError(code=ErrorCode.INVALID_MESSAGE, message="Unexpected message"))
        elif not await _stream_guarded(websocket, outputs):
            return


async def _serve_until_refused(
    websocket: WebSocket, container: ApiContainer, connection: InterviewConnection, last_event_id: UUID | None
) -> None:
    serving = asyncio.create_task(_serve(websocket, container, connection, last_event_id))
    watching = asyncio.create_task(container.connection_watch_service.wait_until_refused(connection))
    is_served = False
    try:
        await asyncio.wait((serving, watching), return_when=asyncio.FIRST_COMPLETED)
        is_served = serving.done()
    finally:
        # A model call of a replaced connection must stop, because the new connection waits for the session lock.
        serving.cancel()
        watching.cancel()
        with CancelScope(shield=True):
            await asyncio.gather(serving, watching, return_exceptions=True)
    if is_served:
        serving.result()
        return
    refusal = watching.exception()
    # The refused write of a turn may have closed the socket already.
    if refusal is not None and websocket.application_state == WebSocketState.CONNECTED:
        await _close_with_error(websocket, refusal)


@router.websocket("/ws")
async def interview_ws(websocket: WebSocket) -> None:
    container: ApiContainer = websocket.app.state.container
    await websocket.accept()
    hello = await _receive_hello(websocket)
    if hello is None:
        return
    service = container.interview_session_service
    connection = await _connected_or_closed(websocket, service.open_connection(hello.token))
    if connection is None:
        return

    registered: InterviewConnection | None = None
    try:
        registered = await _connected_or_closed(websocket, service.register_connection(connection))
        if registered is not None:
            await _send(
                websocket,
                ServerReady(
                    attempt_id=registered.session_id,
                    language=registered.language,
                    question_count=registered.question_count,
                    duration_minutes=registered.duration_minutes,
                    last_event_id=hello.last_event_id,
                ),
            )
            await _serve_until_refused(websocket, container, registered, hello.last_event_id)
    except WebSocketDisconnect:
        pass
    except InterviewServiceError as exc:
        await _close_with_error(websocket, exc)
    finally:
        try:
            if registered is not None:
                with CancelScope(shield=True):
                    await service.pause(registered)
        except Exception:
            logger.exception("Pausing the interview session failed for session %s", connection.session_id)
