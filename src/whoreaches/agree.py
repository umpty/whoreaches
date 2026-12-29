"""The list of everything a run may send that changes something, and the user's agreement to it."""

import hashlib
import json
import os
from pathlib import Path

from whoreaches.clean import clean
from whoreaches.plan import Plan, Request
from whoreaches.records import state_file

SEPARATOR = "\n"


def content(request: Request) -> str:
    """What a request carries, as it stands in the plan, secrets still as placeholders."""
    parts = [f"{name}: {value}" for name, value in request.headers]
    if request.has_json:
        parts.append(json.dumps(request.json, sort_keys=True, separators=(",", ":")))
    if request.body is not None:
        parts.append(request.body)
    return " | ".join(parts)


def with_content(request: Request) -> str:
    carried = content(request)
    return f"{clean(request.text)} carrying {clean(carried)}" if carried else clean(request.text)


def writes_list(plan: Plan) -> list[str]:
    """Every request that writes: method, address, content, the users that send it, and what it
    is expected to touch. What the seeds make comes first."""
    users = ", ".join(clean(user.name) for user in plan.users)
    lines: list[str] = []
    for seed in plan.seeds:
        names = seed.owners or tuple(u.name for u in plan.users if not u.is_anonymous)
        owners = ", ".join(clean(name) for name in names)
        what = (
            "makes a record of this run"
            if seed.status == (201,)
            else "makes a record, or overwrites one that was there and removes it later"
        )
        lines.append(f"{with_content(seed.make)} as {owners}: {what} (seed {clean(seed.name)})")
        if seed.remove is not None:
            who = clean(seed.remove_as) if seed.remove_as else "its owner"
            lines.append(
                f"{with_content(seed.remove)} as {who}: removes what the seed made "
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
        lines.append(f"{with_content(op.request)} as {users}: {touch}")
    return lines


def details(plan: Plan) -> list[str]:
    """What else decides what the writes do, for the fingerprint."""
    found = [
        f"{seed.name} {seed.save} {seed.status} {seed.kept} {seed.owners} {seed.remove_as}"
        for seed in plan.seeds
    ]
    found += [
        f"{op.text} {op.uses} {op.look} {op.existing} {op.makes_nothing}"
        for op in plan.ops
        if op.request.is_write and op.is_decided
    ]
    return found


def fingerprint(plan: Plan, target: str) -> str:
    text = SEPARATOR.join([target, *writes_list(plan), *details(plan)])
    return hashlib.sha256(text.encode()).hexdigest()


def agreement_file(plan: Path, target: str) -> Path:
    return state_file(plan, target).with_suffix(".agreed")


def agreed(plan_file: Path, target: str, plan: Plan) -> bool:
    try:
        return agreement_file(plan_file, target).read_text().strip() == fingerprint(plan, target)
    except OSError:
        return False


def agree(plan_file: Path, target: str, plan: Plan) -> None:
    path = agreement_file(plan_file, target)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as stream:
        stream.write(fingerprint(plan, target) + "\n")


def write_file(path: Path, plan: Plan) -> None:
    """The list as a file for a repository: a person makes it, a pipeline only compares."""
    path.write_text("".join(f"{line}\n" for line in writes_list(plan)))


def same_as_file(path: Path, plan: Plan) -> list[str]:
    """The lines that differ from the agreed file. Empty when the list is the agreed one."""
    try:
        wanted = path.read_text().splitlines()
    except OSError:
        return [f"the agreed list {clean(str(path))} cannot be read"]
    now = writes_list(plan)
    return [f"- {line}" for line in wanted if line not in now] + [
        f"+ {line}" for line in now if line not in wanted
    ]
