"""Every point of the first review of the first version, each with the break that it found."""

import datetime
import signal
import sys
import tomllib
from pathlib import Path

import pytest
from tests import harness
from tests.harness import serving
from tests.program import Program, kill, wait_for
from tests.servers import raw, reply
from tests.test_wire import client

from whoreaches import openapi, report
from whoreaches import plan as plans
from whoreaches.clean import Secrets
from whoreaches.cli import mask_tree
from whoreaches.errors import UsageError
from whoreaches.records import Journal
from whoreaches.results import Finding, extract
from whoreaches.wire import Sent

TODAY = datetime.date(2026, 12, 28)
HEAD = """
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

[user.root]
role = "admin"
header = "Authorization"
value = "Bearer {env:ROOT_TOKEN}"
"""
SEED = """
[[seed]]
name = "order"
request = "POST /orders"
json = { items = [{ customer = { phone = "{phone}", mail = "{email}" } }], note = "{marker}" }
save = { id = "id" }
remove = "DELETE /orders/%s"
as = ["ann", "bob"]
"""
NOTE = """
[[seed]]
name = "note"
request = "POST /notes"
json = { text = "{marker}" }
save = { id = "id" }
remove = "DELETE /notes/{id}"
as = ["ann", "bob"]
"""
RULES = 'rules = { guest = "none", customer = "own", admin = "all" }\n'
INITIAL = {"orders": 3, "notes": 1, "reviews": 1}


def op(request: str, extra: str = "", rules: str = RULES) -> str:
    return f'\n[[op]]\nrequest = "{request}"\n{extra}{rules}'


def plan_of(tmp_path: Path, *parts: str, top: str = "") -> Path:
    path = tmp_path / "plan.toml"
    path.write_text(top + HEAD + "".join(parts))
    return path


def seeded(remove: str = "{id}") -> str:
    return SEED % remove


def find(summary: report.Summary) -> set[tuple[str, str]]:
    return {(f.op, f.reader) for f in summary.kept}


def counts(served: harness.Served) -> dict[str, int]:
    state = served.shop.state()
    return {key: int(str(state[key])) for key in INITIAL}


READ = op("GET /orders/{id}", 'uses = "order"\n')


def test_a_removal_that_is_answered_with_404_is_a_record_left_behind(tmp_path: Path) -> None:
    plan = plan_of(tmp_path, seeded(), READ)
    plan.write_text(plan.read_text().replace("DELETE /orders/{id}", "DELETE /orders/{id}/gone"))
    journal = Journal(tmp_path / "journal.json")
    with serving(set()) as served:
        summary, _ = harness.run(plan, served.port, journal=journal)
        assert counts(served)["orders"] == INITIAL["orders"] + 2
    assert report.exit_code(summary) == report.UNFINISHED
    assert any("nothing at the address" in line for line in summary.result.left_behind)
    assert len(journal.open) == 2


def test_a_removal_that_the_api_hides_with_404_is_left_behind_too(tmp_path: Path) -> None:
    plan = plan_of(tmp_path, seeded(), READ)
    with serving({"delete-hidden"}) as served:
        summary, _ = harness.run(plan, served.port)
    assert report.exit_code(summary) == report.UNFINISHED
    assert len(summary.result.left_behind) == 2


def test_a_record_that_the_run_saw_deleted_is_gone_and_not_named(tmp_path: Path) -> None:
    note = op("DELETE /notes/{id}", 'uses = "note"\nlook = "GET /notes/{id}"\n')
    plan = plan_of(tmp_path, seeded(), NOTE, READ, note)
    with serving({"delete-other"}) as served:
        summary, _ = harness.run(plan, served.port)
        assert counts(served) == INITIAL
    assert summary.result.left_behind == []


COPY = op("POST /orders/{id}/copy", 'uses = "order"\nlook = "GET /orders/{id}"\njson = { a = 1 }\n')


def test_what_an_operation_makes_is_named_as_left_behind(tmp_path: Path) -> None:
    plan = plan_of(tmp_path, seeded(), READ, COPY)
    with serving(set()) as served:
        summary, _ = harness.run(plan, served.port)
        assert counts(served)["orders"] > INITIAL["orders"]
    assert report.exit_code(summary) == report.UNFINISHED
    assert any("POST /orders/{id}/copy" in line for line in summary.result.left_behind)


def test_an_operation_that_says_it_makes_nothing_is_not_named(tmp_path: Path) -> None:
    plan = plan_of(
        tmp_path, seeded(), READ, COPY.replace("json = ", "makes_nothing = true\njson = ")
    )
    with serving(set()) as served:
        summary, _ = harness.run(plan, served.port)
    assert not any("copy" in line for line in summary.result.left_behind)


@pytest.mark.parametrize(
    "text",
    [
        op("DELETE /orders/1", 'uses = "order"\nlook = "GET /orders/{id}"\n'),
        op(
            "PATCH /orders/{id}",
            'uses = "order"\nlook = "GET /orders/1"\njson = { t = "{change}" }\n',
        ),
    ],
)
def test_an_operation_that_names_no_record_of_the_run_is_refused(tmp_path: Path, text: str) -> None:
    plan = plan_of(tmp_path, seeded(), READ, text)
    with pytest.raises(UsageError, match="record that the run made"):
        plans.load(plan, TODAY)


def test_a_removal_that_names_no_record_of_the_run_is_refused(tmp_path: Path) -> None:
    plan = plan_of(tmp_path, seeded("1"), READ)
    with pytest.raises(UsageError, match="record that the run made"):
        plans.load(plan, TODAY)


def test_a_seed_that_answers_with_what_exists_is_not_removed(tmp_path: Path) -> None:
    cart = """
[[seed]]
name = "cart"
request = "POST /cart"
json = { note = "{marker}" }
save = { id = "id" }
remove = "DELETE /cart/{id}"
as = ["ann", "bob"]
"""
    plan = plan_of(tmp_path, cart, op("GET /cart/{id}", 'uses = "cart"\n'))
    with serving(set()) as served:
        summary, _ = harness.run(plan, served.port)
        assert len(served.shop.carts) == 2
    assert report.exit_code(summary) == report.UNFINISHED
    assert any("the answer was 200" in line for line in summary.result.left_behind)


def test_a_user_with_a_wrong_token_is_not_proved_by_a_post_that_everybody_may_make(
    tmp_path: Path,
) -> None:
    feedback = """
[[seed]]
name = "feedback"
request = "POST /feedback"
json = { text = "{marker}" }
save = { id = "id" }
remove = "DELETE /feedback/{id}"
as = ["bob"]
"""
    plan = plan_of(tmp_path, seeded(), feedback, READ)
    wrong = {**harness.ENVIRONMENT, "BOB_TOKEN": "a-token-that-is-wrong"}
    with serving({"order-by-id", "feedback-open"}) as served:
        summary, _ = harness.run(plan, served.port, environment=wrong)
    assert report.exit_code(summary) != report.CLEAN
    assert any("bob: nothing showed" in why for why in report.reasons(summary))


SEARCH = op("GET /search?q={marker}", 'uses = "order"\n')


def test_an_answer_that_repeats_the_question_in_text_hides_no_leak(tmp_path: Path) -> None:
    plan = plan_of(tmp_path, seeded(), SEARCH)
    with serving({"search-text", "search-wide-text"}) as served:
        summary, _ = harness.run(plan, served.port)
    assert report.exit_code(summary) == report.LEAKS


def test_a_marker_that_is_only_the_question_is_no_proof_that_a_lagging_index_has_it(
    tmp_path: Path,
) -> None:
    plan = plan_of(tmp_path, seeded(), SEARCH, top="wait = 4\n")
    with serving({"search-wide-text"}, lag=1.0) as served:
        summary, _ = harness.run(plan, served.port)
    assert report.exit_code(summary) == report.LEAKS


def test_more_than_forty_places_of_one_user_do_not_hide_the_data_of_others(tmp_path: Path) -> None:
    plan = plan_of(tmp_path, op("GET /history"), seeded(), READ)
    with serving({"history-leak"}) as served:
        summary, _ = harness.run(plan, served.port)
    assert report.exit_code(summary) == report.LEAKS
    assert ("GET /history", "ann") in find(summary)


@pytest.mark.parametrize("fault", ["list-refused", "list-empty"])
def test_a_list_that_nobody_of_a_role_may_read_is_not_tested(tmp_path: Path, fault: str) -> None:
    plan = plan_of(tmp_path, seeded(), op("GET /orders"))
    with serving({fault}) as served:
        summary, _ = harness.run(plan, served.port)
    assert report.exit_code(summary) == report.NOT_TESTED
    assert any("no user of this role" in why for why in report.reasons(summary))


def test_what_is_less_than_the_plan_is_told_in_the_text(tmp_path: Path) -> None:
    plan = plan_of(
        tmp_path,
        seeded(),
        op(
            "GET /orders/{id}",
            'uses = "order"\n',
            rules=('rules = { guest = "none", customer = "own", admin = "all" }\n'),
        ),
    )
    with serving({"no-staff-orders"}) as served:
        summary, _ = harness.run(plan, served.port)
    assert "less: GET /orders/{id} (admin)" in report.text(summary)


@pytest.mark.parametrize("fault", ["guest-list", "partial"])
def test_content_without_a_marker_for_a_reader_who_may_get_nothing_is_not_tested(
    tmp_path: Path, fault: str
) -> None:
    plan = plan_of(tmp_path, seeded(), op("GET /orders"), READ)
    with serving({fault}) as served:
        summary, _ = harness.run(plan, served.port)
    assert report.exit_code(summary) == report.NOT_TESTED
    assert any(
        "answered 200 with content and without a marker" in w for w in report.reasons(summary)
    )


def test_content_that_the_plan_knows_is_fine(tmp_path: Path) -> None:
    known = '\n[[known]]\nrequest = "GET /orders"\nreason = "a page of old orders for everybody"\n'
    plan = plan_of(tmp_path, seeded(), op("GET /orders"), known)
    with serving({"guest-list"}) as served:
        summary, _ = harness.run(plan, served.port)
    assert report.exit_code(summary) == report.CLEAN


def test_a_baseline_is_never_taken_from_an_answer_with_an_error_status(tmp_path: Path) -> None:
    plan = plan_of(tmp_path, seeded(), READ, top="wait = 0\n")
    with serving({"error-with-data"}) as served:
        summary, _ = harness.run(plan, served.port)
    assert report.exit_code(summary) == report.UNFINISHED
    assert any("did not see the marker" in why for why in report.reasons(summary))


def test_a_saved_value_that_holds_the_marker_is_an_echo_too(tmp_path: Path) -> None:
    seed = seeded().replace('save = { id = "id" }', 'save = { id = "id", slug = "slug" }')
    plan = plan_of(tmp_path, seed, op("GET /users/{slug}", 'uses = "order"\n'))
    with serving(set()) as served:
        summary, _ = harness.run(plan, served.port)
    assert summary.kept == []


def test_a_public_field_is_public_in_the_answer_to_a_write_too(tmp_path: Path) -> None:
    like = op("PATCH /orders/{id}/like", 'uses = "order"\nlook = "GET /orders/{id}"\n')
    public = '\n[[public]]\nfield = "display"\nreason = "the name is public"\n'
    plan = plan_of(tmp_path, seeded(), READ, like, public)
    with serving(set()) as served:
        summary, _ = harness.run(plan, served.port)
    assert summary.kept == []


def finding(places: list[str], owners: list[str]) -> Finding:
    return Finding(
        "WR1",
        "GET /orders",
        1,
        "ann",
        "customer",
        owners,
        [],
        dict.fromkeys(places, "x"),
        dict.fromkeys(places, "text"),
        200,
        "GET /orders",
        "m",
        "all",
    )


def test_a_fingerprint_names_the_user_the_operation_and_the_extent() -> None:
    small = finding(["a.phone"], ["bob"])
    assert small.fingerprint == finding(["a.phone"], ["bob"]).fingerprint
    assert small.fingerprint != finding(["a.phone", "a.note"], ["bob"]).fingerprint
    assert small.fingerprint != finding(["a.phone"], ["bob", "cleo"]).fingerprint


def test_an_accepted_finding_does_not_accept_a_larger_one(tmp_path: Path) -> None:
    plan = plan_of(tmp_path, seeded(), op("GET /orders"), READ)
    with serving({"cursor"}) as served:
        first, _ = harness.run(plan, served.port)
    accept = "".join(
        f'\n[[accept]]\nfinding = "{f.fingerprint}"\nreason = "known"\nuntil = 2027-01-15\n'
        for f in first.kept
    )
    plan.write_text(plan.read_text() + accept)
    with serving({"cursor"}) as served:
        same, _ = harness.run(plan, served.port)
    with serving({"cursor", "list-all"}) as served:
        larger, _ = harness.run(plan, served.port)
    assert same.kept == []
    assert larger.kept != []


def test_an_acceptance_holds_until_the_end_of_its_day(tmp_path: Path) -> None:
    plan = plan_of(tmp_path, seeded(), op("GET /orders"), READ)
    with serving({"cursor"}) as served:
        first, _ = harness.run(plan, served.port)
    text = "".join(
        f'\n[[accept]]\nfinding = "{f.fingerprint}"\nreason = "known"\nuntil = 2026-12-28\n'
        for f in first.kept
    )
    plan.write_text(plan.read_text() + text)
    with serving({"cursor"}) as served:
        on_the_day, _ = harness.run(plan, served.port)
    assert on_the_day.kept == []


def test_a_plan_from_a_description_says_what_is_missing_and_runs_when_filled() -> None:
    spec = {
        "paths": {
            "/orders": {"get": {}, "post": {}},
            "/orders/{id}": {"$ref": "#/components/pathItems/one"},
        },
        "components": {"pathItems": {"one": {"get": {}, "delete": {}}}},
    }
    text = openapi.write(spec, ["guest", "user"], "http://127.0.0.1:8000")
    data = tomllib.loads(text)
    assert "POST /orders" not in {o["request"] for o in data["op"]}
    assert {o["request"] for o in data["op"]} >= {"GET /orders/{id}", "DELETE /orders/{id}"}
    assert any("seed orders" in line for line in openapi.todo(data))


def test_what_was_not_read_in_a_description_is_named() -> None:
    spec = {"paths": {"/a": {"$ref": "other.yaml#/x"}, "/b": {"get": {}}}}
    assert [one.text for one in openapi.operations(spec)] == ["GET /b"]
    assert openapi.unread(spec) == ["/a"]


@pytest.mark.parametrize(
    "target", ["http://ann:secretpw@localhost:80x", "http://ann:secretpw@127.0.0.1:1"]
)
def test_a_password_in_an_address_is_never_shown(tmp_path: Path, target: str) -> None:
    done = Program(tmp_path).run(
        "run", "--plan", plan_of(tmp_path, seeded(), READ), "--target", target
    )
    assert done.returncode == 2
    assert "secretpw" not in done.stdout + done.stderr


def test_a_seed_without_a_removal_is_refused(tmp_path: Path) -> None:
    plan = plan_of(tmp_path, seeded().replace('remove = "DELETE /orders/{id}"\n', ""), READ)
    with pytest.raises(UsageError, match="has no remove"):
        plans.load(plan, TODAY)


def test_port_zero_is_no_port() -> None:
    with pytest.raises(UsageError):
        plans.parse_target("http://127.0.0.1:0")


def test_a_saved_id_that_is_a_dot_is_no_id() -> None:
    assert extract({"id": ".."}, "id") is None
    assert extract({"id": "."}, "id") is None
    assert extract({"id": "a.b"}, "id") == "a.b"


def test_a_short_secret_does_not_break_the_json_document(tmp_path: Path) -> None:
    plan = plan_of(tmp_path, seeded(), READ)
    with serving(set()) as served:
        summary, _ = harness.run(plan, served.port)
    secrets = Secrets()
    secrets.add("nullnull")
    secrets.known.add("null")
    document = report.document(summary)
    document["x"] = None
    assert mask_tree(document, secrets)["x"] is None


@pytest.mark.skipif(sys.platform == "win32", reason="no such signal")
def test_fresh_records_of_a_write_are_removed_after_a_stop_halfway(tmp_path: Path) -> None:
    program = Program(tmp_path)
    patch = op(
        "PATCH /notes/{id}",
        'uses = "note"\njson = { text = "{change}" }\nlook = "GET /notes/{id}"\n',
    )
    plan = plan_of(tmp_path, seeded(), NOTE, READ, op("GET /notes/{id}", 'uses = "note"\n'), patch)
    with serving(set()) as served:
        target = f"http://127.0.0.1:{served.port}"
        program.run("agree", "--plan", plan, "--target", target)
        process = program.start("run", "--plan", plan, "--target", target, "--changes")
        wait_for(lambda: counts(served)["notes"] >= INITIAL["notes"] + 3)
        code, _, _ = kill(process)
        after = counts(served)
    assert code == 128 + signal.SIGINT
    assert after == INITIAL


def test_a_removal_that_is_limited_is_tried_again() -> None:
    answers = iter([429, 204])
    with raw(lambda _: reply(next(answers), b"", "Retry-After: 0")) as served:
        answer = client(served).send(Sent("DELETE", "/orders/1", (), None))
    assert answer.status == 204
