"""Sends one request at a time and reads the whole answer, within limits."""

import datetime
import socket
import ssl
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from importlib.metadata import version
from typing import Final

import h11

from whoreaches.errors import Interrupted, StopError
from whoreaches.plan import Agreement, Target
from whoreaches.scope import Pace, in_force

LARGEST_ANSWER: Final = 1024 * 1024
LARGEST_HEAD: Final = 64 * 1024
CONNECT_SECONDS: Final = 5.0
MOST_WAIT: Final = 30.0
MOST_RETRIES: Final = 2
MOST_FAILURES: Final = 10
STEP: Final = 0.1
LIMITED: Final = {429, 503}


@dataclass(slots=True)
class Answer:
    status: int | None = None
    headers: list[tuple[str, str]] = field(default_factory=list)
    body: bytes = b""
    fault: str | None = None
    limited: bool = False
    sent: bool = False

    @property
    def is_complete(self) -> bool:
        return self.status is not None and self.fault is None

    def header(self, name: str) -> str | None:
        return next((value for key, value in self.headers if key == name), None)


@dataclass(frozen=True, slots=True)
class Sent:
    method: str
    path: str
    headers: tuple[tuple[str, str], ...]
    body: bytes | None


type Audit = Callable[[str], None]


@dataclass(frozen=True, slots=True)
class Options:
    agreement: Agreement | None
    timeout: float
    context: ssl.SSLContext | None
    contact: str | None
    today: Callable[[], datetime.date]


class Client:
    """Connects only to the addresses that were checked, and never follows a redirect."""

    def __init__(self, target: Target, addresses: list[str], pace: Pace, options: Options) -> None:
        self.target = target
        self.addresses = addresses
        self.pace = pace
        self.options = options
        self.count = 0
        self.answered = 0
        self.signalled: int | None = None
        self.failures = 0

    def send(self, sent: Sent) -> Answer:
        answer = Answer()
        for _ in range(MOST_RETRIES + 1):
            in_force(self.options.agreement, self.options.today())
            self.pause()
            self.count += 1
            answer = self.once(sent)
            if answer.fault is not None:
                self.failures += 1
                if self.failures >= MOST_FAILURES:
                    raise StopError("ten requests in a row failed, so the run stops")
                return answer
            self.failures = 0
            self.answered += 1
            if answer.status in LIMITED:
                answer.limited = True
                self.pace.later(self.retry_after(answer))
                if sent.method not in {"GET", "DELETE"}:
                    return answer
                continue
            break
        return answer

    def pause(self) -> None:
        """Waits for the turn in small steps, so that a signal is seen at once."""
        while True:
            if self.signalled is not None:
                raise Interrupted(self.signalled)
            if (left := self.pace.remaining()) <= 0:
                break
            self.pace.sleep(min(left, STEP))
        self.pace.mark()

    @staticmethod
    def retry_after(answer: Answer) -> float:
        value = answer.header("retry-after") or ""
        return min(float(value), MOST_WAIT) if value.isdigit() else 1.0

    def once(self, sent: Sent) -> Answer:
        answer = Answer()
        deadline = time.monotonic() + self.options.timeout
        try:
            with self.connect(deadline) as stream:
                self.exchange(stream, sent, answer, deadline)
        except TimeoutError:
            answer.fault = "no complete answer in time"
        except ssl.SSLError:
            answer.fault = "the certificate or the encryption was refused"
        except OSError, h11.ProtocolError:
            answer.fault = answer.fault or "the connection failed or broke the rules of HTTP"
        return answer

    def connect(self, deadline: float) -> socket.socket:
        last: OSError | None = None
        for address in self.addresses:
            left = min(CONNECT_SECONDS, deadline - time.monotonic())
            try:
                raw = socket.create_connection((address, self.target.port), timeout=max(left, 0.1))
            except OSError as error:
                last = error
                continue
            context = self.options.context
            if self.target.scheme == "https" and context is not None:
                try:
                    return context.wrap_socket(raw, server_hostname=self.target.host)
                except OSError, ssl.SSLError:
                    raw.close()
                    raise
            return raw
        raise last or OSError("no address")

    def exchange(self, stream: socket.socket, sent: Sent, answer: Answer, deadline: float) -> None:
        rules = h11.Connection(h11.CLIENT, max_incomplete_event_size=LARGEST_HEAD)
        headers = [
            ("host", self.target.authority),
            ("connection", "close"),
            ("user-agent", f"whoreaches/{version('whoreaches')}"),
            ("accept", "application/json, */*;q=0.5"),
            *sent.headers,
        ]
        if self.options.contact:
            headers.append(("from", self.options.contact))
        if sent.body is not None:
            headers.append(("content-length", str(len(sent.body))))
        data = rules.send(h11.Request(method=sent.method, target=sent.path, headers=headers))
        if sent.body:
            data += rules.send(h11.Data(data=sent.body)) or b""
        data += rules.send(h11.EndOfMessage()) or b""
        stream.settimeout(max(deadline - time.monotonic(), 0.1))
        stream.sendall(data or b"")
        answer.sent = True
        body = bytearray()
        while True:
            event = rules.next_event()
            if event is h11.NEED_DATA:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError
                stream.settimeout(left)
                rules.receive_data(stream.recv(65536))
                continue
            if isinstance(event, h11.Response):
                answer.status = event.status_code
                answer.headers = [
                    (key.decode("latin-1").lower(), value.decode("latin-1"))
                    for key, value in event.headers
                ]
                if sum(len(key) + len(value) for key, value in answer.headers) > LARGEST_HEAD:
                    answer.fault = "the head of the answer is larger than 64 KiB"
                    answer.headers = []
                    return
            elif isinstance(event, h11.Data):
                body += event.data
                if len(body) > LARGEST_ANSWER:
                    answer.fault = "the answer is larger than 1 MiB"
                    return
            elif isinstance(event, h11.EndOfMessage | h11.ConnectionClosed):
                break
            elif isinstance(event, h11.InformationalResponse):
                continue
        answer.body = bytes(body)
