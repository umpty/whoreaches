"""The faults of the shop are found, the repairs hold, and nothing of the real data is touched."""

import json
import re
from pathlib import Path

import pytest
from tests import harness, shop
from tests.expected import EXPECTED, INITIAL
from tests.harness import EXAMPLE, serving

from whoreaches import report


def counts(served: harness.Served) -> dict[str, int]:
    state = served.shop.state()
    return {key: int(str(state[key])) for key in INITIAL}


def test_there_is_an_expectation_for_every_fault() -> None:
    assert set(EXPECTED) == set(shop.FAULTS)
    assert len(shop.FAULTS) == 15


@pytest.mark.parametrize("fault", shop.FAULTS)
def test_a_fault_is_found_where_it_is_and_nowhere_else(fault: str) -> None:
    with serving({fault}) as served:
        summary, _ = harness.run(EXAMPLE, served.port)
        assert counts(served) == INITIAL
    operation, readers = EXPECTED[fault]
    assert {(f.op, f.reader) for f in summary.kept} == {(operation, name) for name in readers}
    assert report.exit_code(summary) == report.LEAKS
    flagged = {number for (number, _), cell in summary.result.cells.items() if cell.state == "leak"}
    assert {summary.plan.ops[number].text for number in flagged} == {operation}


def test_the_repaired_shop_has_no_finding_and_everything_was_tested() -> None:
    with serving(set()) as served:
        summary, _ = harness.run(EXAMPLE, served.port)
        assert counts(served) == INITIAL
    assert summary.kept == []
    assert report.exit_code(summary) == report.CLEAN
    assert {cell.state for cell in summary.result.cells.values()} == {"ok"}
    assert len(summary.result.cells) == 9 * 4


@pytest.mark.parametrize("quirk", shop.QUIRKS)
def test_a_refusal_that_is_unusual_is_no_fault(quirk: str) -> None:
    with serving({quirk}) as served:
        summary, _ = harness.run(EXAMPLE, served.port)
    assert summary.kept == []
    assert report.exit_code(summary) == report.CLEAN
    assert not any(cell.state == "leak" for cell in summary.result.cells.values())


def test_the_marker_of_a_search_that_the_answer_repeats_is_no_leak() -> None:
    with serving(set()) as served:
        summary, _ = harness.run(EXAMPLE, served.port)
        queries = [path for _, _, path, _ in served.shop.log if path == "/orders/search"]
    assert queries
    assert summary.kept == []


def test_a_list_that_lags_behind_is_waited_for() -> None:
    with serving(set(), lag=0.4) as served:
        summary, _ = harness.run(EXAMPLE, served.port)
    assert summary.kept == []
    assert report.exit_code(summary) == report.CLEAN


def test_the_real_data_is_untouched_and_never_in_the_report() -> None:
    with serving(set(shop.FAULTS)) as served:
        before = served.shop.state()
        summary, _ = harness.run(EXAMPLE, served.port)
        after = served.shop.state()
    assert before == after
    everything = report.text(summary, verbose=True)
    everything += report.dumps(report.document(summary)) + report.dumps(report.sarif(summary, "p"))
    for value in (
        "real@customer.example",
        "+31 6 5550 0001",
        "real data",
        "Real Reviewer",
        "real note",
    ):
        assert value not in everything


def test_without_changes_nothing_but_the_seeds_is_written() -> None:
    with serving(set()) as served:
        summary, _ = harness.run(EXAMPLE, served.port, changes=False)
        written = [(method, path) for _, method, path, _ in served.shop.log if method != "GET"]
    assert {method for method, _ in written} == {"POST", "DELETE"}
    assert {path.split("/")[1] for _, path in written} == {"orders", "notes", "reviews"}
    assert all(not path.startswith("/notes/") or method == "DELETE" for method, path in written)
    assert report.exit_code(summary) == report.NOT_TESTED
    skipped = {summary.plan.ops[number].text for number in summary.result.skipped}
    assert skipped == {"PATCH /notes/{id}", "DELETE /notes/{id}"}


def test_changes_only_touch_records_that_the_run_made() -> None:
    with serving(set(shop.FAULTS)) as served:
        harness.run(EXAMPLE, served.port)
        targets = [
            int(path.rsplit("/", 1)[1])
            for _, method, path, _ in served.shop.log
            if method in {"PATCH", "DELETE"}
        ]
    assert targets
    assert min(targets) > sum(INITIAL.values())


def test_a_wrong_token_is_not_tested_and_never_fine() -> None:
    wrong = {**harness.ENVIRONMENT, "ANN_TOKEN": "a-token-that-is-wrong"}
    with serving(set()) as served:
        summary, _ = harness.run(EXAMPLE, served.port, environment=wrong)
    assert report.exit_code(summary) == report.NOT_TESTED
    states = {
        role: {cell.state for (_, name), cell in summary.result.cells.items() if name == role}
        for role in summary.plan.roles
    }
    assert states["customer"] == {"untested"}
    assert "ann could not make a order: 401" in " ".join(report.reasons(summary))


def test_every_token_wrong_tests_nothing() -> None:
    wrong = dict.fromkeys(harness.ENVIRONMENT, "wrong-token-value")
    with serving(set()) as served:
        summary, _ = harness.run(EXAMPLE, served.port, environment=wrong)
    assert report.exit_code(summary) == report.NOT_TESTED
    assert {cell.state for cell in summary.result.cells.values()} == {"untested"}


def test_a_changed_record_is_seen_by_the_owner_and_not_in_the_answer() -> None:
    with serving({"patch-refused-but-done"}) as served:
        summary, _ = harness.run(EXAMPLE, served.port)
    [finding] = [f for f in summary.kept if f.reader == "ann"]
    assert (finding.check, finding.kind, finding.status) == ("WR2", "changed", 403)


def test_findings_say_where_and_in_which_form() -> None:
    with serving({"cursor", "header-leak", "error-message"}) as served:
        summary, _ = harness.run(EXAMPLE, served.port)
    by_op = {(f.op, f.reader): f for f in summary.kept}
    assert by_op["GET /orders", "ann"].kind == "base64"
    assert "cursor" in by_op["GET /orders", "ann"].places.values()
    order = by_op["GET /orders/{id}", "ann"]
    assert "header x_owner" in order.places.values()
    assert "error" in order.places.values()


def test_a_name_under_a_review_is_public_only_when_the_plan_says_so(tmp_path: Path) -> None:
    text = EXAMPLE.read_text()
    without = tmp_path / "plan.toml"
    without.write_text(text.partition("[[public]]")[0])
    with serving(set()) as served:
        public, _ = harness.run(EXAMPLE, served.port)
        private, _ = harness.run(without, served.port)
    assert public.kept == []
    assert {(f.op, f.reader) for f in private.kept} == {
        ("GET /reviews", name) for name in ("guest", "ann", "bob", "cleo")
    }
    assert {w for f in private.kept for w in f.places} == {"[].display"}
    assert {item[1] for item in public.result.public} == {"[].display"}


def test_an_accepted_finding_is_reported_and_does_not_count(tmp_path: Path) -> None:
    with serving({"guest-read"}) as served:
        first, _ = harness.run(EXAMPLE, served.port)
        [finding] = first.kept
        accept = (
            f'\n[[accept]]\nfinding = "{finding.fingerprint}"\nreason = "known"\n'
            "until = 2027-01-15\n"
        )
        plan = tmp_path / "plan.toml"
        plan.write_text(EXAMPLE.read_text() + accept)
        accepted, _ = harness.run(plan, served.port)
        plan.write_text(EXAMPLE.read_text() + accept.replace("2027-01-15", "2026-12-27"))
        ended, _ = harness.run(plan, served.port)
    assert accepted.kept == []
    assert len(accepted.accepted) == 1
    assert report.exit_code(accepted) == report.CLEAN
    assert "accepted until 2027-01-15" in report.text(accepted)
    assert len(ended.kept) == 1
    assert any("ended on 2026-12-27" in note for note in ended.notes)


def test_json_names_every_cell_and_finding() -> None:
    with serving({"list-all"}) as served:
        summary, _ = harness.run(EXAMPLE, served.port)
    document = json.loads(report.dumps(report.document(summary)))
    assert document["schema"] == 1
    assert document["exit"] == 1
    assert document["roles"] == ["guest", "customer", "support", "admin"]
    [orders] = [op for op in document["operations"] if op["request"] == "GET /orders"]
    assert orders["cells"]["customer"] == {
        "plan": "own",
        "state": "leak",
        "seen": "all",
        "reasons": [],
        "less": [],
    }
    assert {f["reader"] for f in document["findings"]} == {"ann", "bob", "cleo"}


def run_with(quirk: str, plan: Path = EXAMPLE) -> report.Summary:
    with serving({quirk}) as served:
        summary, _ = harness.run(plan, served.port)
        assert counts(served) == INITIAL
    return summary


def states(summary: report.Summary, operation: str) -> dict[str, set[str]]:
    number = [op.text for op in summary.plan.ops].index(operation)
    return {
        role: {
            cell.state
            for (n, name), cell in summary.result.cells.items()
            if n == number and name == role
        }
        for role in summary.plan.roles
    }


def test_a_role_that_is_refused_where_the_plan_allows_it_is_told_and_no_fault() -> None:
    summary = run_with("no-staff-orders")
    assert states(summary, "GET /orders/{id}")["support"] == {"less"}
    assert states(summary, "GET /orders/{id}")["admin"] == {"less"}
    assert summary.kept == []
    assert report.exit_code(summary) == report.CLEAN
    assert "less" in report.table(summary)[1]


def test_an_answer_that_decides_nothing_is_not_tested() -> None:
    summary = run_with("orders-500")
    assert states(summary, "GET /orders/{id}")["customer"] == {"untested"}
    assert report.exit_code(summary) == report.NOT_TESTED
    assert any(
        "the answer was 500, which decides nothing" in why for why in report.reasons(summary)
    )


def test_a_write_that_is_answered_with_an_error_is_not_tested() -> None:
    summary = run_with("patch-500")
    patched = states(summary, "PATCH /notes/{id}")
    assert patched["customer"] == {"untested"}
    assert report.exit_code(summary) == report.NOT_TESTED


def test_a_write_that_changes_nothing_is_told_and_proves_nothing() -> None:
    summary = run_with("patch-ignored")
    patched = states(summary, "PATCH /notes/{id}")
    assert patched["customer"] == {"untested"}
    assert any("no role was seen changing a record" in why for why in report.reasons(summary))
    assert summary.kept == []
    assert summary.result.suspect
    assert report.exit_code(summary) == report.CHANGED


def test_a_record_that_the_owner_cannot_look_at_is_not_tested(tmp_path: Path) -> None:
    plan = tmp_path / "plan.toml"
    plan.write_text("wait = 0\n" + EXAMPLE.read_text())
    with serving({"notes-500"}) as served:
        summary, _ = harness.run(plan, served.port)
        assert counts(served)["notes"] > INITIAL["notes"]
    assert any("not removed" in line for line in summary.result.left_behind)
    for operation in ("GET /notes/{id}", "PATCH /notes/{id}", "DELETE /notes/{id}"):
        assert states(summary, operation)["customer"] == {"untested"}, operation
    reasons = " ".join(report.reasons(summary))
    assert "did not see the marker of" in reasons
    assert "could not look at the new record" in reasons


def test_a_user_who_makes_nothing_is_tested_when_the_data_of_others_shows_that_the_token_works(
    tmp_path: Path,
) -> None:
    plan = tmp_path / "plan.toml"
    plan.write_text(
        EXAMPLE.read_text().replace("[[seed]]", '[[seed]]\nas = ["ann", "bob", "cleo", "root"]')
    )
    with serving(set()) as served:
        summary, _ = harness.run(plan, served.port)
    assert summary.kept == []
    assert {c.state for (_, role), c in summary.result.cells.items() if role == "support"} == {"ok"}


def test_a_user_who_makes_nothing_and_is_always_refused_is_not_tested(tmp_path: Path) -> None:
    plan = tmp_path / "plan.toml"
    plan.write_text(
        EXAMPLE.read_text().replace("[[seed]]", '[[seed]]\nas = ["ann", "bob", "cleo", "root"]')
    )
    wrong = {**harness.ENVIRONMENT, "SAM_TOKEN": "a-token-that-is-wrong"}
    with serving(set()) as served:
        summary, _ = harness.run(plan, served.port, environment=wrong)
    assert report.exit_code(summary) == report.NOT_TESTED
    cells = summary.result.cells.items()
    assert {c.state for (_, role), c in cells if role == "support"} == {"untested"}
    assert {c.state for (_, role), c in cells if role == "admin"} == {"ok"}
    assert any("sam: nothing showed that the credentials" in why for why in report.reasons(summary))


def test_a_record_whose_answer_lacks_a_value_is_removed_and_its_owner_is_not_tested() -> None:
    with serving({"no-team-for-staff"}) as served:
        summary, _ = harness.run(EXAMPLE, served.port)
        assert counts(served) == INITIAL
    assert summary.result.left_behind == []
    assert report.exit_code(summary) == report.NOT_TESTED
    assert any(
        "sam made a order, and the answer has no usable team" in w for w in report.reasons(summary)
    )
    assert summary.kept == []


def test_a_rule_that_nobody_else_could_break_is_not_tested(tmp_path: Path) -> None:
    text = EXAMPLE.read_text().replace("[[seed]]", '[[seed]]\nas = ["ann"]')
    for name in ("bob", "cleo"):
        text = re.sub(rf"\[user\.{name}\].*?\n\n", "", text, flags=re.DOTALL)
    plan = tmp_path / "plan.toml"
    plan.write_text(text)
    with serving(set()) as served:
        summary, _ = harness.run(plan, served.port)
    cells = summary.result.cells.items()
    assert {c.state for (_, role), c in cells if role == "customer"} == {"untested"}
    assert any(
        "customer: nobody else has data that could reach them" in w for w in report.reasons(summary)
    )
    assert report.exit_code(summary) == report.NOT_TESTED


def test_a_role_is_tested_when_one_of_its_users_could_be_reached(tmp_path: Path) -> None:
    plan = tmp_path / "plan.toml"
    plan.write_text(EXAMPLE.read_text().replace("[[seed]]", '[[seed]]\nas = ["ann"]'))
    with serving(set()) as served:
        summary, _ = harness.run(plan, served.port)
    reasons = " ".join(report.reasons(summary))
    assert "nobody else has data" not in reasons
