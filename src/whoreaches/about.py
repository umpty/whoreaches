"""What the guard may know about a request that changes something."""

from dataclasses import dataclass

from whoreaches.plan import Seed


@dataclass(frozen=True, slots=True)
class About:
    existing: bool = False
    seed: Seed | None = None
