"""The edges around the model of review 3: cleaning, content, ids in lists, second removals."""

from pathlib import Path

from tests import harness
from tests.harness import serving
from tests.program import Program
from tests.shop import real_item
from tests.test_review import NOTE, READ, TODAY, op, plan_of, seeded
from tests.test_review2 import engine_for
from tests.test_review3 import NOTE_READ, OPEN, PATCH, WATCH, methods, writes

from whoreaches import marks, report
from whoreaches import plan as plans
from whoreaches.engine import Engine, Seen


def made_and_remade(tmp_path: Path, port: int, served: harness.Served, plan: Path) -> Engine:
    engine = engine_for(tmp_path, port)
    engine.plan = plans.load(plan, TODAY)
    engine.plant()
    for record in engine.records.values():
        key = int(record.saved["id"])
        served.shop.rows["orders"][key] = {
            "id": key,
            "owner": "zed",
            "items": [real_item()],
            "note": "a real order of somebody else",
        }
    return engine


def test_a_record_that_does_not_show_our_mark_is_not_removed_but_named(tmp_path: Path) -> None:
    plan = plan_of(tmp_path, seeded(), READ)
    with serving(set()) as served:
        engine = made_and_remade(tmp_path, served.port, served, plan)
        before = len(served.shop.rows["orders"])
        engine.clean_up()
        deletes = [line for line in served.shop.log if line[1] == "DELETE"]
        assert len(served.shop.rows["orders"]) == before
    assert deletes == []
    assert len(engine.journal.open) == 2
    assert any("not removed" in line for line in engine.result.left_behind)


def test_a_record_that_no_read_can_show_is_not_removed_but_named(tmp_path: Path) -> None:
    loaded = plans.load(plan_of(tmp_path, seeded(), OPEN), TODAY)
    with serving(set()) as served:
        engine = engine_for(tmp_path, served.port)
        engine.plan = loaded
        engine.plant()
        engine.clean_up()
        assert [line for line in served.shop.log if line[1] == "DELETE"] == []
    assert any("no read of the plan" in line for line in engine.result.left_behind)


def test_a_record_made_on_another_system_is_not_removed(tmp_path: Path) -> None:
    plan = plan_of(tmp_path, seeded(), READ)
    with serving(set()) as served:
        engine = engine_for(tmp_path, served.port)
        engine.plan = plans.load(plan, TODAY)
        engine.plant()
        for record in engine.records.values():
            record.target = "http://127.0.0.1:1"
        engine.clean_up()
        assert [line for line in served.shop.log if line[1] == "DELETE"] == []
    assert any("another address or system" in line for line in engine.result.left_behind)


def test_cleaning_up_needs_the_same_agreement(tmp_path: Path) -> None:
    program, plan = Program(tmp_path), plan_of(tmp_path, seeded(), OPEN)
    with serving(set()) as served:
        target = f"http://127.0.0.1:{served.port}"
        program.run("run", "--plan", plan, "--target", target)
        plan.write_text(plan.read_text().replace("DELETE /orders/{id}", "DELETE /orders/{id}/x"))
        refused = program.run("clean", "--plan", plan, "--target", target, agreed=False)
        assert [line for line in served.shop.log if line[1] == "DELETE"] == []
    assert refused.returncode == report.WRONG_USAGE
    assert "agree --plan" in refused.stderr


def test_a_changed_content_asks_again_and_the_list_shows_it(tmp_path: Path) -> None:
    program, plan = Program(tmp_path), writes(tmp_path)
    with serving(set()) as served:
        target = f"http://127.0.0.1:{served.port}"
        shown = program.run("agree", "--plan", plan, "--target", target)
        plan.write_text(
            plan.read_text().replace(
                'json = { text = "{change}" }', 'json = { text = "x{change}" }'
            )
        )
        refused = program.run("run", "--plan", plan, "--target", target, "--changes", agreed=False)
        assert "PATCH" not in methods(served)
    assert 'carrying {"text":"{change}"}' in shown.stdout
    assert refused.returncode == report.WRONG_USAGE


def test_a_seed_that_may_give_back_what_exists_is_not_called_its_own(tmp_path: Path) -> None:
    cart = seeded().replace('as = ["ann", "bob"]', 'as = ["ann", "bob"]\nstatus = 200')
    done = Program(tmp_path).run(
        "agree", "--plan", plan_of(tmp_path, cart, READ), "--target", "http://127.0.0.1:1"
    )
    first = done.stdout.splitlines()[1]
    assert "overwrites one that was there" in first
    assert "makes a record of this run" not in first


def test_the_agreed_list_as_a_file_is_only_compared(tmp_path: Path) -> None:
    program, plan = Program(tmp_path), writes(tmp_path)
    file = tmp_path / "agreed.txt"
    with serving(set()) as served:
        target = f"http://127.0.0.1:{served.port}"
        program.run("agree", "--plan", plan, "--target", target, "--file", file, agreed=False)
        state = tmp_path / "state"
        for found in state.rglob("*.agreed"):
            found.unlink()
        done = program.run(
            "run", "--plan", plan, "--target", target, "--changes", "--agreed", file, agreed=False
        )
        assert "PATCH" in methods(served)
        plan.write_text(
            plan.read_text() + op("DELETE /notes/{id}", 'uses = "note"\nlook = "GET /notes/{id}"\n')
        )
        before = len(served.shop.log)
        refused = program.run(
            "run", "--plan", plan, "--target", target, "--changes", "--agreed", file, agreed=False
        )
        assert len(served.shop.log) == before
    assert done.returncode == 0, done.stdout
    assert refused.returncode == report.WRONG_USAGE
    assert "+ DELETE /notes/{id}" in refused.stdout


def test_a_record_of_this_run_in_a_list_hides_nothing_above_it(tmp_path: Path) -> None:
    with serving({"patch-real"}) as served:
        summary, _ = harness.run(writes(tmp_path), served.port)
    assert any(
        line.startswith("GET /orders as root: orders[*].note changed")
        for line in summary.result.changed
    )


def test_records_are_matched_by_id_and_not_by_their_place_in_a_list(tmp_path: Path) -> None:
    with serving(set()) as served:
        engine = engine_for(tmp_path, served.port)
    mark = marks.make("ann", "order")
    engine.finder.add(mark)
    old = {"orders": [{"id": 1, "a": "x"}, {"id": 2, "a": "y"}]}
    new = {"orders": [{"id": 9, "a": mark.token}, {"id": 1, "a": "x"}, {"id": 2, "a": "y"}]}
    one, two = Seen(200, {}, {}), Seen(200, {}, {})
    engine.flatten(old, ("", ""), one)
    engine.flatten(new, ("", ""), two)
    assert one.leaves == two.leaves
    changed = {"orders": [{"id": 1, "a": "x"}, {"id": 2, "a": "z"}]}
    three = Seen(200, {}, {})
    engine.flatten(changed, ("", ""), three)
    assert [k for k in three.leaves if three.leaves[k] != one.leaves.get(k)] == [".orders[id:2].a"]


def test_every_difference_is_counted_and_the_rest_is_told_as_a_number(tmp_path: Path) -> None:
    loaded = plans.load(plan_of(tmp_path, seeded(), NOTE, READ, NOTE_READ, WATCH, PATCH), TODAY)
    with serving(set()) as served:
        engine = engine_for(tmp_path, served.port)
        engine.plan = loaded
        keys = {f"k{i}": i for i in range(25)}
        engine.first = {("GET /orders", "root"): Seen(200, keys, {k: f"p{k}" for k in keys})}
        engine.compare()
    assert len(engine.result.changed) == 21
    assert engine.result.changed[-1].startswith("and ")
    assert "more differences" in engine.result.changed[-1]


def test_a_second_removal_that_is_accepted_is_never_sent_after_a_read_saw_it_gone(
    tmp_path: Path,
) -> None:
    note = op("DELETE /notes/{id}", 'uses = "note"\nlook = "GET /notes/{id}"\n')
    plan = plan_of(tmp_path, seeded(), NOTE, READ, note)
    with serving({"delete-twice-204"}) as served:
        summary, _ = harness.run(plan, served.port)
    assert summary.result.left_behind == []
    assert report.exit_code(summary) != report.UNFINISHED


def test_what_changed_stands_in_quiet_too(tmp_path: Path) -> None:
    program, plan = Program(tmp_path), writes(tmp_path)
    with serving({"patch-real"}) as served:
        done = program.run(
            "run",
            "--plan",
            plan,
            "--target",
            f"http://127.0.0.1:{served.port}",
            "--changes",
            "--quiet",
        )
    assert "changed: GET /orders as root" in done.stderr
    assert done.returncode == report.CHANGED


def test_a_write_on_existing_data_stands_in_the_report(tmp_path: Path) -> None:
    said = op(
        "PATCH /orders/{id}",
        'uses = "order"\nexisting = "the test user on purpose"\njson = { a = "{change}" }\n'
        'look = "GET /orders/{id}"\n',
    )
    plan = plan_of(tmp_path, seeded(), READ, WATCH, said)
    with serving(set()) as served:
        summary, _ = harness.run(plan, served.port)
    assert "writes on existing data, by the plan: PATCH /orders/{id}" in report.text(summary)
