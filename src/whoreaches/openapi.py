"""Reads the operations of an OpenAPI file, and writes a plan in which nothing is decided."""

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Final

lazy import yaml

from whoreaches.clean import clean
from whoreaches.errors import UsageError
from whoreaches.plan import DECIDE, NAME, PLACEHOLDER, normal

LARGEST_SPEC: Final = 5 * 1024 * 1024
HTTP_METHODS: Final = ("get", "post", "put", "patch", "delete")


@dataclass(frozen=True, slots=True)
class Operation:
    method: str
    path: str
    declared: str

    @property
    def text(self) -> str:
        return f"{self.method} {self.path}"

    @property
    def has_parameter(self) -> bool:
        return bool(PLACEHOLDER.search(self.path))


def load(path: Path) -> object:
    try:
        with path.open("rb") as stream:
            raw = stream.read(LARGEST_SPEC + 1)
    except OSError as error:
        raise UsageError(f"{clean(str(path))} cannot be read: {error.strerror}") from None
    if len(raw) > LARGEST_SPEC:
        raise UsageError(f"{clean(str(path))} is larger than 5 MiB")
    try:
        return json.loads(raw) if raw.lstrip()[:1] in {b"{", b"["} else yaml.safe_load(raw)
    except ValueError, yaml.YAMLError, RecursionError:
        raise UsageError(f"{clean(str(path))} is not a JSON or YAML file") from None


def declared(requirements: object) -> str:
    """What the file says about signing in. `{}` in the list means that it is optional."""
    if not isinstance(requirements, list) or not requirements:
        return "none"
    if any(item == {} for item in requirements):
        return "optional"
    return "required"


def operations(spec: object) -> list[Operation]:
    if not isinstance(spec, dict) or not isinstance(spec.get("paths"), dict):
        raise UsageError("the file has no paths: it is not an OpenAPI file")
    top = spec.get("security")
    found: list[Operation] = []
    for path, item in spec["paths"].items():
        if not isinstance(item, dict) or not isinstance(path, str) or not path.startswith("/"):
            continue
        for method in HTTP_METHODS:
            body = item.get(method)
            if isinstance(body, dict):
                found.append(Operation(method.upper(), path, declared(body.get("security", top))))
    return sorted(found, key=lambda one: (one.path, HTTP_METHODS.index(one.method.lower())))


def without_rule(spec: object, covered: list[str]) -> list[str]:
    """Operations of the file that the plan does not mention, and the other way round."""
    known = {normal(text.partition(" ")[2]) + " " + text.partition(" ")[0] for text in covered}
    return [
        one.text for one in operations(spec) if normal(one.path) + " " + one.method not in known
    ]


def quoted(text: str) -> str:
    return json.dumps(text)


def seed_name(path: str) -> str:
    name = re.sub(r"[^a-z0-9]+", "-", path.rstrip("/").rsplit("/", 1)[-1].lower()).strip("-")
    return name if NAME.fullmatch(name) else "record"


def write(spec: object, roles: list[str], target: str) -> str:
    found = operations(spec)
    lines = [f"target = {quoted(target)}", ""]
    for role in roles:
        names = [role] if role == "guest" else [f"{role}-a", f"{role}-b"]
        for name in names:
            lines += [f"[user.{name}]", f"role = {quoted(role)}"]
            if role == "guest":
                lines.append("anonymous = true")
            else:
                variable = re.sub(r"[^A-Z0-9]+", "_", name.upper()) + "_TOKEN"
                lines += ['header = "Authorization"', f'value = "Bearer {{env:{variable}}}"']
            lines.append("")
    seeds: dict[str, str] = {}
    for one in found:
        if one.method == "POST" and not one.has_parameter:
            seeds.setdefault(seed_name(one.path), one.path)
    for name, path in seeds.items():
        lines += [
            "[[seed]]",
            f"name = {quoted(name)}",
            f"request = {quoted('POST ' + path)}",
            f"json = {quoted(DECIDE)}",
            f'save = {{ id = "{DECIDE}" }}',
            f'remove = "{DECIDE}"',
            "",
        ]
    rules = ", ".join(f"{quoted(role)} = {quoted(DECIDE)}" for role in roles)
    for one in found:
        lines += ["[[op]]", f"request = {quoted(one.text)}"]
        if one.has_parameter:
            lines.append(f"uses = {quoted(DECIDE)}")
        if one.method != "GET":
            lines += [f"look = {quoted(DECIDE)}", f"json = {quoted(DECIDE)}"]
        lines += [f"declared = {quoted(one.declared)}", f"rules = {{ {rules} }}", ""]
    return "\n".join(lines)
