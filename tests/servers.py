"""Servers that answer with exactly what a test wants, byte for byte."""

import socket
import socketserver
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

type Respond = Callable[[bytes], bytes]


@dataclass
class Raw:
    port: int
    heads: list[bytes] = field(default_factory=list)
    times: list[float] = field(default_factory=list)

    @property
    def target(self) -> str:
        return f"http://127.0.0.1:{self.port}"


@contextmanager
def raw(respond: Respond) -> Iterator[Raw]:
    """Reads the head of every request, answers with the bytes that `respond` makes."""
    served = Raw(0)

    class Handler(socketserver.BaseRequestHandler):
        def handle(self) -> None:
            data = b""
            self.request.settimeout(5)
            try:
                while b"\r\n\r\n" not in data:
                    chunk = self.request.recv(65536)
                    if not chunk:
                        return
                    data += chunk
                served.heads.append(data)
                served.times.append(time.monotonic())
                self.request.sendall(respond(data))
            except OSError:
                return

    class Server(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    with Server(("127.0.0.1", 0), Handler) as server:
        served.port = int(server.server_address[1])
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield served
        finally:
            server.shutdown()
            thread.join()


def reply(status: int, body: bytes = b"", *headers: str) -> bytes:
    head = "".join(f"{line}\r\n" for line in headers)
    return (
        f"HTTP/1.1 {status} X\r\nContent-Length: {len(body)}\r\nConnection: close\r\n{head}\r\n"
    ).encode() + body


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])
