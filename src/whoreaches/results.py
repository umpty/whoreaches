"""What a run found, and the small rules that every judgement uses."""

import datetime
import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Final

from whoreaches.marks import normal_path, walk
from whoreaches.plan import OK, Accept, Op, User
from whoreaches.records import Record
from whoreaches.wire import Answer

MOST_PLACES: Final = 50
LEVEL_ORDER: Final = ("none", "own", "team", "all")
STATES: Final = ("ok", "less", "untested", "leak")
LONGEST_VALUE: Final = 200
SUCCESS: Final = OK
UNAUTHORIZED: Final = 401
REFUSED: Final = {UNAUTHORIZED, 403, 404}


def has_content(
    answer: Answer, echo: set[str], control: str | None = None, tokens: list[str] | None = None
) -> bool:
    """Whether an answer holds anything but nothing and the question coming back."""
    text = answer.body.decode("utf-8", errors="replace").strip()
    if text[:1] in {"{", "[", '"'}:
        try:
            document = json.loads(text)
        except ValueError, RecursionError:
            return plain_content(text, control, tokens)
        return any(
            not is_key and normal_path(place) not in echo and leaf.strip() not in {"", "0"}
            for place, leaf, is_key in walk(document)
        )
    return plain_content(text, control, tokens)


def plain_content(text: str, control: str | None, tokens: list[str] | None) -> bool:
    """Text is content unless it is the control answer once the markers are taken out."""
    if not text:
        return False
    if control is None:
        return True
    plain = text.casefold()
    for token in tokens or []:
        plain = plain.replace(token, "")
    return plain.strip() != control.strip()


def succeeded(status: int | None) -> bool:
    return status in SUCCESS


@dataclass(slots=True)
class Finding:
    """One way of reaching data, with every owner whose data came along."""

    check: str
    op: str
    line: int
    reader: str
    role: str
    owners: list[str]
    vias: list[str]
    places: dict[str, str]
    kinds: dict[str, str]
    status: int | None
    request: str
    marker: str
    level: str
    cut: bool = False

    @property
    def fingerprint(self) -> str:
        """The same on every run, and different when more places or owners are reached."""
        text = "|".join([self.check, self.op, self.reader, *sorted(self.places), "/"])
        text += "|".join(sorted(self.owners))
        return hashlib.sha256(text.encode()).hexdigest()[:12]

    @property
    def where(self) -> str:
        return next(iter(self.places.values()))

    @property
    def kind(self) -> str:
        return next(iter(self.kinds.values()))

    def add(self, owner: str, via: str | None, level: str, where: tuple[str, str, str]) -> None:
        normal, actual, kind = where
        if normal not in self.places:
            if len(self.places) < MOST_PLACES:
                self.places[normal] = actual
                self.kinds[normal] = kind
            else:
                self.cut = True
        if owner not in self.owners:
            self.owners.append(owner)
        if via is not None and via not in self.vias:
            self.vias.append(via)
        if LEVEL_ORDER.index(level) > LEVEL_ORDER.index(self.level):
            self.level = level


@dataclass(slots=True)
class Cell:
    state: str = "ok"
    level: str = ""
    reasons: list[str] = field(default_factory=list)
    less: list[str] = field(default_factory=list)

    def note(self, state: str, reason: str | None = None) -> None:
        if STATES.index(state) > STATES.index(self.state):
            self.state = state
        where = self.less if state == "less" else self.reasons
        if reason and reason not in where:
            where.append(reason)


@dataclass(slots=True)
class Result:
    cells: dict[tuple[int, str], Cell] = field(default_factory=dict)
    findings: list[Finding] = field(default_factory=list)
    public: list[tuple[str, str, str]] = field(default_factory=list)
    skipped: dict[int, str] = field(default_factory=dict)
    left_behind: list[str] = field(default_factory=list)
    already_gone: list[str] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)
    open: list[int] = field(default_factory=list)
    unmarked: list[int] = field(default_factory=list)
    existing: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    volatile: list[str] = field(default_factory=list)
    suspect: list[str] = field(default_factory=list)
    requests: int = 0
    unfinished: str | None = None

    def cell(self, op: int, role: str) -> Cell:
        return self.cells.setdefault((op, role), Cell())


def allowed(level: str, reader: User, owner: User) -> bool:
    if level == "own":
        return reader.name == owner.name
    if level == "team":
        return reader.team is not None and reader.team == owner.team
    return level == "all"


def level_of(reader: User, owner: User) -> str:
    if reader.name == owner.name:
        return "own"
    return "team" if reader.team is not None and reader.team == owner.team else "all"


def extract(document: object, place: str) -> str | None:
    """A text or a whole number at a place like `id`, `order.id` or `rows[0].id`."""
    current = document
    for name, index in re.findall(r"([^.\[\]]+)|\[(\d+)\]", place):
        if index:
            if not isinstance(current, list) or int(index) >= len(current):
                return None
            current = current[int(index)]
        else:
            if not isinstance(current, dict) or name not in current:
                return None
            current = current[name]
    if isinstance(current, bool) or not isinstance(current, str | int):
        return None
    text = str(current)
    if text in {".", ".."}:
        return None
    return text if text and len(text) <= LONGEST_VALUE and text.isprintable() else None


def split_accepted(
    findings: list[Finding], accept: tuple[Accept, ...], today: datetime.date
) -> tuple[list[Finding], list[tuple[Finding, Accept]], list[str]]:
    """Findings that count, findings that are accepted until a date, and what to tell about it."""
    kept: list[Finding] = []
    accepted: list[tuple[Finding, Accept]] = []
    notes: list[str] = []
    by_print = {item.finding: item for item in accept}
    used: set[str] = set()
    for finding in findings:
        item = by_print.get(finding.fingerprint)
        if item is None:
            kept.append(finding)
        elif today > item.until:
            kept.append(finding)
            notes.append(f"the acceptance of {finding.fingerprint} ended on {item.until}")
            used.add(item.finding)
        else:
            accepted.append((finding, item))
            used.add(item.finding)
    notes += [
        f"{item.finding} is accepted and was not found"
        for item in accept
        if item.finding not in used
    ]
    return kept, accepted, notes


@dataclass(frozen=True, slots=True, eq=False)
class Ask:
    """One request of one user, about the record of an owner when there is one."""

    number: int
    op: Op
    reader: User
    owner: User | None = None
    record: Record | None = None

    @property
    def level(self) -> str:
        return self.op.level(self.reader.role)

    @property
    def should(self) -> bool:
        return self.owner is not None and allowed(self.level, self.reader, self.owner)
