"""A removal is proved at its own address, the agreed file covers what the agreement covers, and
five checks that nothing held."""

from pathlib import Path

import pytest
from tests import harness
from tests.harness import serving
from tests.program import Program
from tests.shop import real_item
from tests.test_review import READ, TODAY, op, plan_of, seeded
from tests.test_review2 import engine_for
from tests.test_review3 import WATCH, writes

from whoreaches import marks, report
from whoreaches import plan as plans
from whoreaches.engine import Engine, Seen
from whoreaches.errors import UsageError
from whoreaches.records import Journal, Record

LIST = op("GET /orders")
SLIP = seeded().replace('save = { id = "id" }', 'save = { id = "team_order" }')


def deletes(served: harness.Served) -> list[str]:
    return [line[2] for line in served.shop.log if line[1] == "DELETE"]


def planted(tmp_path: Path, served: harness.Served, *parts: str) -> Engine:
    loaded = plans.load(plan_of(tmp_path, *parts), TODAY)
    engine = engine_for(tmp_path, served.port)
    engine.plan = loaded
    engine.plant()
    return engine


def test_a_list_that_shows_our_mark_does_not_prove_what_is_at_the_removal_address(
    tmp_path: Path,
) -> None:
    with serving(set()) as served:
        engine = planted(tmp_path, served, seeded(), LIST)
        real = min(served.shop.rows["orders"])
        for record in engine.records.values():
            record.saved["id"] = str(real)
        engine.clean_up()
        assert deletes(served) == []
        assert real in served.shop.rows["orders"]
    assert len(engine.journal.open) == 2
    assert all("not removed" in line for line in engine.result.left_behind)


def test_records_that_got_other_numbers_leave_the_orders_of_others_alone(tmp_path: Path) -> None:
    with serving(set()) as served:
        engine = planted(tmp_path, served, seeded(), LIST)
        for record in engine.records.values():
            number = int(record.saved["id"])
            rows = served.shop.rows["orders"]
            rows[number + 100] = rows.pop(number) | {"id": number + 100}
            rows[number] = {"id": number, "owner": "zed", "items": [real_item()], "note": "real"}
        engine.clean_up()
        assert deletes(served) == []
    assert len(engine.result.left_behind) == 2


def record_of(tmp_path: Path, served: harness.Served) -> tuple[Engine, object]:
    engine = planted(tmp_path, served, seeded(), READ)
    return engine, next(iter(engine.records.values()))


@pytest.mark.parametrize(
    ("answer", "ours"),
    [
        ('{{"id": {id}, "note": "{mark}"}}', True),
        ('{{"data": {{"id": {id}, "note": "{mark}"}}}}', True),
        ('{{"id": {id}, "items": [{{"customer": {{"mail": "{mark}@x"}}}}]}}', True),
        ('{{"id": {id}, "items": [{{"name": "{mark}"}}]}}', False),
        ('{{"id": {id}, "note": "real", "recent": [{{"text": "{mark}"}}]}}', False),
        ('{{"id": {id}, "note": "real", "related": [{{"id": 999, "note": "{mark}"}}]}}', False),
        ('{{"id": {id}, "note": "real", "previous": {{"id": 999, "note": "{mark}"}}}}', False),
        ('{{"id": 999, "note": "{mark}"}}', False),
        ('[{{"id": {id}, "note": "{mark}"}}]', False),
        ('{{"note": "{mark}"}}', False),
        ("id {id} {mark}", False),
    ],
)
def test_only_the_record_with_the_saved_id_and_our_mark_on_itself_counts(
    tmp_path: Path, answer: str, ours: bool
) -> None:
    with serving(set()) as served:
        engine, _ = record_of(tmp_path, served)
    record = next(iter(engine.records.values()))
    body = answer.format(id=record.saved["id"], mark=record.mark.token).encode()
    assert engine.holds(record, engine.plan.seed("order"), body) is ours


def test_a_removal_address_without_a_read_leaves_the_record(tmp_path: Path) -> None:
    other = seeded().replace("DELETE /orders/{id}", "DELETE /orders/{id}:cancel")
    with serving(set()) as served:
        engine = planted(tmp_path, served, other, READ)
        engine.clean_up()
        assert deletes(served) == []
    assert len(engine.result.left_behind) == 2


def test_a_removal_address_with_a_query_is_refused(tmp_path: Path) -> None:
    query = seeded().replace("DELETE /orders/{id}", "DELETE /orders/{id}?also=4")
    with pytest.raises(UsageError, match="without a query"):
        plans.load(plan_of(tmp_path, query, READ), TODAY)


def test_the_list_says_where_the_id_of_a_removal_comes_from(tmp_path: Path) -> None:
    done = Program(tmp_path).run(
        "agree", "--plan", plan_of(tmp_path, seeded(), READ), "--target", "http://127.0.0.1:1"
    )
    assert "{id} from id of the answer" in done.stdout


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ('save = { id = "id" }', 'save = { id = "team" }'),
        ('save = { id = "id" }', 'save = { id = "id", team = "team" }'),
        ('look = "GET /notes/{id}"', 'look = "GET /notes/{id}?x=1"'),
        ('request = "POST /notes"\n', 'request = "POST /notes"\nstatus = [200, 201]\n'),
        ("status = 200\n", "status = 202\n"),
    ],
)
def test_the_agreement_and_the_agreed_file_notice_the_same_changes(
    tmp_path: Path, before: str, after: str
) -> None:
    program, plan = Program(tmp_path), writes(tmp_path)
    file = tmp_path / "agreed.txt"
    target = ("--target", "http://127.0.0.1:1")
    if before.startswith("status"):
        seeded_with = 'request = "POST /notes"\n'
        plan.write_text(plan.read_text().replace(seeded_with, seeded_with + before))
    program.run("agree", "--plan", plan, *target, "--file", file)
    assert before in plan.read_text()
    plan.write_text(plan.read_text().replace(before, after))
    for extra in ((), ("--agreed", file)):
        shown = program.run(
            "run", "--plan", plan, *target, "--changes", "--dry-run", *extra, agreed=False
        )
        refused = program.run("run", "--plan", plan, *target, "--changes", *extra, agreed=False)
        assert refused.returncode == report.WRONG_USAGE, shown.stdout


def test_the_agreed_file_holds_the_target(tmp_path: Path) -> None:
    program, plan = Program(tmp_path), writes(tmp_path)
    file = tmp_path / "agreed.txt"
    program.run("agree", "--plan", plan, "--target", "http://127.0.0.1:1", "--file", file)
    refused = program.run(
        "run",
        "--plan",
        plan,
        "--target",
        "http://127.0.0.1:2",
        "--changes",
        "--agreed",
        file,
        agreed=False,
    )
    assert refused.returncode == report.WRONG_USAGE
    assert "+ target http://127.0.0.1:2" in refused.stdout


def test_a_record_that_the_run_saw_go_gets_no_removal(tmp_path: Path) -> None:
    with serving({"delete-twice-204"}) as served:
        engine = planted(tmp_path, served, seeded(), READ)
        for record in engine.records.values():
            del served.shop.rows["orders"][int(record.saved["id"])]
            record.gone = True
        engine.clean_up()
        assert deletes(served) == []
    assert engine.journal.open == {}
    assert len(engine.result.already_gone) == 2


def test_in_a_list_only_the_smallest_object_with_a_marker_is_left_out(tmp_path: Path) -> None:
    with serving(set()) as served:
        engine = engine_for(tmp_path, served.port)
    mark = marks.make("ann", "order")
    engine.finder.add(mark)
    found = Seen(200, {}, {})
    inner = {"id": 2, "x": mark.token}
    engine.flatten({"orders": [{"id": 1, "note": "real", "wrap": [inner]}]}, ("", ""), found)
    assert ".orders[id:1].note" in found.leaves


def test_a_removal_request_that_changed_since_the_record_was_made_is_not_sent(
    tmp_path: Path,
) -> None:
    with serving(set()) as served:
        engine = planted(tmp_path, served, seeded(), READ)
        for record in engine.records.values():
            record.remove = "DELETE /orders/{id}/old"
        engine.clean_up()
        assert deletes(served) == []
    assert all("another request" in line for line in engine.result.left_behind)


def test_the_seeds_are_watched_without_changes_too(tmp_path: Path) -> None:
    plan = plan_of(tmp_path, seeded(), READ, WATCH)
    journal = Journal(None)
    with serving({"post-real"}) as served:
        summary, _ = harness.run(plan, served.port, changes=False, journal=journal)
    assert any("note changed" in line for line in summary.result.changed)
    assert report.exit_code(summary) == report.CHANGED


def test_an_address_with_two_ids_is_judged_by_the_last_one(tmp_path: Path) -> None:
    nested = seeded().replace('save = { id = "id" }', 'save = { id = "id", item = "item" }')
    nested = nested.replace("DELETE /orders/{id}", "DELETE /orders/{id}/items/{item}")
    loaded = plans.load(plan_of(tmp_path, nested, READ), TODAY)
    with serving(set()) as served:
        engine = engine_for(tmp_path, served.port)
    mark = marks.make("ann", "order")
    engine.finder.add(mark)
    record = Record("order", "ann", {"id": "4", "item": "9"}, mark)
    seed = loaded.seed("order")
    item = f'{{"id": 9, "item": 9, "note": "{mark.token}"}}'.encode()
    parent = f'{{"id": 4, "item": 7, "note": "{mark.token}"}}'.encode()
    assert engine.holds(record, seed, item)
    assert not engine.holds(record, seed, parent)


def test_the_readme_says_nothing_about_what_was_tried() -> None:
    text = (Path(__file__).parent.parent / "README.md").read_text()
    assert "not run here" not in text
    assert "its own documentation" not in text
