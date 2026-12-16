import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeHandler(BaseHTTPRequestHandler):
    """Base handler with JSON helpers and a health endpoint."""

    def read_body(self) -> str:
        return self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()

    def send_body(self, body: str, content_type: str, status: int = 200) -> None:
        data = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, payload: object, status: int = 200) -> None:
        self.send_body(json.dumps(payload), "application/json", status)

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        if self.path != "/health":
            super().log_request(code, size)


def serve(handler: type[FakeHandler]) -> None:
    ThreadingHTTPServer(("0.0.0.0", 8080), handler).serve_forever()
