import json
import stat
import sys
from pathlib import Path

import pytest

from whoreaches import marks
from whoreaches.errors import UsageError
from whoreaches.records import Journal, Record, left_over, state_directory, state_file


def record(seed: str = "order", owner: str = "ann") -> Record:
    return Record(seed, owner, {"id": "7"}, marks.make(owner, seed))


def test_the_journal_is_written_before_anything_else_and_private(tmp_path: Path) -> None:
    path = tmp_path / "state" / "j.json"
    journal = Journal(path)
    one = record()
    journal.add(one)
    if sys.platform != "win32":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    [entry] = json.loads(path.read_text())
    assert entry["saved"] == {"id": "7"}
    assert entry["token"] == one.mark.token
    assert "token" not in json.dumps({k: v for k, v in entry.items() if k != "token"})


def test_a_forgotten_record_leaves_no_file(tmp_path: Path) -> None:
    path = tmp_path / "j.json"
    journal = Journal(path)
    one, two = record(), record(owner="bob")
    journal.add(one)
    journal.add(two)
    journal.forget(one)
    assert [r.owner for r in left_over(path)] == ["bob"]
    journal.forget(two)
    assert not path.exists()
    assert left_over(path) == []
    assert not list(tmp_path.glob(".journal-*"))


def test_a_pending_record_comes_back_as_pending(tmp_path: Path) -> None:
    path = tmp_path / "j.json"
    one = Record("order", "ann", {}, marks.make("ann", "order"), pending=True)
    Journal(path).add(one)
    [back] = left_over(path)
    assert back.pending
    assert back.mark == one.mark


@pytest.mark.parametrize("text", ["{", "[1]", '[{"seed": "a"}]', '{"a": 1}', "null"])
def test_a_journal_that_cannot_be_read_is_refused_and_never_empty(
    tmp_path: Path, text: str
) -> None:
    path = tmp_path / "j.json"
    path.write_text(text)
    with pytest.raises(UsageError):
        left_over(path)


def test_the_state_file_depends_on_the_plan_and_the_target(tmp_path: Path) -> None:
    plan = tmp_path / "a.toml"
    plan.write_text("")
    one = state_file(plan, "http://127.0.0.1:1", tmp_path)
    assert one != state_file(plan, "http://127.0.0.1:2", tmp_path)
    assert one == state_file(plan, "http://127.0.0.1:1", tmp_path)
    assert one.parent == tmp_path / "whoreaches"


def test_a_journal_without_a_file_only_counts() -> None:
    journal = Journal(None)
    one = record()
    journal.add(one)
    assert journal.has(one)
    journal.forget(one)
    assert not journal.has(one)


def test_the_state_directory_follows_the_variable_and_then_the_platform(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    assert state_directory() == tmp_path
    monkeypatch.setenv("XDG_STATE_HOME", "relative/place")
    assert state_directory().is_absolute()
    monkeypatch.delenv("XDG_STATE_HOME")
    assert state_directory().is_absolute()
