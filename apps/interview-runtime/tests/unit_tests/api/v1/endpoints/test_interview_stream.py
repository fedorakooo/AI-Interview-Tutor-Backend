from collections.abc import AsyncGenerator
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import WebSocketDisconnect
from src.api.v1.endpoints.interview import _stream
from src.application.dtos.message_delta import MessageDelta
from src.application.dtos.session_output import SessionOutput


async def test_the_reply_is_closed_when_the_client_disconnects() -> None:
    closed = False

    async def reply() -> AsyncGenerator[SessionOutput, None]:
        nonlocal closed
        try:
            yield MessageDelta(turn_id=uuid4(), message_id=uuid4(), delta="Hello")
        finally:
            closed = True

    websocket = AsyncMock()
    websocket.send_json.side_effect = websocket.send_text.side_effect = WebSocketDisconnect()
    outputs = reply()

    with pytest.raises(WebSocketDisconnect):
        await _stream(websocket, outputs)

    assert closed
