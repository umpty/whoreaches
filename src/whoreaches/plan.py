"""The plan file: who the users are, what they own, and what each role may do with it."""

import datetime
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final
from urllib.parse import quote, urlsplit

from whoreaches.clean import clean
from whoreaches.errors import UsageError

LARGEST_PLAN: Final = 1024 * 1024
MOST_RATE: Final = 5.0
LEVELS: Final = ("none", "own", "team", "all")
type Rules = tuple[tuple[str, str], ...]
DECIDE: Final = "decide"
WRITES: Final = ("POST", "PUT", "PATCH", "DELETE")
METHODS: Final = ("GET", *WRITES)
NAME: Final = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,31}")
ENV: Final = re.compile(r"[A-Z_][A-Z0-9_]{0,63}")
PLACEHOLDER: Final = re.compile(r"\{([A-Za-z_][A-Za-z0-9_.:-]*)\}")
PATH: Final = re.compile(r"/[^\s#]*")
HEADER_NAME: Final = re.compile(r"[A-Za-z][A-Za-z0-9-]{0,63}")
FORBIDDEN_HEADERS: Final = {
    "host",
    "content-length",
    "transfer-encoding",
    "connection",
    "upgrade",
    "expect",
    "te",
    "content-type",
    "user-agent",
    "from",
}
MARKS: Final = ("marker", "phone", "email")
USERINFO: Final = re.compile(r"(://)[^/\s@]*@")
MOST_USERS: Final = 40
MOST_OPS: Final = 300
MOST_SHOWN: Final = 6
OK: Final = range(200, 300)
MOST_DEPTH: Final = 32
SHORTEST_TOKEN: Final = 8


@dataclass(frozen=True, slots=True)
class Agreement:
    host: str
    by: str
    until: datetime.date


@dataclass(frozen=True, slots=True)
class Target:
    scheme: str
    host: str
    port: int
    prefix: str

    @property
    def authority(self) -> str:
        shown = f"[{self.host}]" if ":" in self.host else self.host
        default = 443 if self.scheme == "https" else 80
        return shown if self.port == default else f"{shown}:{self.port}"

    @property
    def text(self) -> str:
        return f"{self.scheme}://{self.authority}{self.prefix}"


@dataclass(frozen=True, slots=True)
class User:
    name: str
    role: str
    team: str | None
    header: str | None
    value: str | None

    @property
    def is_anonymous(self) -> bool:
        return self.header is None


@dataclass(frozen=True, slots=True)
class Request:
    method: str
    path: str
    headers: tuple[tuple[str, str], ...] = ()
    json: object = None
    has_json: bool = False
    body: str | None = None

    @property
    def text(self) -> str:
        return f"{self.method} {self.path}"

    @property
    def is_write(self) -> bool:
        return self.method in WRITES


@dataclass(frozen=True, slots=True)
class Seed:
    name: str
    make: Request
    save: tuple[tuple[str, str], ...]
    remove: Request | None
    remove_as: str | None
    owners: tuple[str, ...] | None
    status: tuple[int, ...] = (201,)
    kept: str | None = None


@dataclass(frozen=True, slots=True)
class Op:
    request: Request
    uses: str | None
    rules: Rules
    look: Request | None
    wait: float
    line: int
    declared: str | None = None
    pending: bool = False
    makes_nothing: bool = False
    existing: str | None = None
    unmarked: str | None = None
    watch: bool = False
    mine: bool = False

    @property
    def text(self) -> str:
        return self.request.text

    @property
    def is_decided(self) -> bool:
        return not self.pending

    @property
    def open_by_plan(self) -> bool:
        return all(level == "all" for _, level in self.rules)

    def level(self, role: str) -> str:
        return dict(self.rules)[role]


@dataclass(frozen=True, slots=True)
class Public:
    field: str
    reason: str
    request: str | None


@dataclass(frozen=True, slots=True)
class Known:
    request: str
    reason: str


@dataclass(frozen=True, slots=True)
class Accept:
    finding: str
    reason: str
    until: datetime.date


@dataclass(frozen=True, slots=True)
class Limits:
    rate: float
    timeout: float
    wait: float


@dataclass(frozen=True, slots=True)
class Plan:
    target: Target | None
    users: tuple[User, ...]
    seeds: tuple[Seed, ...]
    ops: tuple[Op, ...]
    public: tuple[Public, ...]
    accept: tuple[Accept, ...]
    known: tuple[Known, ...]
    agreement: Agreement | None
    limits: Limits
    contact: str | None
    ca: str | None
    environment: tuple[str, ...] = field(default=())

    @property
    def roles(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(user.role for user in self.users))

    def user(self, name: str) -> User:
        return next(user for user in self.users if user.name == name)

    def seed(self, name: str) -> Seed:
        return next(seed for seed in self.seeds if seed.name == name)


def where(*parts: str) -> str:
    return ".".join(parts)


class Table:
    """A table of the file, of which every key has to be taken, so that a misspelling is refused."""

    def __init__(self, data: object, name: str) -> None:
        if not isinstance(data, dict):
            raise UsageError(f"{name} has to be a table")
        self.data: dict[str, object] = data
        self.name = name
        self.taken: set[str] = set()

    def raw(self, key: str) -> object:
        self.taken.add(key)
        return self.data.get(key)

    def wrong(self, key: str) -> UsageError:
        return UsageError(f"{self.name}.{key} has the wrong kind of value")

    def text(self, key: str) -> str | None:
        value = self.raw(key)
        if value is not None and not isinstance(value, str):
            raise self.wrong(key)
        return value

    def need_text(self, key: str) -> str:
        value = self.text(key)
        if value is None:
            raise UsageError(f"{self.name} has no {key}")
        return value

    def flag(self, key: str) -> bool:
        value = self.raw(key)
        if value is not None and not isinstance(value, bool):
            raise self.wrong(key)
        return bool(value)

    def date(self, key: str) -> datetime.date:
        value = self.raw(key)
        if not isinstance(value, datetime.date) or isinstance(value, datetime.datetime):
            raise UsageError(f"{self.name} needs {key}, as a date like 2027-03-31")
        return value

    def table(self, key: str) -> dict[str, object] | None:
        value = self.raw(key)
        if value is None:
            return None
        if not isinstance(value, dict):
            raise self.wrong(key)
        return value

    def items(self, key: str) -> list[object]:
        value = self.raw(key)
        if value is None:
            return []
        if not isinstance(value, list):
            raise self.wrong(key)
        return value

    def number(self, key: str, low: float, high: float, default: float) -> float:
        value = self.raw(key)
        if value is None:
            return default
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise self.wrong(key)
        if not low <= value <= high:
            raise UsageError(f"{self.name}.{key} has to be from {low:g} to {high:g}")
        return float(value)

    def done(self) -> None:
        for key in self.data:
            if key not in self.taken:
                raise UsageError(f"{self.name} has the key {clean(str(key))}, which is not known")


def names_in(text: str) -> list[str]:
    return PLACEHOLDER.findall(text)


def depth(value: object) -> int:
    """How deep tables and lists are nested. No recursion, so that nothing can run out of it."""
    deepest = 0
    stack = [(value, 1)]
    while stack:
        item, level = stack.pop()
        if isinstance(item, dict | list):
            deepest = max(deepest, level)
            stack.extend(
                (inner, level + 1) for inner in (item.values() if isinstance(item, dict) else item)
            )
    return deepest


def walk_strings(value: object) -> list[str]:
    found: list[str] = []
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            found.append(item)
        elif isinstance(item, list):
            stack.extend(item)
        elif isinstance(item, dict):
            stack.extend(item.values())
    return found


def find_decide(value: object, name: str) -> list[str]:
    """Every place in the plan where somebody still has to decide. No recursion."""
    found: list[str] = []
    stack = [(value, name)]
    while stack:
        item, place = stack.pop()
        if item == DECIDE:
            found.append(place)
        elif isinstance(item, dict):
            stack.extend((inner, f"{place}.{key}") for key, inner in reversed(list(item.items())))
        elif isinstance(item, list):
            stack.extend((inner, f"{place}[{n}]") for n, inner in reversed(list(enumerate(item))))
    return found


def hide_user(text: str) -> str:
    """The text without the password of an address in it, and written out safely."""
    return clean(USERINFO.sub(r"\1***@", text))


def parse_target(text: str) -> Target:
    try:
        parts = urlsplit(text)
        port = parts.port
        host = parts.hostname
    except ValueError:
        raise UsageError(f"{hide_user(text)} is not an address") from None
    if port == 0:
        raise UsageError("the port of the target is 0, which is no port")
    if parts.scheme not in {"http", "https"} or not host:
        raise UsageError("the target has to start with http:// or https:// and name a host")
    if parts.username or parts.password:
        raise UsageError("the target may not hold a user or a password")
    if parts.query or parts.fragment or "\\" in text or re.search(r"\s", text):
        raise UsageError("the target is a host, with a port and a path at most")
    prefix = parts.path.rstrip("/")
    if prefix and (not PATH.fullmatch(prefix) or "//" in prefix or "%" in prefix):
        raise UsageError("the path of the target is not usable")
    return Target(parts.scheme, host, port or (443 if parts.scheme == "https" else 80), prefix)


def check_text(value: str, name: str, known: set[str] | None, environment: set[str]) -> None:
    for placeholder in names_in(value):
        if placeholder.startswith("env:"):
            if not ENV.fullmatch(placeholder[4:]):
                raise UsageError(f"{name} names an environment variable that cannot be")
            environment.add(placeholder[4:])
        elif known is not None and placeholder not in known:
            raise UsageError(f"{name} uses {{{clean(placeholder)}}}, which is not known here")


def parse_request(
    data: Table, text: str, name: str, known: set[str] | None, environment: set[str]
) -> Request:
    method, _, path = text.partition(" ")
    if method not in METHODS or not path or not PATH.fullmatch(path) or path.startswith("//"):
        raise UsageError(
            f"{name} is not a method and a path: GET, POST, PUT, PATCH or DELETE, then a path "
            "that starts with /"
        )
    check_text(path, name, known, environment)
    headers = parse_headers(data.table("headers"), name, known, environment)
    has_json = "json" in data.data
    payload = data.raw("json")
    if depth(payload) > MOST_DEPTH:
        raise UsageError(f"{name} has json that is nested more than {MOST_DEPTH} levels")
    body = data.text("body")
    if has_json and body is not None:
        raise UsageError(f"{name} has both json and body")
    for string in walk_strings(payload) + ([body] if body else []):
        check_text(string, name, known, environment)
    return Request(method, path, headers, payload, has_json, body)


def parse_headers(
    data: dict[str, object] | None, name: str, known: set[str] | None, environment: set[str]
) -> tuple[tuple[str, str], ...]:
    found: list[tuple[str, str]] = []
    for key, value in (data or {}).items():
        if not HEADER_NAME.fullmatch(key) or key.lower() in FORBIDDEN_HEADERS:
            raise UsageError(f"{name}.headers has the name {clean(key)}, which is not allowed")
        if not isinstance(value, str) or re.search(r"[\x00-\x1f\x7f]", value):
            raise UsageError(f"{name}.headers.{clean(key)} is not one line of text")
        check_text(value, f"{name}.headers.{key}", known, environment)
        found.append((key, value))
    return tuple(found)


def parse_user(name: str, data: Table, environment: set[str]) -> User:
    role = data.need_text("role")
    if not NAME.fullmatch(role):
        raise UsageError(f"{data.name}.role is not a name")
    team = data.text("team")
    if team is not None and not NAME.fullmatch(team):
        raise UsageError(f"{data.name}.team is not a name")
    anonymous = data.flag("anonymous")
    header = data.text("header")
    value = data.text("value")
    data.done()
    if anonymous:
        if header is not None or value is not None:
            raise UsageError(f"{data.name} is anonymous and has a header")
        return User(name, role, team, None, None)
    if header is None or value is None:
        raise UsageError(f"{data.name} needs header and value, or anonymous = true")
    if not HEADER_NAME.fullmatch(header) or header.lower() in FORBIDDEN_HEADERS:
        raise UsageError(f"{data.name}.header is not allowed")
    if "{env:" not in value or re.search(r"[\x00-\x1f\x7f]", value):
        raise UsageError(
            f"{data.name}.value has to take the secret from the environment, as {{env:NAME}}"
        )
    check_text(value, f"{data.name}.value", set(), environment)
    return User(name, role, team, header, value)


def parse_saves(data: dict[str, object] | None, name: str) -> tuple[tuple[str, str], ...]:
    found: list[tuple[str, str]] = []
    for key, value in (data or {}).items():
        if not NAME.fullmatch(key) or key in MARKS or key in {"user", "change"}:
            raise UsageError(f"{name}.save has the name {clean(key)}, which cannot be used")
        if not isinstance(value, str) or not value:
            raise UsageError(f"{name}.save.{clean(key)} has to be a place in the answer")
        found.append((key, value))
    return tuple(found)


def parse_seed(data: Table, taken: set[str], environment: set[str]) -> Seed:
    name = data.need_text("name")
    if not NAME.fullmatch(name) or name in taken:
        raise UsageError(f"{data.name}.name is not a name, or used twice")
    label = f"seed {name}"
    base = {*MARKS, "user"}
    make = parse_request(data, data.need_text("request"), label, base, environment)
    save = parse_saves(data.table("save"), label)
    saved = {key for key, _ in save}
    remove_text = data.text("remove")
    kept = data.text("kept")
    if remove_text is None:
        raise UsageError(f"{label} has no remove, so what it makes could never be removed")
    remove = None
    if remove_text == "none":
        if not kept or not kept.strip():
            raise UsageError(f"{label} has remove = none, and needs kept, with the reason")
    else:
        remove = Request(*pair(remove_text, f"{label}.remove", WRITES, base | saved, environment))
        if "?" in remove.path:
            raise UsageError(
                f"{label}.remove takes an address without a query, so that what is read before "
                "the removal is the same as what is removed"
            )
        if not made_address(remove.path, make.path, saved):
            raise UsageError(
                f"{label}.remove names no record that the run made: its address has to begin "
                f"with {make.path} and then hold a value that the seed saves, such as {{id}}"
            )
    owners = owners_of(data.raw("as"), label)
    remove_as = data.text("remove_as")
    status = statuses(data.raw("status"), label)
    data.done()
    if make.method == "GET":
        raise UsageError(f"{label} has to make something, with POST, PUT or PATCH")
    return Seed(name, make, save, remove, remove_as, owners, status, kept)


def statuses(value: object, label: str) -> tuple[int, ...]:
    if value is None:
        return (201,)
    found = value if isinstance(value, list) else [value]
    numbers = tuple(one for one in found if isinstance(one, int) and one in OK)
    if not found or len(numbers) != len(found):
        raise UsageError(f"{label}.status is a status from 200 to 299, or a list of them")
    return numbers


def made_address(path: str, seed_path: str, saved: set[str]) -> bool:
    """Whether an address, in the end, holds the id of a record that the seed makes.

    It has to begin with the address of the seed and then hold a saved value, as
    /orders/{id} and /orders/{id}/comments do for a seed that posts to /orders.
    """
    mine = path.split("?", 1)[0]
    base = seed_path.split("?", 1)[0].rstrip("/")
    if not mine.startswith(f"{base}/"):
        return False
    first = mine[len(base) + 1 :].split("/", 1)[0]
    found = PLACEHOLDER.match(first)
    return found is not None and (found.group(1) in saved or found.group(1) in MARKS)


def names_made(path: str, seed: Seed, saved: set[str], label: str) -> None:
    """A request that changes or removes has to name a record that the run made itself."""
    if not made_address(path, seed.make.path, saved):
        raise UsageError(
            f"{label} names no record that the run made: its address has to begin with the "
            f"address of the seed ({seed.make.path}) and then hold a value that the seed saves, "
            'such as {id}. Say existing = "the reason" in the operation when it is meant'
        )


def pair(
    text: str,
    label: str,
    methods: tuple[str, ...],
    known: set[str] | None,
    environment: set[str],
) -> tuple[str, str]:
    method, _, path = text.partition(" ")
    if method not in methods or not PATH.fullmatch(path) or path.startswith("//"):
        raise UsageError(f"{label} is not a method and a path")
    check_text(path, label, known, environment)
    return method, path


def owners_of(owners: object, label: str) -> tuple[str, ...] | None:
    if owners is None:
        return None
    if not isinstance(owners, list) or not all(isinstance(owner, str) for owner in owners):
        raise UsageError(f"{label}.as is a list of user names")
    return tuple(str(owner) for owner in owners)


def rules_of(data: dict[str, object] | None, roles: tuple[str, ...], name: str) -> Rules:
    if data is None:
        raise UsageError(f"{name} needs rules, one for every role")
    for role in roles:
        if role not in data:
            raise UsageError(f"{name}.rules has no rule for {role}, which is a role of the users")
    for role, level in data.items():
        if role not in roles:
            raise UsageError(f"{name}.rules names {clean(role)}, which no user has")
        if level not in {*LEVELS, DECIDE}:
            raise UsageError(
                f"{name}.rules.{role} has to be none, own, team or all, or decide until it is known"
            )
    return tuple((role, str(data[role])) for role in roles)


@dataclass(frozen=True, slots=True)
class Context:
    """What the parser of an operation needs to know about the rest of the plan."""

    roles: tuple[str, ...]
    seeds: Mapping[str, Seed]
    wait: float
    environment: set[str]


def parse_op(data: Table, context: Context, line: int) -> Op:
    text = data.need_text("request")
    name = f"operation {clean(text)}"
    pending = bool(find_decide(data.data, name))
    rules = rules_of(data.table("rules"), context.roles, name)
    uses = data.text("uses")
    seed = context.seeds.get(uses or "")
    if uses not in {None, DECIDE} and seed is None:
        raise UsageError(f"{name} uses {clean(str(uses))}, which is not a seed")
    known: set[str] | None = set()
    if seed is not None:
        known = {*MARKS, "user", *(key for key, _ in seed.save)}
    elif uses == DECIDE:
        known = None
    writes = text.partition(" ")[0] in WRITES
    request = parse_request(
        data,
        text,
        name,
        known if known is None or not writes else {*known, "change"},
        context.environment,
    )
    look_text = data.text("look")
    look = None
    if look_text is not None and look_text != DECIDE:
        found = known if known is None else {*known, "change"}
        look = Request(*pair(look_text, f"{name}.look", ("GET",), found, context.environment))
    waits = data.number("wait", 0, 60, context.wait)
    declared = data.text("declared")
    makes_nothing = data.flag("makes_nothing")
    existing = data.text("existing")
    unmarked = data.text("unmarked")
    watch = data.flag("watch")
    data.done()
    if watch and (uses is not None or request.is_write):
        raise UsageError(f"{name} is watched, so it has to be a read without uses")
    if seed is not None and not pending and existing is None:
        saved = {key for key, _ in seed.save}
        if request.is_write:
            names_made(request.path, seed, saved, name)
        if look is not None:
            names_made(look.path, seed, saved, f"{name}.look")
    if request.is_write and uses is None:
        raise UsageError(f"{name} writes, and has to say which seed it uses")
    if request.is_write and look is None and look_text != DECIDE:
        raise UsageError(f"{name} writes, and has to say how the owner looks at it afterwards")
    return Op(
        request,
        uses,
        rules,
        look,
        waits,
        line,
        declared,
        pending,
        makes_nothing,
        existing,
        unmarked,
        watch,
        seed is not None
        and existing is None
        and made_address(request.path, seed.make.path, {key for key, _ in seed.save}),
    )


def parse_public(data: Table) -> Public:
    field_text = data.need_text("field")
    reason = data.need_text("reason")
    request = data.text("request")
    data.done()
    if not reason.strip():
        raise UsageError(f"{data.name} needs a reason")
    return Public(field_text, reason, request)


def parse_known(data: Table) -> Known:
    request = data.need_text("request")
    reason = data.need_text("reason")
    data.done()
    if not reason.strip():
        raise UsageError(f"{data.name} needs a reason")
    return Known(request, reason)


def parse_accept(data: Table) -> Accept:
    finding = data.need_text("finding")
    reason = data.need_text("reason")
    until = data.date("until")
    data.done()
    if not reason.strip():
        raise UsageError(f"{data.name} needs a reason")
    return Accept(finding, reason, until)


def parse_agreement(data: dict[str, object] | None, today: datetime.date) -> Agreement | None:
    if data is None:
        return None
    table = Table(data, "agreement")
    host = table.need_text("host")
    by = table.need_text("by")
    until = table.date("until")
    table.done()
    if not by.strip():
        raise UsageError("agreement.by has to say who agreed")
    if until > today + datetime.timedelta(days=366):
        raise UsageError("agreement.until is more than a year ahead")
    return Agreement(host.lower(), by, until)


def parse_users(data: dict[str, object] | None, environment: set[str]) -> tuple[User, ...]:
    if not data:
        raise UsageError("the plan needs users, as [user.name]")
    if len(data) > MOST_USERS:
        raise UsageError(f"the plan has more than {MOST_USERS} users")
    users = []
    for name, value in data.items():
        if not NAME.fullmatch(name):
            raise UsageError(f"the user {clean(name)} has a name that is not usable")
        users.append(parse_user(name, Table(value, f"user.{name}"), environment))
    return tuple(users)


def op_lines(text: str) -> list[int]:
    """The line of `request` in every [[op]] of the file, for reports that point at a file."""
    lines: list[int] = []
    inside = False
    for number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if stripped == "[[op]]":
            inside = True
            lines.append(number)
        elif stripped.startswith("[") and stripped != "[[op]]":
            inside = False
        elif inside and re.match(r"request\s*=", stripped):
            lines[-1] = number
            inside = False
    return lines


def load(path: Path, today: datetime.date) -> Plan:
    """The plan. A seed or a user in which something is still to be decided stops it."""
    try:
        with path.open("rb") as stream:
            raw = stream.read(LARGEST_PLAN + 1)
    except OSError as error:
        raise UsageError(f"{clean(str(path))} cannot be read: {error.strerror}") from None
    if len(raw) > LARGEST_PLAN:
        raise UsageError(f"{clean(str(path))} is larger than 1 MiB")
    try:
        text = raw.decode()
        data = tomllib.loads(text)
    except (UnicodeError, tomllib.TOMLDecodeError) as error:
        raise UsageError(
            f"{clean(str(path))} is not a valid TOML file: {clean(str(error))}"
        ) from None
    except RecursionError:
        raise UsageError(f"{clean(str(path))} is nested too deeply") from None
    return parse(data, today, op_lines(text))


def parse(data: dict[str, object], today: datetime.date, lines: list[int] | None = None) -> Plan:
    undecided = find_decide({"seed": data.get("seed"), "user": data.get("user")}, "plan")
    if undecided:
        shown = ", ".join(clean(place) for place in undecided[:MOST_SHOWN])
        more = f" and {len(undecided) - MOST_SHOWN} more" if len(undecided) > MOST_SHOWN else ""
        raise UsageError(f"the plan still has to decide: {shown}{more}")
    top = Table(data, "the plan")
    environment: set[str] = set()
    target_text = top.text("target")
    target = parse_target(target_text) if target_text else None
    contact = top.text("contact")
    if contact is not None and (not contact.strip() or re.search(r"[\x00-\x1f\x7f]", contact)):
        raise UsageError("contact is not one line of text")
    ca = top.text("ca")
    rate = top.number("rate", 0.1, MOST_RATE, MOST_RATE)
    timeout = top.number("timeout", 1, 60, 10)
    wait = top.number("wait", 0, 60, 5)
    agreement = parse_agreement(top.table("agreement"), today)
    users = parse_users(top.table("user"), environment)
    roles = tuple(dict.fromkeys(user.role for user in users))
    seeds: dict[str, Seed] = {}
    for number, item in enumerate(top.items("seed"), start=1):
        seed = parse_seed(Table(item, f"seed {number}"), set(seeds), environment)
        seeds[seed.name] = seed
    context = Context(roles, seeds, wait, environment)
    ops: list[Op] = []
    for number, item in enumerate(top.items("op"), start=1):
        line = lines[number - 1] if lines and number <= len(lines) else 1
        ops.append(parse_op(Table(item, f"op {number}"), context, line))
    if len(ops) > MOST_OPS:
        raise UsageError(f"the plan has more than {MOST_OPS} operations")
    texts = [op.text for op in ops]
    if len(set(texts)) != len(texts):
        raise UsageError("an operation is in the plan twice")
    public = tuple(parse_public(Table(item, "public")) for item in top.items("public"))
    accept = tuple(parse_accept(Table(item, "accept")) for item in top.items("accept"))
    known = tuple(parse_known(Table(item, "known")) for item in top.items("known"))
    top.done()
    if not ops:
        raise UsageError("the plan has no operations")
    plan = Plan(
        target,
        users,
        tuple(seeds.values()),
        tuple(ops),
        public,
        accept,
        known,
        agreement,
        Limits(rate, timeout, wait),
        contact,
        ca,
        tuple(sorted(environment)),
    )
    check_references(plan)
    return plan


def check_references(plan: Plan) -> None:
    names = {user.name for user in plan.users}
    for seed in plan.seeds:
        for owner in [*(seed.owners or ()), *([seed.remove_as] if seed.remove_as else [])]:
            if owner not in names or plan.user(owner).is_anonymous:
                raise UsageError(f"seed {seed.name} names {clean(owner)}, who cannot own a record")
    for role in plan.roles:
        members = [user for user in plan.users if user.role == role]
        if any(user.is_anonymous for user in members) and len(members) > 1:
            raise UsageError(f"the role {role} mixes anonymous and signed in users")


def fill(
    text: str, values: Mapping[str, str], environment: Mapping[str, str], *, escape: bool
) -> str:
    """Puts values in a template. In a path and a query they are escaped."""

    def take(found: re.Match[str]) -> str:
        name = found.group(1)
        value = environment[name[4:]] if name.startswith("env:") else values[name]
        return quote(value, safe="") if escape else value

    return PLACEHOLDER.sub(take, text)


def normal(path: str) -> str:
    """The shape of a path in the plan, as the OpenAPI file writes it, without the names."""
    return PLACEHOLDER.sub("{}", path.split("?", 1)[0])
