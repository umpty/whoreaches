"""The operations that write: change a fresh record as every user, and let the owner look."""

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from whoreaches import marks
from whoreaches.about import About
from whoreaches.plan import Op, Request, User
from whoreaches.records import Record
from whoreaches.results import (
    REFUSED,
    UNAUTHORIZED,
    Ask,
    Cell,
    Finding,
    allowed,
    level_of,
    succeeded,
)

if TYPE_CHECKING:
    from whoreaches.engine import Engine

APPLIED: Final = "allowed and applied"
SUSPECT: Final = "accepted and nothing changed"
GONE: Final = {404, 410}
POLL: Final = 0.5


@dataclass(frozen=True, slots=True, eq=False)
class Trial:
    """One attempt: a user changes a fresh record of an owner."""

    ask: Ask
    owner: User
    record: Record
    change: marks.Mark
    look: Request


class Writes:
    """Every attempt works on a record that was made for it, and the record is removed again."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def run(self, number: int, op: Op) -> None:
        engine = self.engine
        owners = engine.owners_for(op.uses)
        if op.look is None or not owners:
            engine.skip(number, "no record was made, or there is no way to look afterwards")
            return
        engine.gaps(number, op.uses)
        applied = False
        failed: list[str] = []
        stopped = False
        for owner in owners:
            for reader in engine.users():
                if stopped:
                    break
                outcome = self.attempt(Ask(number, op, reader, owner), owner, op.look)
                stopped = outcome == SUSPECT
                applied = applied or outcome == APPLIED
                if outcome not in {APPLIED, "ok", SUSPECT}:
                    failed.append(outcome)
        if not applied and not any(f.op == op.text for f in engine.result.findings):
            engine.every_role(
                number, "no role was seen changing a record, so a change could not be noticed"
            )
        for text in dict.fromkeys(failed):
            engine.every_role(number, text)

    def attempt(self, ask: Ask, owner: User, look: Request) -> str:
        engine = self.engine
        record = engine.make(engine.plan.seed(ask.op.uses or ""), owner)
        if not isinstance(record, Record):
            return record
        engine.fresh.append(record)
        change = marks.make(owner.name, "change")
        engine.finder.add(change)
        engine.changes[record.key] = change
        outcome = self.settle(Trial(ask, owner, record, change, look))
        engine.drop(record)
        return outcome

    def look_at(self, trial: Trial) -> tuple[int | None, list[marks.Hit], bool]:
        engine, ask = self.engine, trial.ask
        values = engine.values(trial.owner, trial.record) | {"change": trial.change.token}
        answer = engine.send(trial.owner, trial.look, values, f"look {ask.op.text}")
        hits = engine.finder.scan(answer.headers, answer.body) if answer.is_complete else []
        return answer.status, hits, answer.is_complete

    def waited(self, trial: Trial) -> str | None:
        """Waits until the owner sees the new record. None when it was seen."""
        started = time.monotonic()
        while True:
            status, hits, _ = self.look_at(trial)
            if succeeded(status) and any(hit.mark is trial.record.mark for hit in hits):
                self.engine.visible.add(trial.record.key)
                self.engine.prove(
                    Ask(trial.ask.number, trial.ask.op, trial.owner, trial.owner, trial.record),
                    trial.look,
                )
                return None
            if time.monotonic() - started >= trial.ask.op.wait:
                return (
                    f"{trial.owner.name} could not look at the new "
                    f"record ({status}), so a change could not be seen"
                )
            self.engine.settings.sleep(POLL)

    def made_something(self, ask: Ask, status: int) -> None:
        if succeeded(status) and ask.op.request.method == "POST" and not ask.op.makes_nothing:
            self.engine.result.left_behind.append(
                f"{ask.op.text} as {ask.reader.name}: it answered {status}, so it made something "
                "that is not removed. Say makes_nothing = true in the operation when it did not"
            )

    def settle(self, trial: Trial) -> str:
        engine, ask, owner = self.engine, trial.ask, trial.owner
        cell = engine.result.cell(ask.number, ask.reader.role)
        if (wait := self.waited(trial)) is not None:
            return wait
        values = engine.values(owner, trial.record) | {"change": trial.change.token}
        existing = ask.op.existing is not None
        if existing:
            engine.result.existing.append(f"{ask.op.text}: {ask.op.existing}")
        answer = engine.send(
            ask.reader,
            ask.op.request,
            values,
            f"write {ask.op.text}",
            about=About(existing, engine.plan.seed(ask.op.uses) if ask.op.uses else None),
        )
        if not answer.is_complete or answer.limited:
            return f"{ask.reader.name}: {answer.fault or 'the server limited the rate'}"
        status = answer.status or 0
        self.made_something(ask, status)
        for hit in engine.finder.scan(answer.headers, answer.body):
            holder = engine.plan.user(hit.mark.owner)
            if hit.mark is trial.change or allowed(ask.level, ask.reader, holder):
                continue
            if engine.is_public(ask.op, hit):
                engine.result.public.append((ask.op.text, hit.normal, holder.name))
            else:
                engine.found(ask, holder, hit, status, ask.op.request.text)
        after, hits, complete = self.look_at(trial)
        return self.outcome(trial, cell, status, (after, hits, complete))

    def outcome(
        self,
        trial: Trial,
        cell: Cell,
        status: int,
        looked: tuple[int | None, list[marks.Hit], bool],
    ) -> str:
        ask, owner = trial.ask, trial.owner
        after, hits, complete = looked
        gone = after in GONE
        trial.record.gone = gone and ask.op.request.method == "DELETE"
        if not complete or not (gone or succeeded(after)):
            return f"{owner.name} could not look afterwards ({after})"
        changed = any(hit.mark is trial.change for hit in hits) or (
            ask.op.request.method == "DELETE"
            and (gone or not any(h.mark is trial.record.mark for h in hits))
        )
        if changed and not ask.should:
            self.changed(trial, status)
            return "ok"
        if changed:
            return APPLIED
        if not ask.should and succeeded(status):
            return self.suspected(cell, ask, status)
        if ask.should:
            self.not_applied(cell, ask.reader, status)
        elif not (succeeded(status) or status in REFUSED):
            cell.note(
                "untested", f"{ask.reader.name}: the answer was {status}, which decides nothing"
            )
        return "ok"

    def suspected(self, cell: Cell, ask: Ask, status: int) -> str:
        """Accepted, and the record stayed as it was: something else may have been changed."""
        text = (
            f"{ask.reader.name} was answered {status} and the record stayed as it was, so "
            "something else may have been changed. No more of this operation was sent"
        )
        self.engine.result.suspect.append(f"{ask.op.text}: {text}")
        cell.note("untested", text)
        return SUSPECT

    @staticmethod
    def not_applied(cell: Cell, reader: User, status: int) -> None:
        if status == UNAUTHORIZED and not reader.is_anonymous:
            cell.note("untested", f"{reader.name}: the credentials were refused (401)")
        elif status in REFUSED:
            cell.note("less", f"{reader.name} is refused where the plan allows it")
        elif succeeded(status):
            cell.note("less", f"{reader.name} was answered, and nothing changed")
        else:
            cell.note("untested", f"{reader.name}: the answer was {status}, which decides nothing")

    def changed(self, trial: Trial, status: int) -> None:
        ask, owner = trial.ask, trial.owner
        op, reader = ask.op, ask.reader
        self.engine.record_finding(
            ask,
            Finding(
                "WR2",
                op.text,
                op.line,
                reader.name,
                reader.role,
                [],
                [],
                {},
                {},
                status,
                op.request.text,
                "",
                level_of(reader, owner),
            ),
            owner,
            ("record", "the record", "changed"),
        )
