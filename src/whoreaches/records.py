"""What a run made, written down before anything else happens, so that it can be removed."""

import contextlib
import hashlib
import json
import os
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from whoreaches.clean import clean
from whoreaches.errors import UsageError
from whoreaches.marks import Mark


@dataclass(eq=False, slots=True)
class Record:
    seed: str
    owner: str
    saved: dict[str, str]
    mark: Mark
    key: int = field(default=0)
    pending: bool = False
    gone: bool = False
    target: str = ""
    remove: str = ""

    def entry(self) -> dict[str, object]:
        return {
            "key": self.key,
            "seed": self.seed,
            "owner": self.owner,
            "saved": self.saved,
            "token": self.mark.token,
            "digits": self.mark.digits,
            "pending": self.pending,
            "target": self.target,
            "remove": self.remove,
        }


def state_directory() -> Path:
    """Where the platform keeps state: the XDG variable when it is set, else its own place."""
    chosen = os.environ.get("XDG_STATE_HOME")
    if chosen and Path(chosen).is_absolute():
        return Path(chosen)
    home = Path.home()
    places = {
        "win32": Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local"),
        "darwin": home / "Library" / "Application Support",
    }
    return places.get(sys.platform, home / ".local" / "state")


def state_file(plan: Path, target: str, home: Path | None = None) -> Path:
    """One file for every plan and target, in the state directory of the user."""
    base = home or state_directory()
    name = hashlib.sha256(f"{plan.resolve()}|{target}".encode()).hexdigest()[:16]
    return base / "whoreaches" / f"{name}.json"


class Journal:
    """The records of a run that are not removed yet. Without a file it only counts."""

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self.open: dict[int, Record] = {}
        self.next = 1

    def add(self, record: Record) -> None:
        record.key = self.next
        self.next += 1
        self.open[record.key] = record
        self.write()

    def has(self, record: Record) -> bool:
        return record.key in self.open

    def forget(self, record: Record) -> None:
        self.open.pop(record.key, None)
        self.write()

    def write(self) -> None:
        if self.path is None:
            return
        if not self.open:
            self.path.unlink(missing_ok=True)
            return
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        handle, name = tempfile.mkstemp(dir=self.path.parent, prefix=".journal-")
        try:
            with os.fdopen(handle, "w") as stream:
                json.dump([record.entry() for record in self.open.values()], stream)
                stream.flush()
                os.fsync(stream.fileno())
            Path(name).replace(self.path)
        except BaseException:
            with contextlib.suppress(OSError):
                Path(name).unlink()
            raise


def left_over(path: Path) -> list[Record]:
    """The records that an earlier run could not remove. A file that cannot be read is refused."""
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return []
    except OSError, ValueError:
        raise UsageError(f"{clean(str(path))} cannot be read. Look at it, then remove it") from None
    records: list[Record] = []
    try:
        for entry in data:
            mark = Mark(
                str(entry["owner"]), str(entry["seed"]), str(entry["token"]), str(entry["digits"])
            )
            saved = {str(key): str(value) for key, value in entry["saved"].items()}
            records.append(
                Record(
                    str(entry["seed"]),
                    str(entry["owner"]),
                    saved,
                    mark,
                    int(entry["key"]),
                    bool(entry["pending"]),
                    target=str(entry.get("target", "")),
                    remove=str(entry.get("remove", "")),
                )
            )
    except KeyError, TypeError, ValueError, AttributeError:
        raise UsageError(
            f"{clean(str(path))} is not a list of records. Look at it, then remove it"
        ) from None
    return records
