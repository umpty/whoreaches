import datetime
import ssl
import time
from functools import partial

import pytest
from tests.servers import Raw, free_port, raw, reply

from whoreaches import plan as plans
from whoreaches.errors import Interrupted, StopError, UsageError
from whoreaches.scope import Pace
from whoreaches.wire import MOST_FAILURES, Client, Options, Sent

TODAY = datetime.date(2026, 12, 28)


def client(served: Raw | int, timeout: float = 3.0, pace: Pace | None = None) -> Client:
    port = served.port if isinstance(served, Raw) else served
    target = plans.parse_target(f"http://127.0.0.1:{port}")
    options = Options(None, timeout, None, "ops@example.test", lambda: TODAY)
    return Client(target, ["127.0.0.1"], pace or Pace(1000.0), options)


def constant(text: bytes, _: bytes) -> bytes:
    return text


def get(path: str = "/x") -> Sent:
    return Sent("GET", path, (), None)


def test_reads_a_complete_answer() -> None:
    with raw(lambda _: reply(200, b'{"a": 1}', "X-Thing: yes")) as served:
        answer = client(served).send(get())
    assert (answer.status, answer.body, answer.header("x-thing")) == (200, b'{"a": 1}', "yes")
    assert answer.is_complete


def test_names_itself_and_the_contact_and_the_host() -> None:
    with raw(lambda _: reply(200)) as served:
        client(served).send(get())
    head = served.heads[0].decode().lower()
    assert "user-agent: whoreaches/" in head
    assert "from: ops@example.test" in head
    assert f"host: 127.0.0.1:{served.port}" in head


def test_a_redirect_to_another_host_is_not_followed() -> None:
    with raw(lambda _: reply(200, b"secret")) as other:
        location = f"Location: {other.target}/steal"
        with raw(lambda _: reply(302, b"", location)) as served:
            answer = client(served).send(get())
    assert answer.status == 302
    assert answer.header("location") == f"{other.target}/steal"
    assert other.heads == []
    assert len(served.heads) == 1


def test_an_answer_over_one_mebibyte_is_refused() -> None:
    with raw(lambda _: reply(200, b"x" * (1024 * 1024 + 1))) as served:
        answer = client(served).send(get())
    assert answer.fault == "the answer is larger than 1 MiB"
    assert not answer.is_complete


def test_a_head_that_never_ends_is_refused() -> None:
    junk = b"HTTP/1.1 200 X\r\n" + b"X-Pad: " + b"a" * 100_000 + b"\r\n\r\n"
    with raw(lambda _: junk) as served:
        answer = client(served).send(get())
    assert answer.fault is not None


def test_garbage_and_early_close_are_faults_and_no_crash() -> None:
    for text in (b"hello\r\n\r\n", b"HTTP/1.1 200 X\r\nContent-Length: 50\r\n\r\nshort", b""):
        with raw(partial(constant, text)) as served:
            answer = client(served).send(get())
        assert answer.fault is not None, text


def test_a_slow_server_ends_at_the_deadline() -> None:
    def slow(_: bytes) -> bytes:
        time.sleep(1.5)
        return reply(200)

    with raw(slow) as served:
        started = time.monotonic()
        answer = client(served, timeout=0.5).send(get())
    assert answer.fault == "no complete answer in time"
    assert time.monotonic() - started < 1.4


def test_a_value_with_a_line_break_cannot_split_a_request() -> None:
    with raw(lambda _: reply(200)) as served:
        sent = Sent("GET", "/a%0d%0aX-Evil:%20yes", (), None)
        client(served).send(sent)
    assert b"X-Evil" not in served.heads[0].split(b"\r\n", 1)[1]


def test_rate_limit_answers_slow_the_pace_and_are_marked() -> None:
    clock = [100.0]
    seen: list[float] = []

    def sleep(seconds: float) -> None:
        seen.append(seconds)
        clock[0] += seconds

    with raw(lambda _: reply(429, b"", "Retry-After: 7")) as served:
        pace = Pace(1000.0, now=lambda: clock[0], sleep=sleep)
        answer = client(served, pace=pace).send(get())
    assert answer.limited
    assert len(served.heads) == 3
    assert sum(seen) >= 13.9


def test_a_signal_is_seen_while_waiting_for_the_turn() -> None:
    clock = [0.0]

    def sleep(seconds: float) -> None:
        clock[0] += seconds

    pace = Pace(1.0, now=lambda: clock[0], sleep=sleep)
    one = client(free_port(), pace=pace)
    pace.later(30.0)
    one.signalled = 2
    with pytest.raises(Interrupted) as caught:
        one.send(get())
    assert caught.value.number == 2
    assert clock[0] == 0.0


def test_a_request_that_writes_is_never_sent_again_after_a_rate_limit() -> None:
    with raw(lambda _: reply(429, b"", "Retry-After: 0")) as served:
        answer = client(served).send(Sent("POST", "/orders", (), b"{}"))
    assert answer.limited
    assert len(served.heads) == 1


def test_a_dead_target_stops_the_run_after_ten_failures() -> None:
    one = client(free_port(), timeout=1.0)
    for _ in range(MOST_FAILURES - 1):
        assert one.send(get()).fault is not None
    with pytest.raises(StopError, match="ten requests in a row"):
        one.send(get())


def test_an_agreement_that_ended_stops_every_request() -> None:
    agreement = plans.Agreement("127.0.0.1", "Kim", datetime.date(2026, 12, 27))
    target = plans.parse_target("http://127.0.0.1:1")
    options = Options(agreement, 1.0, None, None, lambda: TODAY)
    with pytest.raises(UsageError, match="ended on 2026-12-27"):
        Client(target, ["127.0.0.1"], Pace(1000.0), options).send(get())


def test_a_certificate_that_is_not_trusted_is_a_fault() -> None:
    target = plans.parse_target("https://127.0.0.1:1")
    options = Options(None, 1.0, ssl.create_default_context(), None, lambda: TODAY)
    answer = Client(target, ["127.0.0.1"], Pace(1000.0), options).send(get())
    assert answer.fault is not None
