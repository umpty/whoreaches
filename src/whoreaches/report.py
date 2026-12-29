"""Turns the result into text for people, a JSON document or SARIF."""

import datetime
import json
from dataclasses import dataclass, field
from typing import Final

from whoreaches.clean import clean
from whoreaches.plan import Accept, Plan
from whoreaches.results import Cell, Finding, Result

CLEAN: Final = 0
LEAKS: Final = 1
WRONG_USAGE: Final = 2
UNFINISHED: Final = 3
NOT_TESTED: Final = 4
CHANGED: Final = 5
SCHEMA: Final = 1
LEVEL_SHOWN: Final = {"none": "-", "own": "own", "team": "team", "all": "all"}
RULES: Final = {
    "WR1": (
        "Data of another user in an answer",
        (
            "An answer to a user holds the marker that was planted in the data of another user, "
            "where the plan does not let this role see it. OWASP API1, API3 and API5, CWE-639."
        ),
    ),
    "WR2": (
        "A record of another user was changed",
        (
            "A request of a role that may not change a record of this user was followed by a "
            "change, which the owner sees afterwards. OWASP API1 and API5, CWE-285."
        ),
    ),
}


@dataclass(frozen=True, slots=True)
class Summary:
    plan: Plan
    result: Result
    kept: list[Finding]
    accepted: list[tuple[Finding, Accept]]
    notes: list[str]
    target: str
    started: datetime.datetime
    version: str
    changes: bool
    signal: int | None = None
    missing: list[str] = field(default_factory=list)


def exit_code(summary: Summary) -> int:
    if summary.signal is not None:
        return 128 + summary.signal
    result = summary.result
    if summary.kept:
        return LEAKS
    if result.changed or result.suspect:
        return CHANGED
    if result.unfinished or result.left_behind:
        return UNFINISHED
    if (
        any(cell.state == "untested" for cell in result.cells.values())
        or result.skipped
        or summary.missing
    ):
        return NOT_TESTED
    return CLEAN


def cell_text(cell: Cell, plan_level: str) -> str:
    if cell.state == "leak":
        return f"{cell.level.upper()}!"
    if cell.state == "untested":
        return "?"
    if cell.state == "less":
        return "less"
    return LEVEL_SHOWN[plan_level]


def table(summary: Summary) -> list[str]:
    plan, result = summary.plan, summary.result
    roles = plan.roles
    rows: list[list[str]] = [["", *roles]]
    for number, op in enumerate(plan.ops):
        row = [clean(op.text)]
        if number in result.unmarked:
            rows.append([*row, *["unmarked"] * len(roles)])
            continue
        for role in roles:
            cell = result.cells.get((number, role), Cell("untested"))
            level = dict(op.rules)[role]
            row.append(cell_text(cell, level if level in LEVEL_SHOWN else "none"))
        rows.append(row)
    widths = [max(len(row[column]) for row in rows) for column in range(len(rows[0]))]
    return [
        "  ".join(text.ljust(width) for text, width in zip(row, widths, strict=True)).rstrip()
        for row in rows
    ]


def names(items: list[str], most: int = 4) -> str:
    shown = ", ".join(clean(item) for item in items[:most])
    return f"{shown} and {len(items) - most} more" if len(items) > most else shown


def describe(finding: Finding) -> str:
    who = clean(finding.reader)
    owners = names(finding.owners)
    if finding.check == "WR2":
        return (
            f"{clean(finding.op)} as {who} changed the record of {owners} (status "
            f"{finding.status}) [{finding.fingerprint}]"
        )
    via = f" for the record of {names(finding.vias)}" if finding.vias else ""
    places = [f"{place} ({finding.kinds[key]})" for key, place in finding.places.items()]
    return (
        f"{clean(finding.request)} as {who}{via} contains the marker of {owners} in "
        f"{names(places, 2)}{' (more than are named)' if finding.cut else ''} "
        f"(status {finding.status}) [{finding.fingerprint}]"
    )


def reasons(summary: Summary) -> list[str]:
    seen: dict[str, None] = {}
    for number, why in sorted(summary.result.skipped.items()):
        seen[f"{clean(summary.plan.ops[number].text)}: {why}"] = None
    for (number, role), cell in sorted(summary.result.cells.items()):
        op = clean(summary.plan.ops[number].text)
        for why in cell.reasons:
            if number not in summary.result.skipped:
                seen[f"{op} ({clean(role)}): {clean(why)}"] = None
    for item in summary.missing:
        seen[clean(item)] = None
    return list(seen)


def lessened(summary: Summary) -> list[str]:
    """What a role got that is less than the plan allows. A note, and no fault."""
    found: dict[str, None] = {}
    for (number, role), cell in sorted(summary.result.cells.items()):
        op = clean(summary.plan.ops[number].text)
        for why in cell.less:
            found[f"{op} ({clean(role)}): {clean(why)}"] = None
    return list(found)


def counts(summary: Summary) -> str:
    leaks = len(summary.kept)
    untested = len(
        {number for (number, _), cell in summary.result.cells.items() if cell.state == "untested"}
    )
    parts = [f"{leaks} leak{'s' if leaks != 1 else ''}"]
    untested += len(summary.missing)
    if untested:
        parts.append(f"{untested} operation{'s' if untested != 1 else ''} not tested")
    if summary.accepted:
        parts.append(f"{len(summary.accepted)} accepted")
    if summary.result.changed:
        parts.append(f"{len(summary.result.changed)} differences in existing data")
    if summary.result.suspect:
        parts.append(f"{len(summary.result.suspect)} writes that may have changed something else")
    if summary.result.open:
        parts.append(f"{len(summary.result.open)} open to everybody, by the plan")
    if summary.result.unmarked:
        parts.append(f"{len(summary.result.unmarked)} unmarked, by the plan")
    return ", ".join(parts)


def text(summary: Summary, *, verbose: bool = False) -> str:
    result = summary.result
    lines = [
        (
            f"whoreaches {summary.version}, {clean(summary.target)}, {len(summary.plan.ops)} "
            f"operations, {len(summary.plan.users)} users, {result.requests} requests"
        ),
        "",
        *table(summary),
        "",
    ]
    lines += [f"LEAK {describe(finding)}" for finding in summary.kept]
    lines += [
        f"accepted until {item.until}: {describe(finding)} ({clean(item.reason)})"
        for finding, item in summary.accepted
    ]
    if verbose:
        lines += [
            f"public: {clean(op)} {clean(where)} of {clean(owner)}"
            for op, where, owner in dict.fromkeys(result.public)
        ]
    plan = summary.plan
    lines += [f"open to everybody, by the plan: {clean(plan.ops[n].text)}" for n in result.open]
    lines += [
        f"unmarked, by the plan: {clean(plan.ops[n].text)} ({clean(plan.ops[n].unmarked or '')})"
        for n in result.unmarked
    ]
    lines += [
        f"writes on existing data, by the plan: {clean(line)}"
        for line in dict.fromkeys(result.existing)
    ]
    lines += [f"kept, by the plan: {clean(line)}" for line in result.kept]
    lines += [f"changes by itself: {clean(line)}" for line in dict.fromkeys(result.volatile)]
    lines += [f"changed: {clean(line)}" for line in result.changed]
    lines += [f"may have changed something else: {clean(line)}" for line in result.suspect]
    lines += [f"less: {line}" for line in lessened(summary)]
    lines += [f"not tested: {why}" for why in reasons(summary)]
    lines += [f"left behind: {clean(text)}" for text in result.left_behind]
    lines += [f"note: {clean(note)}" for note in summary.notes]
    if result.unfinished:
        lines.append(f"stopped: {clean(result.unfinished)}")
    lines.append(counts(summary))
    return "\n".join(lines) + "\n"


def finding_data(finding: Finding) -> dict[str, object]:
    return {
        "check": finding.check,
        "fingerprint": finding.fingerprint,
        "operation": finding.op,
        "request": finding.request,
        "reader": finding.reader,
        "role": finding.role,
        "owners": finding.owners,
        "records_of": finding.vias,
        "where": [
            {"path": place, "found_as": finding.kinds[key]} for key, place in finding.places.items()
        ],
        "status": finding.status,
        "marker": finding.marker or None,
        "level": finding.level,
    }


def plan_state(number: int, cell: Cell, result: Result) -> str:
    if number in result.open:
        return "open"
    if number in result.unmarked:
        return "unmarked"
    return cell.state


def document(summary: Summary) -> dict[str, object]:
    result, plan = summary.result, summary.plan
    operations = []
    for number, op in enumerate(plan.ops):
        cells = {}
        for role in plan.roles:
            cell = result.cells.get((number, role), Cell("untested"))
            cells[role] = {
                "plan": dict(op.rules)[role],
                "state": plan_state(number, cell, result),
                "seen": cell.level or None,
                "reasons": [clean(why) for why in cell.reasons],
                "less": [clean(why) for why in cell.less],
            }
        operations.append(
            {"request": op.text, "skipped": result.skipped.get(number), "cells": cells}
        )
    return {
        "schema": SCHEMA,
        "tool": "whoreaches",
        "version": summary.version,
        "started": summary.started.isoformat(),
        "target": summary.target,
        "changes": summary.changes,
        "requests": result.requests,
        "exit": exit_code(summary),
        "roles": list(plan.roles),
        "users": [{"name": user.name, "role": user.role, "team": user.team} for user in plan.users],
        "operations": operations,
        "findings": [finding_data(finding) for finding in summary.kept],
        "accepted": [
            {**finding_data(finding), "reason": item.reason, "until": item.until.isoformat()}
            for finding, item in summary.accepted
        ],
        "public": [
            {"operation": op, "where": where, "owner": owner}
            for op, where, owner in dict.fromkeys(result.public)
        ],
        "open_by_plan": [plan.ops[n].text for n in result.open],
        "unmarked": [
            {"operation": plan.ops[n].text, "reason": plan.ops[n].unmarked} for n in result.unmarked
        ],
        "kept": result.kept,
        "changed": [clean(line) for line in result.changed],
        "changes_by_itself": [clean(line) for line in result.volatile],
        "may_have_changed_something_else": [clean(line) for line in result.suspect],
        "writes_on_existing_data": list(dict.fromkeys(result.existing)),
        "not_tested": reasons(summary),
        "without_rule": summary.missing,
        "left_behind": result.left_behind,
        "notes": summary.notes,
        "stopped": result.unfinished,
    }


def sarif(summary: Summary, plan_name: str) -> dict[str, object]:
    uri = clean(plan_name)
    results = []
    for finding, item in [*((f, None) for f in summary.kept), *summary.accepted]:
        entry: dict[str, object] = {
            "ruleId": finding.check,
            "level": "error",
            "message": {"text": describe(finding)},
            "locations": [
                {
                    "physicalLocation": {
                        "artifactLocation": {"uri": uri},
                        "region": {"startLine": finding.line},
                    },
                    "logicalLocations": [{"name": finding.op, "kind": "function"}],
                }
            ],
            "partialFingerprints": {"whoreaches/v1": finding.fingerprint},
        }
        if item is not None:
            entry["suppressions"] = [{"kind": "external", "justification": item.reason}]
        results.append(entry)
    return {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "whoreaches",
                        "version": summary.version,
                        "informationUri": "https://github.com/umpty/whoreaches",
                        "rules": [
                            {
                                "id": key,
                                "name": name,
                                "shortDescription": {"text": name},
                                "fullDescription": {"text": long},
                            }
                            for key, (name, long) in RULES.items()
                        ],
                    }
                },
                "results": results,
            }
        ],
    }


def dumps(data: object) -> str:
    return json.dumps(data, ensure_ascii=True, separators=(",", ":")) + "\n"
