"""The list of everything a run may send that changes something, and the user's agreement to it."""

import hashlib
import os
from pathlib import Path

from whoreaches.clean import clean
from whoreaches.plan import Plan
from whoreaches.records import state_file

SEPARATOR = "\n"


def writes_list(plan: Plan) -> list[str]:
    """Every request that writes, with the users that send it and what it is expected to touch."""
    users = ", ".join(clean(user.name) for user in plan.users)
    lines: list[str] = []
    for seed in plan.seeds:
        names = seed.owners or tuple(u.name for u in plan.users if not u.is_anonymous)
        owners = ", ".join(clean(name) for name in names)
        lines.append(
            f"{clean(seed.make.text)} as {owners}: makes a record of this run "
            f"(seed {clean(seed.name)})"
        )
        if seed.remove is not None:
            who = clean(seed.remove_as) if seed.remove_as else "its owner"
            lines.append(
                f"{clean(seed.remove.text)} as {who}: removes a record of this run "
                f"(seed {clean(seed.name)})"
            )
    for op in plan.ops:
        if not op.request.is_write or not op.is_decided:
            continue
        if op.existing is not None:
            touch = f"can change something that exists ({clean(op.existing)})"
        elif op.mine:
            touch = "touches only a record of this run"
        else:
            touch = "can change something that exists"
        lines.append(f"{clean(op.text)} as {users}: {touch}")
    return lines


def fingerprint(lines: list[str], target: str) -> str:
    return hashlib.sha256(f"{target}{SEPARATOR}{SEPARATOR.join(lines)}".encode()).hexdigest()


def agreement_file(plan: Path, target: str) -> Path:
    return state_file(plan, target).with_suffix(".agreed")


def agreed(plan: Path, target: str, lines: list[str]) -> bool:
    try:
        return agreement_file(plan, target).read_text().strip() == fingerprint(lines, target)
    except OSError:
        return False


def agree(plan: Path, target: str, lines: list[str]) -> None:
    path = agreement_file(plan, target)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as stream:
        stream.write(fingerprint(lines, target) + "\n")
