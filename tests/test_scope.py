import datetime

import pytest

from whoreaches import plan as plans
from whoreaches.errors import StopError, UsageError
from whoreaches.scope import Pace, allowed, in_force, is_local

TODAY = datetime.date(2026, 12, 28)


def target(text: str = "http://localhost:8000") -> plans.Target:
    return plans.parse_target(text)


@pytest.mark.parametrize(
    ("address", "local"),
    [
        ("127.0.0.1", True),
        ("127.9.9.9", True),
        ("::1", True),
        ("::ffff:127.0.0.1", True),
        ("10.0.0.5", False),
        ("192.168.1.2", False),
        ("169.254.169.254", False),
        ("0.0.0.0", False),  # noqa: S104 - an address to refuse
        ("93.184.216.34", False),
        ("::ffff:10.0.0.1", False),
    ],
)
def test_only_this_machine_is_local(address: str, local: bool) -> None:
    assert is_local(address) is local


def test_a_local_name_needs_no_agreement() -> None:
    assert allowed(target(), None, TODAY, lambda *_: ["127.0.0.1", "::1"]) == ["127.0.0.1", "::1"]


def test_one_foreign_address_among_local_ones_refuses_the_name() -> None:
    with pytest.raises(UsageError, match="not this machine"):
        allowed(target(), None, TODAY, lambda *_: ["127.0.0.1", "10.1.1.1"])


def test_a_foreign_host_is_refused_without_an_agreement() -> None:
    with pytest.raises(UsageError, match=r"\[agreement\]"):
        allowed(target("http://shop.example"), None, TODAY, lambda *_: ["93.184.216.34"])


def test_an_agreement_opens_exactly_its_host_until_its_day() -> None:
    agreement = plans.Agreement("shop.example", "Kim Jansen", datetime.date(2027, 3, 31))
    found = allowed(target("http://shop.example"), agreement, TODAY, lambda *_: ["93.184.216.34"])
    assert found == ["93.184.216.34"]
    with pytest.raises(UsageError, match=r"the agreement is for shop\.example"):
        allowed(target("http://other.example"), agreement, TODAY, lambda *_: ["93.184.216.34"])
    ended = datetime.date(2027, 4, 1)
    with pytest.raises(UsageError, match="ended on 2027-03-31"):
        allowed(target("http://shop.example"), agreement, ended, lambda *_: ["93.184.216.34"])
    in_force(agreement, datetime.date(2027, 3, 31))


def test_the_name_is_looked_up_once() -> None:
    calls: list[str] = []

    def find(host: str, port: int) -> list[str]:
        calls.append(f"{host}:{port}")
        return ["127.0.0.1"]

    allowed(target(), None, TODAY, find)
    assert calls == ["localhost:8000"]


def test_a_name_without_an_address_stops() -> None:
    with pytest.raises(StopError, match="no address"):
        allowed(target(), None, TODAY, lambda *_: [])


def test_the_pace_keeps_the_distance_and_obeys_the_server() -> None:
    clock = [0.0]
    slept: list[float] = []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        clock[0] += seconds

    pace = Pace(5.0, now=lambda: clock[0], sleep=sleep)
    for _ in range(6):
        pace.wait()
    assert slept == pytest.approx([0.2] * 5)
    pace.later(3.0)
    pace.wait()
    assert slept[-1] == pytest.approx(3.0)
