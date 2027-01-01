"""The three points of the third review: writing in three layers, removal that is known, and what
the plan decided in every form of output."""

import json
from pathlib import Path

import pytest
from tests import harness
from tests.harness import serving
from tests.program import Program
from tests.test_review import NOTE, READ, TODAY, op, plan_of, seeded
from tests.test_review2 import engine_for

from whoreaches import openapi, report
from whoreaches import plan as plans
from whoreaches.about import About
from whoreaches.engine import Seen
from whoreaches.errors import StopError, UsageError
from whoreaches.plan import Request
from whoreaches.records import Journal

ROOT = Path(__file__).parent.parent
UNREADABLE = seeded().replace("DELETE /orders/{id}", "DELETE /orders/{id}:cancel")
WATCH = op("GET /orders", "watch = true\n")
NOTE_READ = op("GET /notes/{id}", 'uses = "note"\n')
PATCH = op(
    "PATCH /notes/{id}", 'uses = "note"\njson = { text = "{change}" }\nlook = "GET /notes/{id}"\n'
)
OPEN = op("GET /health", rules='rules = { guest = "all", customer = "all", admin = "all" }\n')


def writes(tmp_path: Path) -> Path:
    return plan_of(tmp_path, seeded(), NOTE, READ, NOTE_READ, WATCH, PATCH)


def methods(served: harness.Served) -> list[str]:
    return [line[1] for line in served.shop.log]


def test_a_run_with_changes_sends_nothing_until_the_list_is_agreed_to(tmp_path: Path) -> None:
    program, plan = Program(tmp_path), writes(tmp_path)
    with serving(set()) as served:
        target = f"http://127.0.0.1:{served.port}"
        refused = program.run("run", "--plan", plan, "--target", target, "--changes", agreed=False)
        assert served.shop.log == []
        agreed = program.run("agree", "--plan", plan, "--target", target)
        done = program.run("run", "--plan", plan, "--target", target, "--changes")
        assert "PATCH" in methods(served)
    assert refused.returncode == report.WRONG_USAGE
    assert "agree --plan" in refused.stderr
    assert "as guest, ann, bob, root: touches only a record" in refused.stdout
    assert agreed.returncode == 0
    assert done.returncode == report.CLEAN, done.stdout


def test_a_changed_list_needs_a_new_agreement(tmp_path: Path) -> None:
    program, plan = Program(tmp_path), writes(tmp_path)
    with serving(set()) as served:
        target = f"http://127.0.0.1:{served.port}"
        program.run("agree", "--plan", plan, "--target", target)
        plan.write_text(
            plan.read_text() + op("DELETE /notes/{id}", 'uses = "note"\nlook = "GET /notes/{id}"\n')
        )
        refused = program.run("run", "--plan", plan, "--target", target, "--changes", agreed=False)
        assert "PATCH" not in methods(served)
    assert refused.returncode == report.WRONG_USAGE
    assert "agree --plan" in refused.stderr


def test_nothing_is_made_without_agreement_and_the_run_says_what_stays_untested(
    tmp_path: Path,
) -> None:
    program, plan = Program(tmp_path), writes(tmp_path)
    with serving(set()) as served:
        target = f"http://127.0.0.1:{served.port}"
        done = program.run("run", "--plan", plan, "--target", target, agreed=False)
        assert [m for m in methods(served) if m != "GET"] == []
        assert served.shop.state()["notes"] == 1
    assert done.returncode == report.NOT_TESTED
    assert "not agreed to" in done.stdout
    assert "agree --plan" in done.stdout


def test_the_list_names_what_the_seeds_make_and_for_whom_first(tmp_path: Path) -> None:
    done = Program(tmp_path).run(
        "agree", "--plan", writes(tmp_path), "--target", "http://127.0.0.1:1"
    )
    lines = [line.strip() for line in done.stdout.splitlines()[1:]]
    assert lines[0].startswith("POST /orders carrying ")
    assert lines[0].endswith(" as ann, bob: makes a record of this run (seed order)")
    assert lines[1].startswith("DELETE /orders/{id} as its owner: removes what the seed made")


def test_what_a_watched_read_changes_by_itself_is_named_once_and_does_not_count(
    tmp_path: Path,
) -> None:
    with serving({"list-clock"}) as served:
        summary, _ = harness.run(writes(tmp_path), served.port)
    assert summary.result.changed == []
    assert any("served changes by itself" in line for line in summary.result.volatile)
    assert report.text(summary).count("changes by itself: GET /orders as ann") == 1
    assert report.exit_code(summary) == report.CLEAN


def test_a_real_change_is_still_named_next_to_one_that_happens_by_itself(tmp_path: Path) -> None:
    with serving({"list-clock", "patch-real"}) as served:
        summary, _ = harness.run(writes(tmp_path), served.port)
    assert summary.result.changed
    assert not any("served" in line for line in summary.result.changed)
    assert report.exit_code(summary) == report.CHANGED


def test_the_manual_shows_the_whole_way_in_its_first_example() -> None:
    text = (ROOT / "README.md").read_text()
    first = text.index("whoreaches agree --plan access.toml")
    assert first < text.index("whoreaches run --plan access.toml")


def test_the_list_says_what_a_write_touches_and_the_dry_run_shows_the_same(tmp_path: Path) -> None:
    said = op(
        "PATCH /orders/4",
        'uses = "order"\nexisting = "the test user on purpose"\njson = { a = "{change}" }\n'
        'look = "GET /orders/4"\n',
    )
    plan = plan_of(tmp_path, seeded(), NOTE, READ, PATCH, said)
    done = Program(tmp_path).run(
        "run", "--plan", plan, "--dry-run", "--changes", "--target", "http://127.0.0.1:1"
    )
    lines = done.stdout.splitlines()
    mine = next(
        line for line in lines if line.startswith("  PATCH /notes/{id} ") and " as guest" in line
    )
    exists = next(
        line for line in lines if line.startswith("  PATCH /orders/4 ") and " as guest" in line
    )
    assert mine.endswith("touches only a record of this run")
    assert "touches only" not in exists
    assert "can change something that exists (the test user on purpose)" in exists
    assert "not agreed yet" in done.stdout


def test_a_write_that_changes_existing_data_is_named_around_the_writing_part(
    tmp_path: Path,
) -> None:
    with serving({"patch-real"}) as served:
        summary, _ = harness.run(writes(tmp_path), served.port)
    text = report.text(summary)
    assert report.exit_code(summary) == report.CHANGED
    assert any(line.startswith("GET /orders as root:") for line in summary.result.changed)
    assert "touched by" not in text


def test_a_correct_api_has_no_difference_around_the_writing_part(tmp_path: Path) -> None:
    with serving(set()) as served:
        summary, _ = harness.run(writes(tmp_path), served.port)
    assert summary.result.changed == []
    assert report.exit_code(summary) == report.CLEAN, report.text(summary)


def test_a_write_is_never_green_while_nothing_watches_existing_data(tmp_path: Path) -> None:
    plan = plan_of(tmp_path, seeded(), NOTE, READ, NOTE_READ, PATCH)
    with serving(set()) as served:
        summary, _ = harness.run(plan, served.port)
    assert report.exit_code(summary) == report.NOT_TESTED
    assert any("watch = true" in why for why in report.reasons(summary))


def test_a_write_that_is_accepted_while_the_record_stays_stops_that_operation(
    tmp_path: Path,
) -> None:
    with serving({"patch-ignored"}) as served:
        summary, _ = harness.run(writes(tmp_path), served.port)
        sent = methods(served).count("PATCH")
    assert sent <= 3
    assert summary.result.suspect
    assert "answered 200 and the record stayed as it was" in summary.result.suspect[0]
    assert report.exit_code(summary) == report.CHANGED
    assert "may have changed something else" in report.text(summary)


def test_the_guard_takes_the_forms_that_an_address_has(tmp_path: Path) -> None:
    with serving(set()) as served:
        engine = engine_for(tmp_path, served.port)
        seed = engine.plan.seed("order")
        user = engine.plan.user("root")
        engine.mine.add("77")
        about = About(seed=seed)
        for path in ("/orders/77", "/orders/77.json", "/orders/77:cancel"):
            engine.send(user, Request("DELETE", path), {}, "remove x", about=about)
        for path in ("/orders/770", "/other/77", "/orders/1/77", "/orders"):
            with pytest.raises(StopError, match="names no record that this run made"):
                engine.send(user, Request("DELETE", path), {}, "remove x", about=about)


@pytest.mark.parametrize(
    "text",
    [
        op(
            "PATCH /teams/{id}",
            'uses = "order"\njson = { a = "{change}" }\nlook = "GET /orders/{id}"\n',
        ),
        op("DELETE /accounts/{id}", 'uses = "order"\nlook = "GET /orders/{id}"\n'),
    ],
)
def test_a_write_has_to_name_a_record_under_the_address_of_its_seed(
    tmp_path: Path, text: str
) -> None:
    with pytest.raises(UsageError, match="record that the run made"):
        plans.load(plan_of(tmp_path, seeded(), READ, text), TODAY)


def test_a_seed_cannot_remove_at_another_address(tmp_path: Path) -> None:
    other = seeded().replace("DELETE /orders/{id}", "DELETE /accounts/{id}")
    with pytest.raises(UsageError, match="record that the run made"):
        plans.load(plan_of(tmp_path, other, READ), TODAY)


def test_a_removal_is_not_sent_when_its_address_cannot_show_the_record(tmp_path: Path) -> None:
    journal = Journal(tmp_path / "journal.json")
    with serving(set()) as served:
        summary, _ = harness.run(plan_of(tmp_path, UNREADABLE, OPEN), served.port, journal=journal)
        assert "DELETE" not in methods(served)
    assert report.exit_code(summary) == report.UNFINISHED
    assert any("nothing at the address" in line for line in summary.result.left_behind)
    assert len(journal.open) == 2


def test_a_removal_is_known_when_a_read_saw_the_record_and_then_did_not(tmp_path: Path) -> None:
    with serving(set()) as served:
        summary, _ = harness.run(plan_of(tmp_path, seeded(), READ), served.port)
    assert summary.result.left_behind == []


def test_clean_names_a_record_as_not_known_when_the_plan_has_no_read_for_it(
    tmp_path: Path,
) -> None:
    program = Program(tmp_path)
    plan = plan_of(tmp_path, UNREADABLE, OPEN)
    with serving(set()) as served:
        target = f"http://127.0.0.1:{served.port}"
        first = program.run("run", "--plan", plan, "--target", target)
        cleaned = program.run("clean", "--plan", plan, "--target", target)
    assert first.returncode == report.UNFINISHED
    assert cleaned.returncode == report.UNFINISHED
    assert "nothing at the address" in cleaned.stdout


def test_what_the_plan_decided_stands_in_quiet_and_in_json(tmp_path: Path) -> None:
    program = Program(tmp_path)
    plan = ROOT / "examples" / "ordinary.toml"
    with serving(set()) as served:
        target = f"http://127.0.0.1:{served.port}"
        quiet = program.run("run", "--plan", plan, "--target", target, "--quiet")
        code, document = program.json("--plan", plan, "--target", target)
    assert code == 0
    assert "open to everybody, by the plan: GET /health" in quiet.stderr
    assert "unmarked, by the plan: GET /me" in quiet.stderr
    cells = {row["request"]: row["cells"] for row in document["operations"]}  # type: ignore[attr-defined]
    assert cells["GET /health"]["guest"]["state"] == "open"
    assert cells["GET /me"]["customer"]["state"] == "unmarked"
    assert cells["GET /orders"]["customer"]["state"] == "ok"


def test_the_manual_and_the_help_say_decided_by_the_plan() -> None:
    helped = " ".join(Program(ROOT).run("run", "--help").stdout.split())
    assert "everything was tested, or decided by the plan" in helped
    assert "tested, or decided by the plan" in (ROOT / "README.md").read_text()
    assert (ROOT / "README.md").read_text().index("Use test users and a test system") < (
        (ROOT / "README.md").read_text().index("whoreaches run --plan access.toml")
    )


def test_the_plan_from_a_description_reaches_green_without_a_line_for_the_seed(
    tmp_path: Path,
) -> None:
    spec = json.loads((ROOT / "examples" / "ordinary.json").read_text())
    text = openapi.write(spec, ["guest", "customer"], "http://127.0.0.1:8000")
    assert 'request = "POST /orders"\nuse' not in text
    assert text.count('request = "POST /orders"') == 1
    with serving(set()) as served:
        done = Program(tmp_path).run(
            "run",
            "--plan",
            ROOT / "examples" / "ordinary.toml",
            "--openapi",
            ROOT / "examples" / "ordinary.json",
            "--target",
            f"http://127.0.0.1:{served.port}",
        )
    assert done.returncode == 0, done.stdout
    assert "no rule" not in done.stdout


def test_a_refused_role_counts_only_where_somebody_was_answered(tmp_path: Path) -> None:
    with serving(set()) as served:
        engine = engine_for(tmp_path, served.port)
    read = engine.plan.ops[0]
    engine.statuses[(0, "guest")] = {403}
    assert engine.refused_roles(0, read) == set()
    engine.answered_ok[0] = True
    assert engine.refused_roles(0, read) == {"guest"}


def test_a_404_is_no_refusal(tmp_path: Path) -> None:
    with serving(set()) as served:
        engine = engine_for(tmp_path, served.port)
    read = engine.plan.ops[0]
    engine.answered_ok[0] = True
    engine.statuses[(0, "guest")] = {404}
    assert engine.refused_roles(0, read) == set()
    engine.statuses[(0, "guest")] = {401, 403}
    assert engine.refused_roles(0, read) == {"guest"}


def test_an_answer_that_is_not_the_same_after_the_writing_part_is_named(tmp_path: Path) -> None:
    with serving(set()) as served:
        engine = engine_for(tmp_path, served.port)
        engine.plan = plans.load(writes(tmp_path), TODAY)
        engine.first = {("GET /orders", "root"): Seen(500, {}, {})}
        engine.compare()
    assert engine.result.changed == ["GET /orders as root: the answer was 500 and is now 200"]
