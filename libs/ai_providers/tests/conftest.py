import json
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from ai_providers import AiProviderSettings


@dataclass
class Reply:
    body: object = None
    status: int = 200
    events: list[dict[str, Any]] | None = None
    delay: float = 0.0
    # Close the connection in the middle of the stream instead of finishing it.
    broken: bool = False


@dataclass
class StubProvider:
    """A local HTTP server that answers for a provider. Each API path has its own queue of replies."""

    url: str = ""
    replies: dict[str, list[Reply]] = field(default_factory=dict)
    requests: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    def add(self, path: str, *replies: Reply) -> None:
        self.replies.setdefault(path, []).extend(replies)


CHAT = "/v1/chat/completions"
RESPONSES = "/v1/responses"
GEMINI = "/v1beta/models/gemini-2.0-flash:generateContent"


def chat_reply(content: str) -> Reply:
    message = {"role": "assistant", "content": content, "refusal": None}
    return Reply(
        {
            "id": "stub",
            "object": "chat.completion",
            "created": 0,
            "model": "stub",
            "provider": "stub",
            "choices": [
                {
                    "index": 0,
                    "message": message,
                    "finish_reason": "stop",
                    "native_finish_reason": "stop",
                    "logprobs": None,
                }
            ],
            "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
        }
    )


def tool_reply(name: str, arguments: str) -> Reply:
    reply = chat_reply("")
    assert isinstance(reply.body, dict)
    choice = reply.body["choices"][0]
    choice["finish_reason"] = choice["native_finish_reason"] = "tool_calls"
    choice["message"]["tool_calls"] = [
        {"id": "call", "type": "function", "function": {"name": name, "arguments": arguments}}
    ]
    return reply


def gemini_reply(content: str) -> Reply:
    return Reply(
        {
            "candidates": [
                {"content": {"role": "model", "parts": [{"text": content}]}, "finishReason": "STOP", "index": 0}
            ],
            "usageMetadata": {"promptTokenCount": 13, "candidatesTokenCount": 5, "totalTokenCount": 18},
        }
    )


def error_reply(status: int, message: str = "stub", code: str | None = None) -> Reply:
    return Reply({"error": {"message": message, "type": "stub", "code": code}}, status)


def _response(status: str, **extra: Any) -> dict[str, Any]:
    return {
        "id": "resp",
        "object": "response",
        "created_at": 0,
        "status": status,
        "model": "stub",
        "output": [],
        "parallel_tool_calls": True,
        "tool_choice": "auto",
        "tools": [],
        "usage": None,
        **extra,
    }


def stream_reply(*words: str, failure: str | None = None, broken: bool = False) -> Reply:
    """Stream words through the Responses API, then finish, report a failure, or break the connection."""
    position = {"item_id": "msg", "output_index": 0, "content_index": 0}
    item = {"type": "message", "id": "msg", "role": "assistant", "status": "in_progress", "content": []}
    part = {"type": "output_text", "text": "", "annotations": [], "logprobs": []}
    events: list[dict[str, Any]] = [{"type": "response.created", "response": _response("in_progress")}]
    if words or failure is None:
        events.append({"type": "response.output_item.added", "output_index": 0, "item": item})
        events.append({"type": "response.content_part.added", **position, "part": part})
    events += [{"type": "response.output_text.delta", **position, "delta": word, "logprobs": []} for word in words]
    if failure is not None:
        error = {"code": failure, "message": "stub"}
        events.append({"type": "response.failed", "response": _response("failed", error=error)})
    elif not broken:
        usage = {
            "input_tokens": 17,
            "input_tokens_details": {"cached_tokens": 0},
            "output_tokens": 3,
            "output_tokens_details": {"reasoning_tokens": 0},
            "total_tokens": 20,
        }
        events.append({"type": "response.completed", "response": _response("completed", usage=usage)})
    return Reply(events=events, broken=broken)


@pytest.fixture
def provider() -> Iterator[StubProvider]:
    stub = StubProvider()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args: object) -> None:
            pass

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            path = self.path.split("?")[0]
            stub.requests.append((path, body))
            reply = stub.replies[path].pop(0)
            time.sleep(reply.delay)
            try:
                self._stream(reply) if reply.events is not None else self._json(reply)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def _json(self, reply: Reply) -> None:
            data = json.dumps(reply.body).encode()
            self.send_response(reply.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _stream(self, reply: Reply) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            for number, event in enumerate(reply.events or []):
                data = f"event: {event['type']}\ndata: {json.dumps(event | {'sequence_number': number})}\n\n".encode()
                self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
                self.wfile.flush()
            if not reply.broken:
                self.wfile.write(b"0\r\n\r\n")
            self.close_connection = True

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    stub.url = f"http://127.0.0.1:{server.server_port}"
    yield stub
    server.shutdown()
    server.server_close()


@pytest.fixture
def settings(provider: StubProvider) -> AiProviderSettings:
    return AiProviderSettings(
        _env_file=None,
        openai_api_key="stub",
        openai_base_url=f"{provider.url}/v1",
        openrouter_api_key="stub",
        openrouter_base_url=f"{provider.url}/v1",
        google_api_key="stub",
        google_base_url=provider.url,
        ai_max_retries=0,
    )
