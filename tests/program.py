"""Runs the installed program the way a user does."""

import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from tests.harness import ENVIRONMENT

SCRIPT = Path(sys.executable).with_name("whoreaches")
SMALL = """
[user.guest]
role = "guest"
anonymous = true

[user.ann]
role = "customer"
header = "Authorization"
value = "Bearer {env:ANN_TOKEN}"

[user.bob]
role = "customer"
header = "Authorization"
value = "Bearer {env:BOB_TOKEN}"

[[seed]]
name = "order"
request = "POST /orders"
json = { items = [{ customer = { phone = "{phone}", mail = "{email}" } }], note = "{marker}" }
save = { id = "id" }
remove = "DELETE /orders/{id}"

[[op]]
request = "GET /orders/{id}"
uses = "order"
rules = { guest = "none", customer = "own" }
"""


@dataclass
class Program:
    directory: Path

    @property
    def plan(self) -> Path:
        path = self.directory / "access.toml"
        if not path.exists():
            path.write_text(SMALL)
        return path

    def environment(self, **more: str) -> dict[str, str]:
        state = self.directory / "state"
        return {**os.environ, **ENVIRONMENT, "XDG_STATE_HOME": str(state), **more}

    def agree(self, args: tuple[str | Path, ...]) -> None:
        """Agrees to the writes of a plan the way a user does, before a run that makes records."""
        if not args or args[0] not in {"run", "clean"} or {"--dry-run", "--forget"} & set(args):
            return
        pairs = [
            (str(item), str(args[number + 1]))
            for number, item in enumerate(args[:-1])
            if item in {"--plan", "--target"}
        ]
        subprocess.run(
            [SCRIPT, "agree", *[x for pair in pairs for x in pair]],
            check=False,
            capture_output=True,
            cwd=self.directory,
            env=self.environment(),
            timeout=60,
        )

    def run(
        self,
        *args: str | Path,
        environment: dict[str, str] | None = None,
        agreed: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        if agreed:
            self.agree(args)
        return subprocess.run(
            [SCRIPT, *args],
            check=False,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            cwd=self.directory,
            env=self.environment(**(environment or {})),
            timeout=180,
        )

    def start(self, *args: str | Path) -> subprocess.Popen[str]:
        self.agree(args)
        return subprocess.Popen(
            [SCRIPT, *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=self.directory,
            env=self.environment(),
        )

    def json(self, *args: str | Path) -> tuple[int, dict[str, object]]:
        done = self.run("run", "--json", *args)
        assert done.stdout, done.stderr
        document = json.loads(done.stdout)
        assert document["exit"] == done.returncode
        return done.returncode, document


def wait_for(condition: Callable[[], bool], seconds: float = 60.0) -> None:
    """Polls a condition of the server, which is the only thing there is to wait on."""
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "the condition never came true"
        time.sleep(0.02)


def kill(process: subprocess.Popen[str], number: int = signal.SIGINT) -> tuple[int, str, str]:
    process.send_signal(number)
    out, err = process.communicate(timeout=60)
    return process.returncode, out, err
