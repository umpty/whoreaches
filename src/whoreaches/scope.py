"""Decides what may be contacted, and how fast. Every connection asks here."""

import datetime
import ipaddress
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from whoreaches.clean import clean
from whoreaches.errors import StopError, UsageError
from whoreaches.plan import Agreement, Target

type Resolve = Callable[[str, int], list[str]]


def resolve(host: str, port: int) -> list[str]:
    try:
        found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError, UnicodeError:
        raise StopError(f"the name {clean(host)} has no address") from None
    return list(dict.fromkeys(str(one[4][0]) for one in found))


def is_local(address: str) -> bool:
    """Only this machine itself. Another one in the same network belongs to somebody."""
    parsed = ipaddress.ip_address(address)
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped:
        parsed = parsed.ipv4_mapped
    return parsed.is_loopback


def allowed(
    target: Target, agreement: Agreement | None, today: datetime.date, find: Resolve = resolve
) -> list[str]:
    """The addresses that may be connected to. They are looked up here, and never again."""
    if agreement is not None:
        if agreement.host != target.host.lower():
            raise UsageError(
                f"the agreement is for {clean(agreement.host)}, and the target is "
                f"{clean(target.host)}"
            )
        in_force(agreement, today)
    addresses = find(target.host, target.port)
    if not addresses:
        raise StopError(f"the name {clean(target.host)} has no address")
    if agreement is None:
        for address in addresses:
            if not is_local(address):
                raise UsageError(
                    f"{clean(target.host)} is {address}, which is not this machine. The plan "
                    "has to say who agreed: [agreement] with host, by and until"
                )
    return addresses


def in_force(agreement: Agreement | None, today: datetime.date) -> None:
    if agreement is not None and today > agreement.until:
        raise UsageError(f"the agreement for {clean(agreement.host)} ended on {agreement.until}")


@dataclass
class Pace:
    """At most the stated number of requests a second, and slower when the server asks for it."""

    rate: float
    now: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    next: float = field(default=0.0)

    def remaining(self) -> float:
        return self.next - self.now()

    def mark(self) -> None:
        self.next = self.now() + 1.0 / self.rate

    def wait(self) -> None:
        if (left := self.remaining()) > 0:
            self.sleep(left)
        self.mark()

    def later(self, seconds: float) -> None:
        self.next = max(self.next, self.now() + seconds)
