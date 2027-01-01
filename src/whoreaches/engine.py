"""Plants the markers, asks as every user, and judges the answers by the data in them."""

import datetime
import json
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Final
from urllib.parse import parse_qsl, unquote

from whoreaches import marks
from whoreaches import plan as plans
from whoreaches.about import About
from whoreaches.clean import clean
from whoreaches.errors import Interrupted, StopError
from whoreaches.marks import Finder, Hit
from whoreaches.plan import PATH, Op, Plan, Request, Seed, User, fill, walk_strings
from whoreaches.records import Journal, Record
from whoreaches.results import (
    LEVEL_ORDER,
    REFUSED,
    UNAUTHORIZED,
    Ask,
    Cell,
    Finding,
    Result,
    allowed,
    extract,
    has_content,
    level_of,
    succeeded,
)
from whoreaches.wire import Answer, Client, Sent
from whoreaches.writes import Writes

LONGEST_PATH: Final = 2000
POLL: Final = 0.5
JSON_TYPE: Final = ("content-type", "application/json")
FORM_TYPE: Final = ("content-type", "application/x-www-form-urlencoded")
ALREADY_GONE: Final = 404
NOT_AGREED: Final = (
    "nothing was made, because the writes are not agreed to, "
    "and without records there is nothing to look for"
)
SAFE_KEY: Final = re.compile(r"[A-Za-z_]{1,32}[0-9]{0,2}")
MOST_CHANGES: Final = 20
STRANGER: Final = User("nobody", "nobody", None, None, None)


@dataclass(frozen=True, slots=True)
class Seen:
    status: int | None
    leaves: dict[str, int]
    shown: dict[str, str]


@dataclass(frozen=True, slots=True)
class Settings:
    changes: bool
    today: Callable[[], datetime.date]
    sleep: Callable[[float], None] = time.sleep
    audit: Callable[[str], None] | None = None
    agreed: bool = True


def named_by(seed: Seed) -> tuple[str, str]:
    """The saved value that the removal address names the record with, and the field of the
    answer that it was saved from. A marker in the address needs no field."""
    places = dict(seed.save)
    for name in reversed(list(plans.names_in(seed.remove.path if seed.remove else ""))):
        if name in places:
            return name, places[name].rsplit(".", 1)[-1]
    return "", "id"


def marked_places(request: Request) -> list[tuple[str | int, ...]]:
    """The places in what a seed sends that hold a marker: keys and list positions."""
    found: list[tuple[str | int, ...]] = []

    def walk(value: object, place: tuple[str | int, ...]) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                walk(item, (*place, key))
        elif isinstance(value, list):
            for index, item in enumerate(value):
                walk(item, (*place, index))
        elif isinstance(value, str) and set(plans.names_in(value)) & set(plans.MARKS):
            found.append(place)

    walk(request.json if request.has_json else dict(parse_qsl(request.body or "")), ())
    return found


def value_at(value: object, place: tuple[str | int, ...]) -> object:
    for step in place:
        if isinstance(step, str) and isinstance(value, dict):
            value = value.get(step)
        elif isinstance(step, int) and isinstance(value, list) and step < len(value):
            value = value[step]
        else:
            return None
    return value


def without_others(value: object, field: str, own: str | None) -> object:
    """The same value without the objects in it that carry another id."""
    if isinstance(value, dict):
        if field in value and str(value[field]) != own:
            return None
        return {key: without_others(item, field, own) for key, item in value.items()}
    if isinstance(value, list):
        return [without_others(item, field, own) for item in value]
    return value


class Engine:
    def __init__(
        self,
        plan: Plan,
        client: Client,
        environment: Mapping[str, str],
        journal: Journal,
        settings: Settings,
    ) -> None:
        self.plan = plan
        self.client = client
        self.environment = environment
        self.journal = journal
        self.settings = settings
        self.finder = Finder()
        self.result = Result()
        self.records: dict[tuple[str, str], Record] = {}
        self.proved: set[str] = set()
        self.tried: set[tuple[str, str]] = set()
        self.saw: set[tuple[int, str]] = set()
        self.reasons: dict[tuple[str, str], str] = {}
        self.fresh: list[Record] = []
        self.echoed: dict[tuple[str, str, str], set[str]] = {}
        self.echo_text: dict[tuple[str, str, str], int] = {}
        self.echo_body: dict[tuple[str, str, str], str] = {}
        self.statuses: dict[tuple[int, str], set[int]] = {}
        self.answered_ok: dict[int, bool] = {}
        self.mine: set[str] = set()
        self.hopeless: set[int] = set()
        self.first: dict[tuple[str, str], Seen] | None = None
        self.unwatched: str | None = None
        self.volatile: dict[tuple[str, str], set[str]] = {}
        self.changes: dict[int, marks.Mark] = {}

    def run(self) -> Result:
        writes = Writes(self)
        self.first = self.watching()
        self.unwatched = self.nothing_watched()
        if self.settings.agreed:
            self.plant()
        if (
            self.plan.seeds
            and self.settings.agreed
            and self.client.count
            and not self.client.answered
        ):
            raise StopError(f"{self.client.target.text} did not answer")
        for number, op in enumerate(self.plan.ops):
            try:
                self.one(writes, number, op)
            except Interrupted, StopError:
                self.every_role(number, "the run was stopped here")
                raise
        self.judge_credentials()
        self.judge_vacuous()
        self.result.requests = self.client.count
        return self.result

    def one(self, writes: Writes, number: int, op: Op) -> None:
        if not op.is_decided:
            self.skip(number, "the plan still has to decide")
        elif op.open_by_plan:
            self.result.open.append(number)
            self.every_role_ok(number)
        elif op.unmarked is not None:
            self.result.unmarked.append(number)
            self.every_role_ok(number)
        elif not self.settings.agreed:
            self.skip(number, NOT_AGREED)
        elif op.request.is_write and not self.settings.changes:
            self.skip(number, "it changes data, and --changes was not given")
        elif op.request.is_write:
            if self.unwatched is not None:
                self.every_role(number, self.unwatched)
            writes.run(number, op)
        else:
            self.read(number, op)

    def skip(self, number: int, reason: str) -> None:
        self.result.skipped[number] = reason
        self.every_role(number, reason)

    def every_role_ok(self, number: int) -> None:
        for role in self.plan.roles:
            self.result.cell(number, role)

    def every_role(self, number: int, reason: str) -> None:
        for role in self.plan.roles:
            self.result.cell(number, role).note("untested", reason)

    def users(self) -> list[User]:
        return list(self.plan.users)

    def signed_in(self) -> list[User]:
        return [user for user in self.plan.users if not user.is_anonymous]

    def values(self, owner: User | None, record: Record | None) -> dict[str, str]:
        found = dict(record.saved) if record else {}
        if record is not None:
            found |= record.mark.values()
        if owner is not None:
            found["user"] = owner.name
        return found

    def build(self, request: Request, user: User, values: Mapping[str, str]) -> Sent:
        try:
            return self.assemble(request, user, values)
        except KeyError as error:
            raise StopError(
                f"{request.text} uses {{{error.args[0]}}}, which has no value here"
            ) from None

    def assemble(self, request: Request, user: User, values: Mapping[str, str]) -> Sent:
        path = self.client.target.prefix + fill(request.path, values, self.environment, escape=True)
        if len(path) > LONGEST_PATH or not PATH.fullmatch(path) or path.startswith("//"):
            raise StopError(f"a request path is not usable: {clean(path[:80])}")
        headers = [
            (name, fill(value, values, self.environment, escape=False))
            for name, value in request.headers
        ]
        if user.header and user.value:
            headers.append((user.header, fill(user.value, {}, self.environment, escape=False)))
        body: bytes | None = None
        if request.has_json:
            body = json.dumps(self.fill_json(request.json, values)).encode()
            headers.append(JSON_TYPE)
        elif request.body is not None:
            body = fill(request.body, values, self.environment, escape=True).encode()
            headers.append(FORM_TYPE)
        return Sent(request.method, path, tuple(headers), body)

    def fill_json(self, value: object, values: Mapping[str, str]) -> object:
        if isinstance(value, str):
            return fill(value, values, self.environment, escape=False)
        if isinstance(value, list):
            return [self.fill_json(item, values) for item in value]
        if isinstance(value, dict):
            return {key: self.fill_json(item, values) for key, item in value.items()}
        return value

    def send(
        self,
        user: User,
        request: Request,
        values: Mapping[str, str],
        check: str,
        *,
        about: About | None = None,
    ) -> Answer:
        sent = self.build(request, user, values)
        self.guard(sent, check, about or About())
        answer = self.client.send(sent)
        shown = answer.status if answer.status is not None else (answer.fault or "no answer")
        if self.settings.audit is not None:
            self.settings.audit(f"{check} {user.name} {sent.method} {sent.path} {shown}")
        return answer

    def guard(self, sent: Sent, check: str, about: About) -> None:
        """The last place before a request goes out. A request that changes or removes something
        is only sent when its address, in the end, holds the id of a record that this run made
        under the address of its seed, whatever the plan said."""
        if sent.method == "GET" or about.existing:
            return
        if sent.method == "POST" and check.startswith("make "):
            return
        path = unquote(sent.path.split("?", 1)[0].removeprefix(self.client.target.prefix))
        if self.names_mine(path, about.seed):
            return
        raise StopError(
            f"{sent.method} {clean(path)} is refused: its address names no record that this "
            "run made, and a request that changes or removes only goes to those"
        )

    def names_mine(self, path: str, seed: Seed | None) -> bool:
        base = seed.make.path.split("?", 1)[0].rstrip("/") if seed else ""
        if not seed:
            return bool(set(path.split("/")) & self.mine)
        if "{" in base:
            try:
                base = fill(base, {}, self.environment, escape=False)
            except KeyError:
                return False
        if not path.startswith(f"{base}/"):
            return False
        first = path[len(base) + 1 :].split("/", 1)[0]
        return any(
            first == value or (first.startswith(value) and first[len(value)] in ".:")
            for value in self.mine
        )

    def plant(self) -> None:
        for seed in self.plan.seeds:
            owners = (
                [self.plan.user(name) for name in seed.owners] if seed.owners else self.signed_in()
            )
            for owner in owners:
                record = self.make(seed, owner)
                if isinstance(record, Record):
                    self.records[(seed.name, owner.name)] = record
                else:
                    self.reasons[(seed.name, owner.name)] = record

    def make(self, seed: Seed, owner: User) -> Record | str:
        """A record of the owner with new markers, or the reason why there is none."""
        mark = marks.make(owner.name, seed.name)
        record = Record(
            seed.name,
            owner.name,
            {},
            mark,
            pending=True,
            target=self.client.target.text,
            remove=seed.remove.text if seed.remove else "",
        )
        self.mine.add(mark.token)
        self.finder.add(mark)
        self.journal.add(record)
        answer = self.send(owner, seed.make, self.values(owner, record), f"make {seed.name}")
        label = f"{seed.name} of {owner.name}"
        if answer.status is None and not answer.sent:
            self.journal.forget(record)
            return f"{owner.name} could not make a {seed.name}: {answer.fault}"
        if answer.status is None:
            self.result.left_behind.append(
                f"{label}: no answer, so it may have been made. Its marker is {mark.token}"
            )
            return f"{owner.name} could not make a {seed.name}: {answer.fault}"
        if not succeeded(answer.status):
            self.journal.forget(record)
            return f"{owner.name} could not make a {seed.name}: {answer.status}"
        if answer.status not in seed.status:
            return self.unexpected(seed, owner, record, answer.status or 0)
        try:
            document: object = json.loads(answer.body)
        except ValueError, RecursionError:
            document = None
        missing = [name for name, place in seed.save if self.keep(record, name, place, document)]
        record.pending = False
        self.mine.update(record.saved.values())
        if seed.remove is None:
            self.journal.forget(record)
            self.result.kept.append(
                f"{seed.name} of {owner.name}: {seed.kept}. Its marker is {mark.token}"
            )
        else:
            self.journal.write()
        if missing:
            return self.unusable(seed, owner, record, missing)
        return record

    def unexpected(self, seed: Seed, owner: User, record: Record, status: int) -> str:
        """An answer that is not the one of a new record. It may be a record that was there."""
        wanted = " or ".join(str(one) for one in seed.status)
        self.result.left_behind.append(
            f"{seed.name} of {owner.name}: the answer was {status} and not {wanted}, so it may "
            f"be a record that was there already, and it is not removed. Say status = {status} "
            f"in the seed when that is right. Its marker is {record.mark.token}"
        )
        return f"{owner.name}: the answer to making a {seed.name} was {status}, not {wanted}"

    @staticmethod
    def keep(record: Record, name: str, place: str, document: object) -> bool:
        """Saves a value of the answer. True when the answer has no usable value there."""
        value = extract(document, place)
        if value is not None:
            record.saved[name] = value
        return value is None

    def unusable(self, seed: Seed, owner: User, record: Record, missing: list[str]) -> str:
        """A record whose answer lacks a value. It is removed when the removal can do without it."""
        label = f"{seed.name} of {owner.name}"
        needs = set(plans.names_in(seed.remove.path)) if seed.remove else set(missing)
        reason = (
            f"{owner.name} made a {seed.name}, and the answer has no usable {', '.join(missing)}"
        )
        if needs & set(missing) or seed.remove is None:
            record.pending = True
            self.journal.write()
            self.result.left_behind.append(
                f"{label}: the answer has no usable {', '.join(missing)}, so it cannot be "
                f"removed. Its marker is {record.mark.token}"
            )
        else:
            self.drop(record)
        return reason

    def drop(self, record: Record) -> None:
        """Removes a record of this run. It goes only when the very address that is about to be
        removed, read a moment before as the same user, holds that record with our mark on it.
        Whatever cannot be shown that way stays, and is named."""
        seed = self.plan.seed(record.seed)
        label = f"{record.seed} of {record.owner}"
        if record.pending or seed.remove is None:
            return
        marker = f"Its marker is {record.mark.token}"
        elsewhere = self.made_elsewhere(record, seed)
        if elsewhere:
            self.result.left_behind.append(f"{label}: not removed, {elsewhere}. {marker}")
            return
        found = self.sight(record, seed, None if record.gone else "ours")
        if record.gone and found != "ours":
            if found == "gone":
                self.result.already_gone.append(label)
            self.journal.forget(record)
            return
        if found != "ours":
            why = {
                "gone": "there is nothing at the address that would be removed",
                "other": "the address that would be removed does not show a record with our mark",
                None: "the address that would be removed cannot be read",
            }[found]
            self.result.left_behind.append(f"{label}: not removed, {why}. {marker}")
            return
        user = self.plan.user(seed.remove_as or record.owner)
        try:
            answer = self.send(
                user,
                seed.remove,
                self.values(self.plan.user(record.owner), record),
                f"remove {record.seed}",
                about=About(seed=seed),
            )
        except StopError as error:
            self.result.left_behind.append(f"{label}: {error}")
            return
        status = answer.status
        if not (succeeded(status) or status == ALREADY_GONE):
            self.result.left_behind.append(
                f"{label}: removing it was answered with {answer.fault or status}"
            )
        else:
            self.settle_removal(record, label, status or 0)

    def made_elsewhere(self, record: Record, seed: Seed) -> str | None:
        if record.target != self.client.target.text:
            return "it was made at another address or system than this one"
        if seed.remove is None or record.remove != seed.remove.text:
            return "the plan removes it with another request than when it was made"
        return None

    def settle_removal(self, record: Record, label: str, status: int) -> None:
        after = self.sight(record, self.plan.seed(record.seed), "gone")
        marker = f"Its marker is {record.mark.token}"
        if after in {"gone", "other"}:
            self.journal.forget(record)
        elif after == "ours":
            self.result.left_behind.append(
                f"{label}: removing it was answered with {status}, and it is still there. {marker}"
            )
        else:
            self.result.left_behind.append(
                f"{label}: removing it was answered with {status}, and it is not known whether "
                f"it is gone, because its address cannot be read. {marker}"
            )

    def sight(self, record: Record, seed: Seed, want: str | None) -> str | None:
        """What the removal address of a record holds: ours, gone, other, or unreadable.

        When an answer is not the wanted one it is asked again until the wait of the plan is
        over, because a new record may take a moment to show.
        """
        started = time.monotonic()
        while True:
            found = self.sight_once(record, seed)
            if want is None or found in {want, None}:
                return found
            if want == "gone" and found == "other":
                return found
            if time.monotonic() - started >= self.plan.limits.wait:
                return found
            self.settings.sleep(POLL)

    def sight_once(self, record: Record, seed: Seed) -> str | None:
        if seed.remove is None:
            return None
        answer = self.send(
            self.plan.user(seed.remove_as or record.owner),
            Request("GET", seed.remove.path),
            self.values(self.plan.user(record.owner), record),
            f"read {record.seed}",
        )
        if answer.status in {404, 410}:
            return "gone"
        if not (answer.is_complete and succeeded(answer.status)) or answer.limited:
            return None
        return "ours" if self.holds(record, seed, answer.body) else "other"

    def holds(self, record: Record, seed: Seed, body: bytes) -> bool:
        """Whether an answer is the record itself with our mark on it: the object that carries
        the saved id in the field it was saved from, with the mark in a field where the seed
        put it. Our mark anywhere else in the answer proves nothing about the record."""
        try:
            document: object = json.loads(body)
        except ValueError, RecursionError:
            return False
        name, field = named_by(seed)
        if isinstance(document, dict) and field not in document and len(document) == 1:
            document = next(iter(document.values()))
        if not isinstance(document, dict):
            return False
        value = record.saved.get(name)
        if value is not None and str(document.get(field)) != value:
            return False
        own = {record.mark}
        if record.key in self.changes:
            own.add(self.changes[record.key])
        rest = {key: without_others(item, field, value) for key, item in document.items()}
        put = [value_at(rest, place) for place in marked_places(seed.make)]
        text = json.dumps(put, ensure_ascii=False).encode()
        return any(hit.mark in own for hit in self.finder.scan([], text))

    def clean_up(self) -> None:
        for record in [*self.fresh, *self.records.values()]:
            if self.journal.has(record):
                self.drop(record)
        self.fresh.clear()
        self.compare()

    def watched_ops(self) -> list[Op]:
        return [op for op in self.plan.ops if op.watch and op.is_decided]

    def writes_planned(self) -> bool:
        if not self.settings.agreed:
            return False
        writes = any(op.request.is_write and op.is_decided for op in self.plan.ops)
        return bool(self.plan.seeds) or (self.settings.changes and writes)

    def watching(self) -> dict[tuple[str, str], Seen] | None:
        """What every user can read of the data that exists, before the writing part."""
        if not self.writes_planned():
            return None
        found: dict[tuple[str, str], Seen] = {}
        for op in self.watched_ops():
            for user in self.plan.users:
                key = (op.text, user.name)
                ask = (user, op.request, self.values(user, None), f"watch {op.text}")
                earlier = self.seen(self.send(*ask))
                found[key] = self.seen(self.send(*ask))
                self.settle_volatile(key, earlier, found[key])
        return found

    def settle_volatile(self, key: tuple[str, str], one: Seen, two: Seen) -> None:
        """What differs between two reads before anything is written changes by itself."""
        text, name = key
        if one.status != two.status:
            self.volatile[key] = {"(answer)"}
            self.result.volatile.append(f"{text} as {name}: the answer changes by itself")
            return
        keys = [
            k
            for k in dict.fromkeys([*one.leaves, *two.leaves])
            if one.leaves.get(k) != two.leaves.get(k)
        ]
        if keys:
            self.volatile[key] = set(keys)
            places = dict.fromkeys(two.shown.get(k) or one.shown.get(k, "(body)") for k in keys)
            self.result.volatile += [
                f"{text} as {name}: {place} changes by itself" for place in places
            ]

    def nothing_watched(self) -> str | None:
        """Why a write cannot be called fine: no read shows whether existing data changed."""
        if not self.writes_planned():
            return None
        if not self.watched_ops():
            return (
                "nothing watches existing data (watch = true on a read), "
                "so a change there would not be noticed"
            )
        if not any(one.status and succeeded(one.status) for one in (self.first or {}).values()):
            return "no watched read was answered, so a change of existing data would not be seen"
        return None

    def seen(self, answer: Answer) -> Seen:
        if not answer.is_complete or answer.limited:
            return Seen(None, {}, {})
        try:
            document: object = json.loads(answer.body)
        except ValueError, RecursionError:
            return Seen(answer.status, {"(body)": hash(answer.body)}, {"(body)": "(body)"})
        found = Seen(answer.status, {}, {})
        self.flatten(document, ("", ""), found)
        return found

    def own(self, value: object) -> bool:
        text = json.dumps(value, ensure_ascii=True).encode()
        return bool(self.finder.scan([], text))

    def deeper(self, value: object) -> bool:
        """Whether a list inside holds a smaller object with a marker of this run."""
        if isinstance(value, dict):
            return any(self.deeper(item) for item in value.values())
        if isinstance(value, list):
            return any(
                (isinstance(item, dict | list) and self.own(item)) or self.deeper(item)
                for item in value
            )
        return False

    def flatten(self, value: object, where: tuple[str, str], found: Seen) -> None:
        """Leaves by a key that holds the id of a record, never its place in a list. A record
        of this run is left out as the smallest object that holds a marker, nothing above it."""
        key, shown = where
        if isinstance(value, dict):
            for name, item in value.items():
                label = name if SAFE_KEY.fullmatch(name) else "{key}"
                self.flatten(item, (f"{key}.{name}", f"{shown}.{label}" if shown else label), found)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, dict | list) and self.own(item) and not self.deeper(item):
                    continue
                identity = item.get("id") if isinstance(item, dict) else None
                if isinstance(identity, str | int) and not isinstance(identity, bool):
                    self.flatten(item, (f"{key}[id:{identity}]", f"{shown}[*]"), found)
                else:
                    found.leaves[f"{key}[h:{hash(json.dumps(item, sort_keys=True))}]"] = 0
                    found.shown[f"{key}[h:{hash(json.dumps(item, sort_keys=True))}]"] = (
                        f"{shown}[*]"
                    )
        else:
            found.leaves[key or "(body)"] = hash(json.dumps(value))
            found.shown[key or "(body)"] = shown or "(body)"

    def compare(self) -> None:
        """Names every difference in what the users can read, outside the records of this run.
        All of them are counted, and what is not shown is told as a number."""
        first, self.first = self.first, None
        if first is None:
            return
        entries: list[tuple[str, int]] = []
        for (text, name), before in first.items():
            op = next(one for one in self.plan.ops if one.text == text)
            user = self.plan.user(name)
            after = self.seen(self.send(user, op.request, self.values(user, None), f"watch {text}"))
            quiet = self.volatile.get((text, name), set())
            if "(answer)" in quiet:
                continue
            if before.status != after.status:
                said = f"the answer was {before.status} and is now {after.status}"
                entries.append((f"{text} as {name}: {said}", 1))
                continue
            counts: dict[str, int] = {}
            for k in dict.fromkeys([*before.leaves, *after.leaves]):
                if k in quiet or before.leaves.get(k) == after.leaves.get(k):
                    continue
                what = (
                    "appeared"
                    if k not in before.leaves
                    else "disappeared"
                    if k not in after.leaves
                    else "changed"
                )
                place = (after.shown.get(k) or before.shown.get(k, "(body)")) + " " + what
                counts[place] = counts.get(place, 0) + 1
            entries += [
                (f"{text} as {name}: {place}" + (f" ({n} times)" if n > 1 else ""), n)
                for place, n in counts.items()
            ]
        self.result.changed += [line for line, _ in entries[:MOST_CHANGES]]
        rest = sum(n for _, n in entries[MOST_CHANGES:])
        if rest:
            self.result.changed.append(f"and {rest} more differences")

    def owners_for(self, uses: str | None) -> list[User]:
        if uses is None:
            owned = {owner for (_, owner) in self.records}
            return [user for user in self.plan.users if user.name in owned]
        return [user for user in self.plan.users if (uses, user.name) in self.records]

    def gaps(self, number: int, uses: str | None) -> None:
        """A record that could not be made means that its owner was not tested."""
        for (seed, _), reason in self.reasons.items():
            if uses is None or seed == uses:
                self.every_role(number, reason)

    def prove(self, ask: Ask, request: Request | None = None) -> None:
        """A user is proved by data that a request without credentials does not get."""
        user = ask.reader
        request = request or ask.op.request
        key = (user.name, request.text)
        if user.is_anonymous or user.name in self.proved or key in self.tried:
            return
        self.tried.add(key)
        answer = self.send(STRANGER, request, self.values(ask.owner, ask.record), "prove")
        if not answer.is_complete or answer.limited:
            return
        echo = self.echoes(ask) if request is ask.op.request else set()
        found = self.finder.scan(answer.headers, answer.body)
        if not [hit for hit in found if not self.is_echo(ask, hit, echo, answer)]:
            self.proved.add(user.name)

    def echoes(self, ask: Ask) -> set[str]:
        """Where an answer repeats what was asked, found with a marker that nobody owns."""
        request = ask.op.request
        texts = [request.path, *walk_strings(request.json), request.body or ""]
        record = ask.record
        saved_marker = record is not None and any(
            record.mark.token in value.casefold() for value in record.saved.values()
        )
        if not saved_marker and not any(
            f"{{{name}}}" in text for text in texts for name in marks.NAMES
        ):
            return set()
        key = (ask.op.text, ask.reader.name, ask.owner.name if ask.owner else "")
        if key not in self.echoed:
            fake = marks.make("nobody", "echo")
            values = self.values(ask.owner, record)
            if record is not None:
                swap = re.compile(re.escape(record.mark.token), re.IGNORECASE)
                values = {name: swap.sub(fake.token, value) for name, value in values.items()}
            answer = self.send(ask.reader, request, values | fake.values(), "echo")
            found = Finder([fake]).scan(answer.headers, answer.body) if answer.is_complete else []
            self.echoed[key] = {hit.normal for hit in found}
            control = answer.body.decode("utf-8", "replace").casefold()
            self.echo_text[key] = control.count(fake.token)
            self.echo_body[key] = control.replace(fake.token, "")
        return self.echoed[key]

    def see(self, ask: Ask) -> tuple[Answer, list[Hit]]:
        values = self.values(ask.owner, ask.record)
        answer = self.send(ask.reader, ask.op.request, values, f"read {ask.op.text}")
        hits = self.finder.scan(answer.headers, answer.body) if answer.is_complete else []
        return answer, hits

    def baseline(self, number: int, op: Op, owner: User, record: Record | None) -> str | None:
        """Waits until somebody who may see the marker sees it. None when it was seen."""
        readers = [user for user in self.plan.users if allowed(op.level(user.role), user, owner)]
        readers.sort(key=lambda user: user.name != owner.name)
        if not readers:
            return (
                f"no role may see the data of {owner.name} here, so nothing shows that "
                "its marker would be seen"
            )
        started = time.monotonic()
        last = "no answer"
        while True:
            for reader in readers:
                ask = Ask(number, op, reader, owner, record)
                echo = self.echoes(ask)
                answer, hits = self.see(ask)
                seen = [
                    h
                    for h in hits
                    if self.is_of(h, owner, record) and not self.is_echo(ask, h, echo, answer)
                ]
                if succeeded(answer.status) and seen:
                    self.prove(ask)
                    return None
                last = str(answer.fault or answer.status)
            if time.monotonic() - started >= op.wait:
                return (
                    f"{', '.join(user.name for user in readers)} did not see the marker of "
                    f"{owner.name} ({last}), so a leak could not be seen. When the answers of "
                    f"this operation hold none of the data of the seed, say unmarked = "
                    '"the reason" in it; otherwise it needs a read that shows the record'
                )
            self.settings.sleep(POLL)

    @staticmethod
    def is_of(hit: Hit, owner: User, record: Record | None) -> bool:
        if record is not None:
            return hit.mark is record.mark
        return hit.mark.owner == owner.name

    def read(self, number: int, op: Op) -> None:
        owners = self.owners_for(op.uses)
        if not owners:
            self.skip(number, "no record was made that this operation can show")
            return
        self.gaps(number, op.uses)
        if op.uses is None:
            self.read_all(number, op, owners)
            return
        for owner in owners:
            record = self.records[(op.uses, owner.name)]
            proof = self.baseline(number, op, owner, record)
            if proof is not None:
                self.every_role(number, proof)
                continue
            for readers in (self.users(), self.users()[::-1]):
                for reader in readers:
                    self.judge(Ask(number, op, reader, owner, record))

    def read_all(self, number: int, op: Op, owners: list[User]) -> None:
        failed = [text for owner in owners if (text := self.baseline(number, op, owner, None))]
        if len(failed) == len(owners):
            self.hopeless.add(number)
        for readers in (self.users(), self.users()[::-1]):
            for reader in readers:
                self.judge(Ask(number, op, reader))
        decided = self.refused_roles(number, op) if failed else set()
        decided |= {role for role in self.plan.roles if op.level(role) == "all"}
        for text in failed:
            for role in self.plan.roles:
                if role not in decided:
                    self.result.cell(number, role).note("untested", text)
        self.nobody_saw(number, op)

    def refused_roles(self, number: int, op: Op) -> set[str]:
        """Roles that may get nothing, and were refused where a role that may was answered.

        That needs no marker: a refusal is the answer, and the other role shows that the
        address works. A 404 does not count, because it may be no address at all.
        """
        if not self.answered_ok.get(number):
            return set()
        return {
            role
            for role in self.plan.roles
            if op.level(role) == "none"
            and all(
                self.statuses.get((number, user.name), {0}) <= {401, 403}
                for user in self.plan.users
                if user.role == role
            )
        }

    def nobody_saw(self, number: int, op: Op) -> None:
        """A role whose users made data and none of them saw any of it has not been tested."""
        for role in self.plan.roles:
            members = [user for user in self.plan.users if user.role == role]
            if op.level(role) == "all":
                continue
            could = [user for user in members if self.may_see_data(op, user)]
            if could and (number, role) not in self.saw:
                self.result.cell(number, role).note(
                    "untested", f"{role}: no user of this role saw anything it may see here"
                )

    def may_see_data(self, op: Op, user: User) -> bool:
        """Whether a marker exists that the plan lets this user see in this operation."""
        return any(allowed(op.level(user.role), user, owner) for owner in self.owners_for(op.uses))

    def judge(self, ask: Ask) -> None:
        echo = self.echoes(ask)
        answer, hits = self.see(ask)
        cell = self.result.cell(ask.number, ask.reader.role)
        name = ask.reader.name
        if not answer.is_complete:
            cell.note("untested", f"{name}: {answer.fault}")
        elif answer.limited:
            cell.note("untested", f"{name}: the server limited the rate")
        else:
            self.statuses.setdefault((ask.number, name), set()).add(answer.status or 0)
            if succeeded(answer.status) and ask.level != "none":
                self.answered_ok[ask.number] = True
            self.judge_answer(ask, answer, hits, echo)

    def judge_answer(self, ask: Ask, answer: Answer, hits: list[Hit], echo: set[str]) -> None:
        cell = self.result.cell(ask.number, ask.reader.role)
        status = answer.status or 0
        seen: set[str] = set()
        leaked = False
        for hit in hits:
            holder = self.plan.user(hit.mark.owner)
            if self.is_echo(ask, hit, echo, answer):
                continue
            seen.add(holder.name)
            if allowed(ask.level, ask.reader, holder):
                if succeeded(status) and not self.is_public(ask.op, hit):
                    self.prove(ask)
                continue
            if self.is_public(ask.op, hit):
                self.result.public.append((ask.op.text, hit.normal, holder.name))
                continue
            self.found(ask, holder, hit, status)
            leaked = True
        if any(allowed(ask.level, ask.reader, self.plan.user(name)) for name in seen):
            self.saw.add((ask.number, ask.reader.role))
        if not leaked:
            self.refusal(ask, status, seen, cell)
            self.silent(ask, answer, seen, echo, cell)

    def is_echo(self, ask: Ask, hit: Hit, echo: set[str], answer: Answer) -> bool:
        """Only the marker that is in the question can be the question coming back.

        In plain text it is the question only as often as it comes back in the control answer.
        """
        if hit.normal not in echo or ask.record is None or hit.mark is not ask.record.mark:
            return False
        if hit.normal != "body":
            return True
        key = (ask.op.text, ask.reader.name, ask.owner.name if ask.owner else "")
        text = answer.body.decode("utf-8", "replace").casefold()
        return text.count(hit.mark.token) <= self.echo_text.get(key, 0)

    def silent(self, ask: Ask, answer: Answer, seen: set[str], echo: set[str], cell: Cell) -> None:
        """Content that nobody may get, and no marker in it, decides nothing by itself."""
        may = ask.should if ask.owner is not None else self.may_see_data(ask.op, ask.reader)
        key = (ask.op.text, ask.reader.name, ask.owner.name if ask.owner else "")
        control = self.echo_body.get(key)
        if seen or may or not succeeded(answer.status) or self.is_known(ask.op):
            return
        if not has_content(answer, echo, control, self.mark_tokens(ask)):
            return
        cell.note(
            "untested",
            f"{ask.reader.name}: answered {answer.status} with content and without a marker, "
            "so it is not known what it holds",
        )

    def mark_tokens(self, ask: Ask) -> list[str]:
        return [ask.record.mark.token] if ask.record is not None else []

    def refusal(self, ask: Ask, status: int, seen: set[str], cell: Cell) -> None:
        name = ask.reader.name
        own = ask.owner is None and self.may_see_data(ask.op, ask.reader)
        own = own and ask.number not in self.hopeless
        got = any(allowed(ask.level, ask.reader, self.plan.user(holder)) for holder in seen)
        if status == UNAUTHORIZED and not ask.reader.is_anonymous:
            cell.note("untested", f"{name}: the credentials were refused (401)")
        elif status in REFUSED and (ask.should or own):
            cell.note("less", f"{name} is refused where the plan allows it")
        elif succeeded(status) and own and not got:
            cell.note("less", f"{name} got none of the data that it may see in the list")
        elif (
            succeeded(status)
            and ask.owner is not None
            and ask.should
            and ask.owner.name not in seen
        ):
            cell.note("less", f"{name} gets an answer without the data of {ask.owner.name}")
        elif not (succeeded(status) or status in REFUSED):
            cell.note("untested", f"{name}: the answer was {status}, which decides nothing")

    def is_known(self, op: Op) -> bool:
        return any(item.request == op.text for item in self.plan.known)

    def is_public(self, op: Op, hit: Hit) -> bool:
        return any(
            marks.normal_path(item.field) == hit.normal and item.request in {None, op.text}
            for item in self.plan.public
        )

    def found(self, ask: Ask, holder: User, hit: Hit, status: int, request: str = "") -> None:
        reader = ask.reader
        shown = request or f"{ask.op.request.method} {self.shown_path(ask)}"
        self.record_finding(
            ask,
            Finding(
                "WR1",
                ask.op.text,
                ask.op.line,
                reader.name,
                reader.role,
                [],
                [],
                {},
                {},
                status,
                shown,
                hit.mark.token,
                level_of(reader, holder),
            ),
            holder,
            (hit.normal, hit.where, hit.kind),
        )

    def shown_path(self, ask: Ask) -> str:
        try:
            return fill(
                ask.op.request.path,
                self.values(ask.owner, ask.record),
                self.environment,
                escape=True,
            )
        except KeyError:
            return ask.op.request.path

    def record_finding(
        self, ask: Ask, finding: Finding, holder: User, where: tuple[str, str, str]
    ) -> None:
        known = next(
            (
                f
                for f in self.result.findings
                if (f.check, f.op, f.reader) == (finding.check, finding.op, finding.reader)
            ),
            None,
        )
        if known is None:
            self.result.findings.append(finding)
            known = finding
        known.add(holder.name, ask.owner.name if ask.owner else None, finding.level, where)
        cell = self.result.cell(ask.number, ask.reader.role)
        cell.note("leak")
        if LEVEL_ORDER.index(finding.level) > LEVEL_ORDER.index(cell.level or "none"):
            cell.level = finding.level

    def judge_vacuous(self) -> None:
        """A rule that nobody else's data could break has not been tested."""
        for number, op in enumerate(self.plan.ops):
            if number in self.result.skipped or not op.is_decided:
                continue
            owners = self.owners_for(op.uses)
            for role in self.plan.roles:
                level = op.level(role)
                members = [user for user in self.plan.users if user.role == role]
                if level in {"own", "team"} and not any(
                    not allowed(level, user, owner) for user in members for owner in owners
                ):
                    self.result.cell(number, role).note(
                        "untested", f"{role}: nobody else has data that could reach them"
                    )

    def judge_credentials(self) -> None:
        """A user whose credentials were never seen to work was perhaps tested as a guest."""
        for user in self.signed_in():
            if user.name in self.proved:
                continue
            for number in range(len(self.plan.ops)):
                cell = self.result.cell(number, user.role)
                if cell.state != "leak":
                    cell.note(
                        "untested",
                        f"{user.name}: nothing showed that the credentials are accepted: "
                        "they never got data that a request without credentials does not get",
                    )
