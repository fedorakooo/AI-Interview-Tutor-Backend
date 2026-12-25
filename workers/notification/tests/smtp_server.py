import socketserver
import ssl
import subprocess
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from tempfile import TemporaryDirectory


@cache
def create_contexts() -> tuple[ssl.SSLContext, ssl.SSLContext]:
    """Return the TLS settings of the server and of a client that trusts it. The key exists only during the tests."""
    with TemporaryDirectory() as directory:
        key, certificate = Path(directory) / "key", Path(directory) / "certificate"
        command = "openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=localhost"
        names = ["-addext", "subjectAltName=DNS:localhost", "-keyout", str(key), "-out", str(certificate)]
        subprocess.run([*command.split(), *names], check=True, capture_output=True)
        server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server.load_cert_chain(certificate, key)
        return server, ssl.create_default_context(cafile=certificate)


@dataclass
class SMTPServer:
    """A mail server on a free port of the machine. ``answers`` replaces its answer to a command."""

    answers: dict[str, str] = field(default_factory=dict)
    offers: tuple[str, ...] = ("STARTTLS", "AUTH PLAIN LOGIN")
    is_tls: bool = False
    silent_after: str | None = None
    port: int = 0
    commands: list[str] = field(default_factory=list)
    # Whether TLS was on when the command came.
    secured: dict[str, bool] = field(default_factory=dict)
    messages: list[bytes] = field(default_factory=list)
    finished: threading.Event = field(default_factory=threading.Event)

    def talk(self, handler: socketserver.StreamRequestHandler) -> None:
        connection = handler.request
        is_secure = self.is_tls
        if self.is_tls:
            connection = create_contexts()[0].wrap_socket(connection, server_side=True)
        lines = connection.makefile("rb")

        def answer(text: str) -> None:
            connection.sendall(text.encode() + b"\r\n")

        answer(self.answers.get("CONNECT", "220 ready"))
        while line := lines.readline():
            command = line.decode().split()[0].upper()
            self.commands.append(line.decode().strip())
            self.secured[command] = is_secure
            if command == self.silent_after:
                self.finished.wait(10)
                return
            if command in self.answers:
                answer(self.answers[command])
            elif command == "EHLO":
                offers = [item for item in self.offers if not (is_secure and item == "STARTTLS")]
                # The client takes the first line as the greeting.
                answer("\r\n".join(["250-test", *(f"250-{item}" for item in offers), "250 HELP"]))
            elif command == "STARTTLS":
                answer("220 go ahead")
                connection = create_contexts()[0].wrap_socket(connection, server_side=True)
                lines, is_secure = connection.makefile("rb"), True
            elif command == "AUTH":
                answer("235 welcome")
            elif command == "DATA":
                answer("354 go ahead")
                content = b""
                while (part := lines.readline()) not in (b".\r\n", b""):
                    content += part
                self.messages.append(content)
                answer(self.answers.get("CONTENT", "250 accepted"))
            elif command == "QUIT":
                answer("221 bye")
                return
            else:
                answer("250 ok")


@contextmanager
def running(server: SMTPServer) -> Iterator[SMTPServer]:
    class Handler(socketserver.StreamRequestHandler):
        def handle(self) -> None:
            try:
                server.talk(self)
            except OSError:
                pass  # The client left, for example because it does not trust the certificate.

    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler) as listener:
        listener.daemon_threads = True
        server.port = listener.server_address[1]
        thread = threading.Thread(target=listener.serve_forever, kwargs={"poll_interval": 0.05})
        thread.start()
        try:
            yield server
        finally:
            server.finished.set()
            listener.shutdown()
            thread.join()
