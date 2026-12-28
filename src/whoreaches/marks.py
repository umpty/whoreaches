"""Markers that are planted in the data of every user, and the search for them in answers."""

import base64
import json
import re
import secrets
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Final
from urllib.parse import unquote

ALPHABET: Final = "abcdefghijklmnopqrstuvwxyz234567"
TOKEN_LENGTH: Final = 12
PHONE_PREFIX: Final = "990"
MOST_HITS: Final = 40
SHORT_KEY: Final = re.compile(r"[A-Za-z_]{1,32}[0-9]{0,2}")
INDEX: Final = re.compile(r"\[\d+\]")
SHORTEST: Final = 11
KINDS: Final = ("text", "base64", "digits")
EMAIL_DOMAIN: Final = "whoreaches.invalid"
NAMES: Final = ("marker", "phone", "email")


@dataclass(frozen=True, slots=True)
class Mark:
    """What one record of one user holds, in three forms that fields can ask for."""

    owner: str
    seed: str
    token: str
    digits: str

    @property
    def phone(self) -> str:
        return f"+{self.digits}"

    @property
    def email(self) -> str:
        return f"{self.token}@{EMAIL_DOMAIN}"

    def values(self) -> dict[str, str]:
        return {"marker": self.token, "phone": self.phone, "email": self.email}


def make(owner: str, seed: str, pick: Callable[[int], int] = secrets.randbelow) -> Mark:
    token = "".join(ALPHABET[pick(len(ALPHABET))] for _ in range(TOKEN_LENGTH))
    digits = PHONE_PREFIX + "".join(str(pick(10)) for _ in range(9))
    return Mark(owner, seed, token, digits)


def base64_forms(token: str) -> list[str]:
    """The token inside base64, whichever way it falls on the groups of three bytes."""
    data = token.encode()
    forms: list[str] = []
    for shift, lead in enumerate((0, 2, 3)):
        for encode in (base64.b64encode, base64.urlsafe_b64encode):
            text = encode(b"\0" * shift + data).decode().rstrip("=")
            forms.append(text[lead:-2])
    return list(dict.fromkeys(forms))


@dataclass(frozen=True, slots=True)
class Hit:
    mark: Mark
    where: str
    kind: str

    @property
    def normal(self) -> str:
        return normal_path(self.where)


def normal_path(where: str) -> str:
    return INDEX.sub("[]", where)


def key_text(key: str) -> str:
    return key if SHORT_KEY.fullmatch(key) else "{key}"


def walk(value: object) -> Iterator[tuple[str, str, bool]]:
    """Every text of a JSON document, where it stands, and whether it is a key. No recursion."""
    stack: list[tuple[str, object]] = [("", value)]
    while stack:
        place, item = stack.pop()
        if isinstance(item, dict):
            for key, inner in reversed(list(item.items())):
                step = f"{place}.{key_text(str(key))}" if place else key_text(str(key))
                yield step, str(key), True
                stack.append((step, inner))
        elif isinstance(item, list):
            stack.extend(
                (f"{place}[{number}]", item[number]) for number in range(len(item) - 1, -1, -1)
            )
        elif isinstance(item, str):
            yield place or "body", item, False
        elif isinstance(item, int | float) and not isinstance(item, bool):
            yield place or "body", str(item), False


class Finder:
    """Looks for the markers of all records in the headers and the body of an answer."""

    def __init__(self, marks: list[Mark] | None = None) -> None:
        self.marks: list[Mark] = []
        self.patterns: dict[str, re.Pattern[str]] | None = None
        self.owners: dict[str, dict[str, Mark]] = {}
        self.rank: dict[int, int] = {}
        for mark in marks or []:
            self.add(mark)

    def add(self, mark: Mark) -> None:
        self.marks.append(mark)
        self.patterns = None

    def build(self) -> dict[str, re.Pattern[str]]:
        """One pattern for each form, so that a text is read once however many markers there are."""
        found: dict[str, dict[str, Mark]] = {"text": {}, "base64": {}, "digits": {}}
        for mark in self.marks:
            found["text"][mark.token] = mark
            found["digits"][mark.digits] = mark
            for form in base64_forms(mark.token):
                found["base64"][form] = mark
        self.owners = found
        self.rank = {id(mark): number for number, mark in enumerate(self.marks)}
        self.patterns = {
            kind: re.compile("|".join(re.escape(text) for text in texts))
            for kind, texts in found.items()
            if texts
        }
        return self.patterns

    def look(self, text: str) -> list[tuple[Mark, str]]:
        if len(text) < SHORTEST or not self.marks:
            return []
        patterns = self.patterns or self.build()
        best: dict[int, tuple[Mark, str]] = {}
        for variant in [text, unquote(text)] if "%" in text else [text]:
            for kind, haystack in (
                ("text", variant.casefold()),
                ("base64", variant),
                ("digits", only_digits(variant) if len(variant) >= len(PHONE_PREFIX) + 9 else ""),
            ):
                pattern = patterns.get(kind)
                if pattern is None or not haystack:
                    continue
                for found in pattern.finditer(haystack):
                    mark = self.owners[kind][found.group()]
                    index = id(mark)
                    if index not in best or KINDS.index(kind) < KINDS.index(best[index][1]):
                        best[index] = (mark, kind)
        if not best:
            return []
        return sorted(best.values(), key=lambda item: self.rank[id(item[0])])

    def scan(self, headers: list[tuple[str, str]], body: bytes) -> list[Hit]:
        hits: list[Hit] = []
        for name, value in headers:
            for mark, kind in self.look(value):
                hits.append(Hit(mark, f"header {key_text(name.replace('-', '_'))}", kind))
        text = body.decode("utf-8", errors="replace")
        document: object = None
        parsed = False
        if text[:1] in {"{", "[", '"'}:
            try:
                document = json.loads(text)
                parsed = True
            except ValueError, RecursionError:
                parsed = False
        if parsed:
            for place, leaf, is_key in walk(document):
                for mark, kind in self.look(leaf):
                    hits.append(Hit(mark, f"{place} (key)" if is_key else place, kind))
        else:
            for mark, kind in self.look(text):
                hits.append(Hit(mark, "body", kind))
        unique = list(dict.fromkeys(hits))
        kept: list[Hit] = []
        count: dict[int, int] = {}
        for hit in unique:
            count[id(hit.mark)] = count.get(id(hit.mark), 0) + 1
            if count[id(hit.mark)] <= MOST_HITS:
                kept.append(hit)
        return kept


def only_digits(text: str) -> str:
    return re.sub(r"\D", "", text)
