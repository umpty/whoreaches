"""The six points of the second review, and the three breaks that nothing noticed."""

import tomllib
from pathlib import Path

import pytest
from tests import harness
from tests.harness import serving
from tests.program import Program
from tests.test_review import (
    INITIAL,
    NOTE,
    READ,
    TODAY,
    counts,
    op,
    plan_of,
    seeded,
)

from whoreaches import marks, openapi, report
from whoreaches import plan as plans
from whoreaches.engine import Engine, Settings
from whoreaches.errors import StopError, UsageError
from whoreaches.plan import Request
from whoreaches.records import Journal, Record
from whoreaches.results import Ask
from whoreaches.scope import Pace
from whoreaches.wire import Answer, Client, Options

ROOT = Path(__file__).parent.parent
SMALL = Program.__dict__


def program_plan(tmp_path: Path) -> tuple[Program, Path]:
    program = Program(tmp_path)
    return program, program.plan


def test_clean_does_not_call_a_record_removed_that_it_cannot_find_a_way_to_remove(
    tmp_path: Path,
) -> None:
    program, plan = program_plan(tmp_path)
    plan.write_text(plan.read_text().replace("DELETE /orders/{id}", "DELETE /orders/{id}/gone"))
    with serving(set()) as served:
        target = f"http://127.0.0.1:{served.port}"
        first = program.run("run", "--plan", plan, "--target", target)
        cleaned = program.run("clean", "--plan", plan, "--target", target)
        assert counts(served)["orders"] == INITIAL["orders"] + 2
    assert first.returncode == 3
    assert cleaned.returncode == 3
    assert "0 removed, 2 left" in cleaned.stdout
    assert "counted as removed" not in cleaned.stdout
    assert "nothing at the address" in cleaned.stdout


def test_a_removal_that_is_answered_200_and_did_nothing_is_left_behind(tmp_path: Path) -> None:
    plan = plan_of(tmp_path, seeded(), READ)
    with serving({"delete-200"}) as served:
        summary, _ = harness.run(plan, served.port)
    assert report.exit_code(summary) == report.UNFINISHED
    assert any("still there" in line for line in summary.result.left_behind)


def test_only_the_part_before_the_question_mark_names_a_record(tmp_path: Path) -> None:
    text = op("DELETE /orders/1?ref={marker}", 'uses = "order"\nlook = "GET /orders/{id}"\n')
    with pytest.raises(UsageError, match="record that the run made"):
        plans.load(plan_of(tmp_path, seeded(), READ, text), TODAY)


def engine_for(tmp_path: Path, port: int) -> Engine:
    plan = plans.load(plan_of(tmp_path, seeded(), READ), TODAY)
    target = plans.parse_target(f"http://127.0.0.1:{port}")
    client = Client(
        target, ["127.0.0.1"], Pace(1000.0), Options(None, 5.0, None, None, harness.today)
    )
    return Engine(plan, client, harness.ENVIRONMENT, Journal(None), Settings(True, harness.today))


def test_the_last_place_before_a_request_goes_out_refuses_what_the_run_did_not_make(
    tmp_path: Path,
) -> None:
    with serving(set()) as served:
        engine = engine_for(tmp_path, served.port)
        user = engine.plan.user("root")
        for method in ("DELETE", "PATCH", "PUT"):
            with pytest.raises(StopError, match="names no record that this run made"):
                engine.send(user, Request(method, "/orders/1"), {}, "write x")
        before = len(served.shop.log)
        engine.mine.add("77")
        assert engine.send(user, Request("DELETE", "/orders/77"), {}, "remove x").status == 404
        assert len(served.shop.log) == before + 1
    assert not [line for line in served.shop.log if line[2] == "/orders/1" and line[1] != "GET"]


def test_a_plan_has_to_say_when_it_means_to_change_what_exists(tmp_path: Path) -> None:
    write = op(
        "PATCH /orders/4", 'uses = "order"\njson = { a = "{change}" }\nlook = "GET /orders/4"\n'
    )
    with pytest.raises(UsageError, match="record that the run made"):
        plans.load(plan_of(tmp_path, seeded(), READ, write), TODAY)
    said = write.replace(
        'uses = "order"\n', 'uses = "order"\nexisting = "the test user on purpose"\n'
    )
    loaded = plans.load(plan_of(tmp_path, seeded(), READ, said), TODAY)
    assert loaded.ops[-1].existing == "the test user on purpose"


def test_the_dry_run_shows_what_a_write_will_change(tmp_path: Path) -> None:
    said = op(
        "PATCH /orders/4",
        'uses = "order"\nexisting = "the test user on purpose"\njson = { a = "{change}" }\n'
        'look = "GET /orders/4"\n',
    )
    plan = plan_of(tmp_path, seeded(), READ, said)
    done = Program(tmp_path).run(
        "run", "--plan", plan, "--dry-run", "--changes", "--target", "http://127.0.0.1:1"
    )
    assert "may change existing data, by the plan: the test user on purpose" in done.stdout
    assert "touches only a record of this run" not in done.stdout.split("PATCH /orders/4 as")[1]


def test_a_list_that_a_user_who_made_nothing_may_not_have_is_not_fine(tmp_path: Path) -> None:
    sam = (
        '\n[user.sam]\nrole = "support"\nheader = "Authorization"\n'
        'value = "Bearer {env:SAM_TOKEN}"\n'
    )
    rules = 'rules = { guest = "none", customer = "own", support = "own", admin = "all" }\n'
    plan = plan_of(tmp_path, sam, seeded(), op("GET /orders", rules=rules))
    with serving({"staff-page"}) as served:
        summary, _ = harness.run(plan, served.port)
    assert report.exit_code(summary) == report.NOT_TESTED
    assert any("sam: answered 200 with content" in why for why in report.reasons(summary))


def test_a_page_that_repeats_the_question_and_holds_more_is_content(tmp_path: Path) -> None:
    plan = plan_of(tmp_path, seeded(), op("GET /search?q={marker}", 'uses = "order"\n'))
    with serving({"search-text", "search-real"}) as served:
        summary, _ = harness.run(plan, served.port)
    assert report.exit_code(summary) == report.NOT_TESTED
    assert any("answered 200 with content" in why for why in report.reasons(summary))


def test_a_role_that_may_see_others_and_is_refused_is_less(tmp_path: Path) -> None:
    plan = plan_of(tmp_path, seeded(), op("GET /orders/{id}", 'uses = "order"\n'))
    with serving({"no-staff-orders"}) as served:
        summary, _ = harness.run(plan, served.port)
    assert "less: GET /orders/{id} (admin)" in report.text(summary)


def test_an_api_that_cannot_remove_can_be_run_again_after_one_command(tmp_path: Path) -> None:
    program, plan = program_plan(tmp_path)
    plan.write_text(plan.read_text().replace("DELETE /orders/{id}", "DELETE /orders/{id}/gone"))
    with serving(set()) as served:
        target = f"http://127.0.0.1:{served.port}"
        program.run("run", "--plan", plan, "--target", target)
        refused = program.run("run", "--plan", plan, "--target", target)
        assert f"{plan} --target {target} --forget" in refused.stderr.replace("'", "")
        forgotten = program.run("clean", "--plan", plan, "--target", target, "--forget")
        assert forgotten.returncode == 0
        assert forgotten.stdout.count("Its marker is") == 2
        again = program.run("run", "--plan", plan, "--target", target)
    assert again.returncode == 3
    assert "records of an earlier run" not in again.stderr


def test_a_seed_that_stays_says_why_and_is_not_a_fault(tmp_path: Path) -> None:
    stays = seeded().replace(
        'remove = "DELETE /orders/{id}"', 'remove = "none"\nkept = "no way to delete"'
    )
    plan = plan_of(tmp_path, stays, READ)
    with serving(set()) as served:
        summary, _ = harness.run(plan, served.port)
    assert summary.result.left_behind == []
    assert len(summary.result.kept) == 2
    assert "kept, by the plan: order of ann: no way to delete" in report.text(summary)
    with pytest.raises(UsageError, match="needs kept"):
        plans.load(
            plan_of(tmp_path, seeded().replace('"DELETE /orders/{id}"', '"none"'), READ), TODAY
        )


def test_an_ordinary_correct_api_can_be_fully_green() -> None:
    with serving(set()) as served:
        summary, _ = harness.run(ROOT / "examples" / "ordinary.toml", served.port, changes=False)
        assert counts(served) == INITIAL
    text = report.text(summary)
    assert report.exit_code(summary) == report.CLEAN, text
    assert "open to everybody, by the plan: GET /health" in text
    assert "unmarked, by the plan: GET /me (only the name of the user who asks)" in text
    assert "0 leaks, 2 open to everybody, by the plan, 1 unmarked, by the plan" in text
    assert next(line for line in text.splitlines() if "/admin/stats" in line).split()[-3:] == [
        "-",
        "-",
        "all",
    ]


def test_an_admin_report_that_is_open_to_everybody_stands_out_on_the_same_api() -> None:
    with serving({"admin-open"}) as served:
        summary, _ = harness.run(ROOT / "examples" / "ordinary.toml", served.port, changes=False)
    row = next(line for line in report.text(summary).splitlines() if "/admin/stats" in line)
    assert "?" in row
    assert report.exit_code(summary) == report.NOT_TESTED


def test_a_plan_from_a_description_asks_about_an_answer_other_than_201() -> None:
    spec: dict[str, object] = {
        "paths": {
            "/a": {"post": {"responses": {"200": {}}}},
            "/b": {"post": {"responses": {"201": {}}}},
        }
    }
    data = tomllib.loads(openapi.write(spec, ["guest", "user"], "http://127.0.0.1:1"))
    seeds = {seed["name"]: seed for seed in data["seed"]}
    assert seeds["a"]["status"] == "decide"
    assert "status" not in seeds["b"]
    assert any("status" in line for line in openapi.todo(data) if line.startswith("seed a"))


def test_a_user_is_not_proved_when_a_request_without_credentials_gets_the_data_too(
    tmp_path: Path,
) -> None:
    plan = plan_of(tmp_path, seeded(), READ)
    with serving({"guest-read"}) as served:
        summary, _ = harness.run(plan, served.port)
    assert any("ann: nothing showed" in why for why in report.reasons(summary))


def test_the_marker_of_a_third_owner_in_a_page_that_repeats_the_question_is_a_leak(
    tmp_path: Path,
) -> None:
    cleo = (
        '\n[user.cleo]\nrole = "customer"\nheader = "Authorization"\n'
        'value = "Bearer {env:CLEO_TOKEN}"\n'
    )
    seed = seeded().replace('as = ["ann", "bob"]', 'as = ["ann", "bob", "cleo"]')
    plan = plan_of(tmp_path, cleo, seed, op("GET /search?q={marker}", 'uses = "order"\n'))
    with serving({"search-text", "search-wide-text"}) as served:
        summary, _ = harness.run(plan, served.port)
    assert report.exit_code(summary) == report.LEAKS
    assert any("cleo" in f.owners for f in summary.kept)


def test_run_with_a_description_names_a_path_that_it_could_not_read(tmp_path: Path) -> None:
    program, plan = program_plan(tmp_path)
    spec = tmp_path / "api.json"
    spec.write_text('{"paths": {"/orders/{id}": {"get": {}}, "/x": {"$ref": "other.json#/y"}}}')
    with serving(set()) as served:
        done = program.run(
            "run", "--plan", plan, "--target", f"http://127.0.0.1:{served.port}", "--openapi", spec
        )
    assert done.returncode == 4
    assert "/x: not read from the description" in done.stdout


def test_a_look_by_the_owner_proves_the_credentials(tmp_path: Path) -> None:
    write = op(
        "PATCH /notes/{id}",
        'uses = "note"\njson = { text = "{change}" }\nlook = "GET /notes/{id}"\n',
    )
    plan = plan_of(tmp_path, NOTE, write)
    with serving(set()) as served:
        summary, _ = harness.run(plan, served.port)
    reasons = " ".join(report.reasons(summary))
    assert "ann: nothing showed" not in reasons
    assert "bob: nothing showed" not in reasons


def test_only_the_marker_of_the_question_can_be_the_question_coming_back(tmp_path: Path) -> None:
    with serving(set()) as served:
        engine = engine_for(tmp_path, served.port)
    asked, other = marks.make("ann", "order"), marks.make("bob", "order")
    ask = Ask(
        0,
        engine.plan.ops[0],
        engine.plan.user("ann"),
        engine.plan.user("ann"),
        Record("order", "ann", {}, asked),
    )
    engine.echo_text[(ask.op.text, "ann", "ann")] = 1
    answer = Answer(status=200, body=f"{asked.token} {other.token}".encode())
    assert engine.is_echo(ask, marks.Hit(asked, "body", "text"), {"body"}, answer)
    assert not engine.is_echo(ask, marks.Hit(other, "body", "text"), {"body"}, answer)
