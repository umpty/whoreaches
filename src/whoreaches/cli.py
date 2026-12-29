import argparse
import contextlib
import datetime
import errno
import io
import os
import shlex
import signal
import sys
import time
import tomllib
from collections.abc import Sequence
from importlib.metadata import version
from pathlib import Path
from types import FrameType
from typing import Final, NoReturn, override
lazy import ssl

lazy from whoreaches import agree, marks, openapi, report
lazy from whoreaches import plan as plans
lazy from whoreaches.clean import Secrets, clean
lazy from whoreaches.engine import Engine, Settings
lazy from whoreaches.errors import Interrupted, StopError, UsageError
lazy from whoreaches.records import Journal, left_over, state_file
lazy from whoreaches.results import split_accepted
lazy from whoreaches.scope import Pace, allowed
lazy from whoreaches.wire import Client, Options

PROGRAM: Final = "whoreaches"
CLOSED_PIPE: Final = errno.EINVAL if sys.platform == "win32" else errno.EPIPE
SIGNALLED: Final = 128
SIGNALS: Final = ("SIGINT", "SIGTERM", "SIGHUP")
CODES: Final = (
    "exit codes: 0 everything was tested, or decided by the plan, and nothing leaks, 1 data "
    "reaches a role that may not see or change it, 2 wrong usage or a plan that is refused, "
    "3 the run could not finish or records are left behind, 4 something could not be tested, "
    "5 existing data differs after the run, or a write may have changed something else. "
    "The first of 1, 5, 3 and 4 counts. After a signal it is 128 plus its number"
)
QUIET: Final = (
    "LEAK",
    "not tested",
    "left behind",
    "stopped",
    "changed",
    "changes by itself",
    "may have changed",
    "open to everybody",
    "unmarked",
    "kept, by the plan",
    "writes on existing data",
)
EXAMPLE: Final = "example: %(prog)s run --plan access.toml"
SHORTEST_TOKEN: Final = 8
WRITE_REQUESTS: Final = 8


class Parser(argparse.ArgumentParser):
    @override
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(report.WRONG_USAGE, f"{self.prog}: {clean(message)}\n")


def say(text: str) -> None:
    if sys.stderr is not None:
        with contextlib.suppress(OSError, ValueError):
            sys.stderr.write(plans.USERINFO.sub(r"\1***@", text))
            sys.stderr.flush()


def build() -> tuple[argparse.ArgumentParser, dict[str, argparse.ArgumentParser]]:
    parser = Parser(prog=PROGRAM, allow_abbrev=False, epilog=f"{CODES}. {EXAMPLE}")
    parser.add_argument("--version", action="version", version=version(PROGRAM))
    commands = parser.add_subparsers(dest="command", required=True, parser_class=Parser)
    run = commands.add_parser(
        "run",
        allow_abbrev=False,
        help="ask as every user and look for the data of the others",
        epilog=f"{CODES}. example: %(prog)s --plan access.toml",
    )
    run.add_argument("--plan", required=True, type=Path, help="the plan file")
    run.add_argument("--target", help="the address, in place of the one in the plan")
    run.add_argument("--openapi", type=Path, help="an OpenAPI file: operations without a rule")
    run.add_argument("--changes", action="store_true", help="also run the operations that write")
    run.add_argument(
        "--agreed", type=Path, help="a file of the agreed list, which the run only compares with"
    )
    run.add_argument("--json", action="store_true", help="a JSON document on standard output")
    run.add_argument("--sarif", type=Path, help="write SARIF 2.1.0 to this file")
    run.add_argument("--audit", type=Path, help="append every request to this file")
    run.add_argument("--dry-run", action="store_true", help="show what would be sent")
    run.add_argument(
        "--quiet",
        action="store_true",
        help="leaks, what is not tested, what is decided by the plan, what changed; standard error",
    )
    run.add_argument("--verbose", action="store_true", help="also name what is public by plan")
    agreeing = commands.add_parser(
        "agree",
        allow_abbrev=False,
        help="agree to the list of writes that run --changes would send",
        epilog="example: %(prog)s --plan access.toml",
    )
    agreeing.add_argument("--plan", required=True, type=Path, help="the plan file")
    agreeing.add_argument("--target", help="the address, in place of the one in the plan")
    agreeing.add_argument(
        "--file", type=Path, help="also write the list to this file, to keep in the repository"
    )
    clean_up = commands.add_parser(
        "clean",
        allow_abbrev=False,
        help="remove the records of a run that was killed",
        epilog=f"{CODES}. example: %(prog)s --plan access.toml",
    )
    clean_up.add_argument("--plan", required=True, type=Path, help="the plan file")
    clean_up.add_argument("--target", help="the address, in place of the one in the plan")
    clean_up.add_argument(
        "--forget", action="store_true", help="accept that they stay, name them, and let go"
    )
    init = commands.add_parser(
        "init",
        allow_abbrev=False,
        help="write a plan from an OpenAPI file, with every rule on decide",
        epilog="example: %(prog)s api.yaml --role guest --role user --role admin > access.toml",
    )
    init.add_argument("openapi", type=Path, help="an OpenAPI file, JSON or YAML")
    init.add_argument("--role", action="append", help="a role of the API, as often as needed")
    init.add_argument("--target", help="the address to test, http://127.0.0.1:8000 by default")
    return parser, {"run": run, "agree": agreeing, "clean": clean_up, "init": init}


def today() -> datetime.date:
    return datetime.datetime.now().astimezone().date()


def choose_target(plan: plans.Plan, option: str | None) -> plans.Target:
    if option is not None:
        return plans.parse_target(option)
    if plan.target is None:
        raise UsageError("the plan has no target, and --target was not given")
    return plan.target


def read_environment(plan: plans.Plan, secrets: Secrets) -> dict[str, str]:
    found: dict[str, str] = {}
    for name in plan.environment:
        value = os.environ.get(name)
        if not value:
            raise UsageError(f"the environment variable {name} is not set")
        if "\n" in value or "\r" in value or "\0" in value:
            raise UsageError(f"the environment variable {name} holds a line break")
        found[name] = value
        secrets.add(value)
    for user in plan.users:
        for name in plans.names_in(user.value or ""):
            if name.startswith("env:") and len(found[name[4:]]) < SHORTEST_TOKEN:
                raise UsageError(
                    f"the credentials of {clean(user.name)} are too short to be hidden"
                )
        if user.value:
            secrets.add(plans.fill(user.value, {}, found, escape=False))
    return found


def make_context(plan: plans.Plan) -> ssl.SSLContext:
    try:
        return ssl.create_default_context(cafile=plan.ca)
    except OSError, ssl.SSLError:
        raise UsageError("the file named in ca cannot be read as certificates") from None


def connect(plan: plans.Plan, target: plans.Target, addresses: list[str]) -> Client:
    context = make_context(plan) if target.scheme == "https" else None
    options = Options(plan.agreement, plan.limits.timeout, context, plan.contact, today)
    return Client(target, addresses, Pace(plan.limits.rate), options)


def open_private(path: Path, *, append: bool) -> int:
    flags = os.O_WRONLY | os.O_CREAT | (os.O_APPEND if append else os.O_TRUNC)
    try:
        return os.open(path, flags, 0o600)
    except OSError as error:
        raise UsageError(f"{clean(str(path))} cannot be written: {error.strerror}") from None


def write_file(path: Path, text: str, secrets: Secrets, *, masked: bool = False) -> None:
    descriptor = open_private(path, append=False)
    with os.fdopen(descriptor, "w") as stream:
        stream.write(text if masked else secrets.hide(text))


def mask_tree[T](value: T, secrets: Secrets) -> T:
    """The same document with every text hidden one by one, so that it stays a document."""
    if isinstance(value, str):
        return secrets.hide(value)  # type: ignore[return-value]  # a text stays a text
    if isinstance(value, list):
        return [mask_tree(item, secrets) for item in value]  # type: ignore[return-value]
    if isinstance(value, dict):
        return {  # type: ignore[return-value]
            secrets.hide(str(key)): mask_tree(item, secrets) for key, item in value.items()
        }
    return value


def shown(text: str, secrets: Secrets) -> str:
    return "\n".join(secrets.show(line) for line in text.split("\n"))


def uses_marker(op: plans.Op) -> bool:
    request = op.request
    texts = [request.path, *plans.walk_strings(request.json), request.body or ""]
    return any(f"{{{name}}}" in text for text in texts for name in marks.NAMES)


def dry_run(plan: plans.Plan, target: plans.Target, *, changes: bool) -> str:
    """What would be sent, counted the way the run counts it. A marker that lags adds requests."""
    users = len(plan.users)
    signed_in = [user for user in plan.users if not user.is_anonymous]
    owners = {seed.name: len(seed.owners or signed_in) for seed in plan.seeds}
    lines = [f"nothing was sent. The target would be {clean(target.text)}", ""]
    total = 0
    for seed in plan.seeds:
        count = owners[seed.name]
        removal = clean(seed.remove.text) if seed.remove else f"stays: {clean(seed.kept or '')}"
        lines.append(f"{count} x {clean(seed.make.text)}, and {removal} for each")
        total += (2 if seed.remove else 1) * count
        looks = any(op.uses == seed.name and not op.request.is_write for op in plan.ops)
        total += 2 * count if looks and seed.remove else 0
    anyone = max(owners.values(), default=0)
    for op in plan.ops:
        if not op.is_decided:
            lines.append(f"not tested: {clean(op.text)} still has to be decided")
        elif op.open_by_plan or op.unmarked is not None:
            lines.append(f"nothing sent: {clean(op.text)} is open or unmarked by the plan")
        elif op.request.is_write and not changes:
            lines.append(f"not tested: {clean(op.text)} writes, and --changes was not given")
        else:
            held = owners.get(op.uses or "", anyone)
            if op.request.is_write:
                count = held * users * WRITE_REQUESTS
                what = (
                    f"existing data, by the plan: {clean(op.existing)}"
                    if op.existing
                    else "a record of this run"
                    if op.mine
                    else "something that may exist"
                )
                lines.append(f"{clean(op.text)} may change {what}")
            else:
                count = held * (1 + 2 * users) if op.uses else held + 2 * users
                count += held * users if op.uses and uses_marker(op) else users * uses_marker(op)
            lines.append(f"{clean(op.text)} as each of {users} users, twice: {count} requests")
            total += count
    watches = sum(1 for op in plan.ops if op.watch and op.is_decided)
    total += 2 * watches * users if (changes or plan.seeds) else 0
    total += len(signed_in) if any(not op.request.is_write for op in plan.ops) else 0
    seconds = total / plan.limits.rate
    lines += ["", f"about {total} requests, so about {seconds:.0f} seconds at the pace"]
    return "\n".join(lines) + "\n"


def covered(plan: plans.Plan) -> list[str]:
    """What the plan speaks for: its operations, and the requests that its seeds make and remove."""
    texts = [op.text for op in plan.ops]
    for seed in plan.seeds:
        texts += [seed.make.text, *([seed.remove.text] if seed.remove else [])]
    return texts


def agree_command_line(args: argparse.Namespace) -> str:
    return f"{PROGRAM} agree --plan {shlex.quote(clean(str(args.plan)))}" + (
        f" --target {shlex.quote(clean(args.target))}" if args.target else ""
    )


def is_agreed(args: argparse.Namespace, plan: plans.Plan, target: str) -> bool:
    """With a file of the agreed list the run only compares, and says what differs."""
    file = getattr(args, "agreed", None)
    if file is None:
        return agree.agreed(args.plan, target, plan)
    differ = agree.same_as_file(file, plan)
    if differ:
        sys.stdout.write("\n".join(shown_lines(differ)) + "\n")
        raise UsageError(f"the writes are not the ones in {clean(str(file))}")
    return True


def shown_lines(lines: list[str]) -> list[str]:
    return [clean(line) for line in lines]


def agree_command(args: argparse.Namespace) -> int:
    plan = plans.load(args.plan, today())
    target = choose_target(plan, args.target)
    lines = agree.writes_list(plan)
    sys.stdout.write(agree_text(lines, target.text))
    agree.agree(args.plan, target.text, plan)
    if args.file is not None:
        agree.write_file(args.file, plan)
    sys.stdout.write(f"agreed to these {len(lines)} writes. run --changes sends exactly them\n")
    return report.CLEAN


def agree_text(lines: list[str], target: str) -> str:
    head = f"writes that run --changes may send to {clean(target)}:"
    return "\n".join([head, *[f"  {line}" for line in lines], ""]) if lines else "no writes\n"


def run_command(args: argparse.Namespace) -> int:
    started = datetime.datetime.now(datetime.UTC)
    plan = plans.load(args.plan, today())
    target = choose_target(plan, args.target)
    secrets = Secrets()
    environment = read_environment(plan, secrets)
    spec = openapi.load(args.openapi) if args.openapi else None
    lines = agree.writes_list(plan)
    if args.dry_run:
        sys.stdout.write(shown(dry_run(plan, target, changes=args.changes), secrets))
        sys.stdout.write(shown(agree_text(lines, target.text), secrets))
        said = "agreed" if is_agreed(args, plan, target.text) else "not agreed yet"
        sys.stdout.write(f"{said}: {agree_command_line(args)}\n")
        return report.CLEAN
    agreed = is_agreed(args, plan, target.text)
    if args.changes and not agreed:
        sys.stdout.write(shown(agree_text(lines, target.text), secrets))
        raise UsageError(
            f"--changes sends only what was agreed to, and this list is not agreed to. "
            f"Agree with: {agree_command_line(args)}"
        )
    addresses = allowed(target, plan.agreement, today())
    path = state_file(args.plan, target.text)
    if left_over(path) or path.exists():
        command = f"{PROGRAM} clean --plan {shlex.quote(clean(str(args.plan)))}" + (
            f" --target {shlex.quote(clean(args.target))}" if args.target else ""
        )
        raise UsageError(
            f"records of an earlier run are left behind. Remove them with: {command}. "
            f"When the API cannot remove them, accept that they stay with: {command} --forget"
        )
    journal = Journal(path)
    audit = Audit(args.audit, secrets, target.text) if args.audit else None
    client = connect(plan, target, addresses)
    engine = Engine(
        plan, client, environment, journal, Settings(args.changes, today, time.sleep, audit, agreed)
    )
    try:
        signalled = execute(engine)
    finally:
        if audit is not None:
            audit.close()
    result = engine.result
    kept, accepted, notes = split_accepted(result.findings, plan.accept, today())
    if not agreed:
        notes.append(
            "nothing was made, because the writes are not agreed to. "
            f"Agree with: {agree_command_line(args)}"
        )
    if engine.unwatched is not None:
        notes.append(engine.unwatched)
    missing = []
    if spec:
        missing = [
            f"{one}: the plan has no rule for it"
            for one in openapi.without_rule(spec, covered(plan))
        ]
        missing += [
            f"{clean(path)}: not read from the description" for path in openapi.unread(spec)
        ]
    summary = report.Summary(
        plan,
        result,
        kept,
        accepted,
        notes,
        target.text,
        started,
        version(PROGRAM),
        args.changes,
        signalled,
        missing,
    )
    emit(summary, args, secrets)
    return report.exit_code(summary)


class Audit:
    """One line for every request, in a file that only the owner can read."""

    def __init__(self, path: Path, secrets: Secrets, target: str) -> None:
        self.stream = os.fdopen(open_private(path, append=True), "a")
        self.secrets = secrets
        self.target = target

    def __call__(self, line: str) -> None:
        stamp = datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")
        self.stream.write(f"{stamp} {self.secrets.show(f'{self.target} {line}')}\n")
        self.stream.flush()

    def close(self) -> None:
        self.stream.close()


def execute(engine: Engine) -> int | None:
    """Runs, and always removes what was made. A second signal during that gives up."""
    client = engine.client

    def handler(number: int, _frame: FrameType | None) -> None:
        client.signalled = number

    previous = {
        name: signal.signal(getattr(signal, name), handler)
        for name in SIGNALS
        if hasattr(signal, name)
    }
    signalled: int | None = None
    result = engine.result
    try:
        try:
            engine.run()
        except Interrupted as stop:
            signalled = stop.number
            result.unfinished = "a signal ended the run"
        except StopError as error:
            result.unfinished = str(error)
        except Exception as error:  # noqa: BLE001 - what was made is named whatever went wrong
            result.unfinished = f"an unexpected error, {type(error).__name__}"
        client.signalled = None
        try:
            engine.clean_up()
        except Interrupted as stop:
            signalled = signalled or stop.number
            result.left_behind.append("removing was stopped by a second signal")
        except StopError as error:
            result.left_behind.append(str(error))
        except Exception as error:  # noqa: BLE001 - the same
            result.left_behind.append(
                f"removing failed with an unexpected error, {type(error).__name__}"
            )
    finally:
        for name, old in previous.items():
            signal.signal(getattr(signal, name), old)
    result.requests = client.count
    told = " ".join(result.left_behind)
    for record in engine.journal.open.values():
        label = f"{record.seed} of {record.owner}"
        if label not in told:
            result.left_behind.append(f"{label} could not be removed")
    return signalled


def emit(summary: report.Summary, args: argparse.Namespace, secrets: Secrets) -> None:
    if args.sarif is not None:
        document = mask_tree(report.sarif(summary, args.plan.as_posix()), secrets)
        write_file(args.sarif, report.dumps(document), secrets, masked=True)
    if args.json:
        sys.stdout.write(report.dumps(mask_tree(report.document(summary), secrets)))
    elif not args.quiet:
        sys.stdout.write(shown(report.text(summary, verbose=args.verbose), secrets))
    else:
        for line in report.text(summary).splitlines():
            if line.startswith(QUIET):
                say(secrets.show(line) + "\n")


def clean_command(args: argparse.Namespace) -> int:
    plan = plans.load(args.plan, today())
    target = choose_target(plan, args.target)
    secrets = Secrets()
    environment = read_environment(plan, secrets)
    path = state_file(args.plan, target.text)
    records = left_over(path)
    if not records:
        sys.stdout.write("nothing is left behind\n")
        path.unlink(missing_ok=True)
        return report.CLEAN
    if not args.forget and not agree.agreed(args.plan, target.text, plan):
        raise UsageError(
            "removing sends requests that write, and this list is not agreed to. "
            f"Agree with: {agree_command_line(args)}"
        )
    addresses = allowed(target, plan.agreement, today())
    journal = Journal(path)
    engine = Engine(
        plan, connect(plan, target, addresses), environment, journal, Settings(False, today)
    )
    for record in records:
        journal.open[record.key] = record
        engine.mine.update([*record.saved.values(), record.mark.token])
        engine.finder.add(record.mark)
    journal.next = max(journal.open) + 1
    if args.forget:
        return forget(journal, secrets)
    known = ({seed.name for seed in plan.seeds}, {user.name for user in plan.users})
    removed, told = 0, []
    for record in list(journal.open.values()):
        label = f"{clean(record.seed)} of {clean(record.owner)}"
        if record.seed not in known[0] or record.owner not in known[1]:
            told.append(f"{label}: the plan does not know it")
        elif record.pending:
            told.append(f"{label}: it may have been made. Its marker is {record.mark.token}")
            journal.forget(record)
        else:
            engine.drop(record)
            removed += not journal.has(record)
    told += engine.result.left_behind
    for line in told:
        sys.stdout.write(secrets.show(f"left behind: {line}") + "\n")
    sys.stdout.write(f"{removed} removed, {len(told)} left\n")
    return report.UNFINISHED if told else report.CLEAN


def forget(journal: Journal, secrets: Secrets) -> int:
    """Names every record that is left once more, and then lets the journal go of it."""
    for record in list(journal.open.values()):
        label = f"{clean(record.seed)} of {clean(record.owner)}"
        sys.stdout.write(
            secrets.show(f"accepted as left behind: {label}. Its marker is {record.mark.token}")
            + "\n"
        )
        journal.forget(record)
    sys.stdout.write("they stay on the server, and the next run is possible\n")
    return report.CLEAN


def init_command(args: argparse.Namespace) -> int:
    roles = list(dict.fromkeys(args.role or ["guest", "user", "admin"]))
    for role in roles:
        if not plans.NAME.fullmatch(role):
            raise UsageError(f"{clean(role)} is not a role name")
    spec = openapi.load(args.openapi)
    target = args.target or "http://127.0.0.1:8000" + openapi.prefix(spec)
    plans.parse_target(target)
    text = openapi.write(spec, roles, target)
    sys.stdout.write(text)
    for line in openapi.todo(tomllib.loads(text)):
        say(f"to decide, {line}\n")
    for path in openapi.unread(spec):
        say(f"not read: {clean(path)}, which is no path item that can be followed\n")
    return report.CLEAN


def main(argv: Sequence[str] | None = None) -> int:
    if sys.stdout is None:
        sys.exit(f"{PROGRAM}: there is no standard output")
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="backslashreplace")
    code = report.CLEAN
    try:
        try:
            args = build()[0].parse_args(argv)
            commands = {
                "run": run_command,
                "agree": agree_command,
                "clean": clean_command,
                "init": init_command,
            }
            code = commands[args.command](args)
        except UsageError as error:
            say(f"{PROGRAM}: {clean(str(error))}\n")
            code = report.WRONG_USAGE
        except StopError as error:
            say(f"{PROGRAM}: {clean(str(error))}\n")
            code = report.UNFINISHED
        except Interrupted as stop:
            code = SIGNALLED + stop.number
        except KeyboardInterrupt:
            code = SIGNALLED + signal.SIGINT
        finally:
            sys.stdout.flush()
    except OSError as error:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        if error.errno != CLOSED_PIPE:
            say(f"{PROGRAM}: {error.strerror}\n")
            return 1
    return code
