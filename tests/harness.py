"""Runs the whole program in this process against a shop on this machine, at any pace."""

import datetime
import os
import ssl
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from tests import shop

from whoreaches import plan as plans
from whoreaches import report
from whoreaches.engine import Engine, Settings
from whoreaches.records import Journal
from whoreaches.results import split_accepted
from whoreaches.scope import Pace
from whoreaches.wire import Client, Options

WATCHWORD = "SECRETMARK"
TOKENS = {name: f"tok-{WATCHWORD}{number}-{name}" for number, name in enumerate(shop.USERS)}
ENVIRONMENT = {f"{name.upper()}_TOKEN": token for name, token in TOKENS.items()}
EXAMPLE = Path(__file__).parent.parent / "examples" / "shop.toml"


def today() -> datetime.date:
    return datetime.date(2026, 12, 28)


@dataclass
class Served:
    port: int
    shop: shop.Shop


@contextmanager
def serving(
    faults: set[str], lag: float = 0.05, context: ssl.SSLContext | None = None
) -> Iterator[Served]:
    server, made = shop.make_server(faults, TOKENS, "127.0.0.1", 0, lag=lag)
    if context is not None:
        server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield Served(int(server.server_address[1]), made)
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def run(
    plan_file: Path,
    port: int,
    *,
    changes: bool = True,
    journal: Journal | None = None,
    environment: dict[str, str] | None = None,
) -> tuple[report.Summary, Engine]:
    plan = plans.load(plan_file, today())
    target = plans.parse_target(f"http://127.0.0.1:{port}")
    client = Client(target, ["127.0.0.1"], Pace(1000.0), Options(None, 5.0, None, None, today))
    engine = Engine(
        plan,
        client,
        environment or ENVIRONMENT,
        journal or Journal(None),
        Settings(changes, today, lambda _: None),
    )
    result = engine.run()
    engine.clean_up()
    kept, accepted, notes = split_accepted(result.findings, plan.accept, today())
    summary = report.Summary(
        plan,
        result,
        kept,
        accepted,
        notes,
        target.text,
        datetime.datetime(2026, 12, 28, tzinfo=datetime.UTC),
        "0.1.0",
        changes,
    )
    return summary, engine


def environment() -> dict[str, str]:
    return {**os.environ, **ENVIRONMENT}
