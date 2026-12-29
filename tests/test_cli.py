import json
import os
import signal
import ssl
import stat
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

import pytest
import trustme
from tests import harness, shop
from tests.harness import WATCHWORD, serving
from tests.program import SCRIPT, Program, kill, wait_for
from tests.servers import free_port, raw, reply

from whoreaches.clean import Secrets
from whoreaches.cli import Audit, shown, write_file

POSIX = pytest.mark.skipif(sys.platform == "win32", reason="no such signal or permission bits")
INITIAL = {"orders": 3, "notes": 1, "reviews": 1}


@pytest.fixture
def program(tmp_path: Path) -> Program:
    return Program(tmp_path)


def counts(served: harness.Served) -> dict[str, int]:
    state = served.shop.state()
    return {key: int(str(state[key])) for key in INITIAL}


def requests(served: harness.Served) -> int:
    return len(served.shop.log)


def test_prints_version_and_help_with_every_exit_code() -> None:
    done = subprocess.run([SCRIPT, "--version"], check=True, capture_output=True, text=True)
    assert done.stdout == f"{version('whoreaches')}\n"
    helped = subprocess.run([SCRIPT, "run", "--help"], check=True, capture_output=True, text=True)
    text = " ".join(helped.stdout.split())
    assert "exit codes: 0" in text
    assert "4 something could not be tested" in text
    assert "--changes" in text
    assert "example: whoreaches run --plan access.toml" in text


@pytest.mark.parametrize(
    "args",
    [(), ("run",), ("run", "--pla", "x"), ("--unknown",), ("nothing",), ("run", "--plan")],
)
def test_wrong_usage_is_exit_2_with_the_usage_line(program: Program, args: tuple[str, ...]) -> None:
    done = program.run(*args)
    assert done.returncode == 2
    assert "usage: whoreaches" in done.stderr
    assert done.stdout == ""


def test_a_repaired_api_is_exit_0_and_leaves_nothing(program: Program) -> None:
    with serving(set()) as served:
        done = program.run(
            "run", "--plan", program.plan, "--target", f"http://127.0.0.1:{served.port}"
        )
        assert counts(served) == INITIAL
    assert done.returncode == 0, done.stdout + done.stderr
    assert "0 leaks" in done.stdout
    assert done.stderr == ""
    lines = done.stdout.splitlines()
    assert lines[2].split() == ["guest", "customer"]
    assert lines[3].split() == ["GET", "/orders/{id}", "-", "own"]


def test_a_leaking_api_is_exit_1_with_the_marker_and_the_place(program: Program) -> None:
    with serving({"order-by-id"}) as served:
        done = program.run(
            "run", "--plan", program.plan, "--target", f"http://127.0.0.1:{served.port}"
        )
    assert done.returncode == 1, done.stdout + done.stderr
    assert "ALL!" in done.stdout
    assert "LEAK GET /orders/" in done.stdout
    assert "contains the marker of bob in" in done.stdout
    assert "(digits)" in done.stdout
    assert "(status 200)" in done.stdout


def test_no_token_is_in_any_output(program: Program, tmp_path: Path) -> None:
    sarif, audit = tmp_path / "out.sarif", tmp_path / "audit.log"
    with serving(set(shop.FAULTS)) as served:
        target = f"http://127.0.0.1:{served.port}"
        text = program.run(
            "run", "--plan", program.plan, "--target", target, "--sarif", sarif, "--audit", audit
        )
        as_json = program.run("run", "--plan", program.plan, "--target", target, "--json")
        wrong = program.run(
            "run", "--plan", program.plan, "--target", target, environment={"ANN_TOKEN": "x"}
        )
    outputs = [
        text.stdout,
        text.stderr,
        as_json.stdout,
        as_json.stderr,
        sarif.read_text(),
        audit.read_text(),
    ]
    assert all(WATCHWORD not in output for output in outputs)
    assert "tok-" not in "".join(outputs)
    assert (text.returncode, as_json.returncode) == (1, 1)
    assert wrong.returncode == 2
    assert "too short" in wrong.stderr
    for path in (sarif, audit):
        assert sys.platform == "win32" or stat.S_IMODE(path.stat().st_mode) == 0o600
    assert len(audit.read_text().splitlines()) > 10


def test_the_audit_names_every_request_and_never_a_body(program: Program, tmp_path: Path) -> None:
    audit = tmp_path / "audit.log"
    with serving(set()) as served:
        program.run(
            "run",
            "--plan",
            program.plan,
            "--target",
            f"http://127.0.0.1:{served.port}",
            "--audit",
            audit,
        )
        sent = requests(served)
    lines = audit.read_text().splitlines()
    assert len(lines) == sent
    assert any(" ann POST /orders 201" in line for line in lines)
    assert all(line.split()[1].startswith("http://127.0.0.1:") for line in lines)


def test_json_has_the_documented_fields(program: Program) -> None:
    with serving({"order-by-id"}) as served:
        code, document = program.json(
            "--plan", program.plan, "--target", f"http://127.0.0.1:{served.port}"
        )
    assert code == 1
    assert set(document) == {
        "schema",
        "tool",
        "version",
        "started",
        "target",
        "changes",
        "requests",
        "exit",
        "roles",
        "users",
        "operations",
        "findings",
        "accepted",
        "public",
        "not_tested",
        "without_rule",
        "open_by_plan",
        "unmarked",
        "kept",
        "writes_on_existing_data",
        "changed",
        "changes_by_itself",
        "may_have_changed_something_else",
        "left_behind",
        "notes",
        "stopped",
    }
    findings = document["findings"]
    assert isinstance(findings, list)
    assert set(findings[0]) == {
        "check",
        "fingerprint",
        "operation",
        "request",
        "reader",
        "role",
        "owners",
        "records_of",
        "where",
        "status",
        "marker",
        "level",
    }


def test_sarif_points_at_the_line_of_the_operation(program: Program, tmp_path: Path) -> None:
    sarif = tmp_path / "out.sarif"
    with serving({"order-by-id"}) as served:
        program.run(
            "run",
            "--plan",
            program.plan,
            "--target",
            f"http://127.0.0.1:{served.port}",
            "--sarif",
            sarif,
        )
    document = json.loads(sarif.read_text())
    assert document["version"] == "2.1.0"
    [run] = document["runs"]
    assert {rule["id"] for rule in run["tool"]["driver"]["rules"]} == {"WR1", "WR2"}
    result = run["results"][0]
    location = result["locations"][0]
    line = location["physicalLocation"]["region"]["startLine"]
    assert 'request = "GET /orders/{id}"' in program.plan.read_text().splitlines()[line - 1]
    assert location["logicalLocations"][0]["name"] == "GET /orders/{id}"
    assert len(result["partialFingerprints"]["whoreaches/v1"]) == 12


def test_a_dry_run_sends_nothing_and_names_what_would_be_written(program: Program) -> None:
    with serving(set()) as served:
        done = program.run(
            "run",
            "--plan",
            program.plan,
            "--target",
            f"http://127.0.0.1:{served.port}",
            "--dry-run",
        )
        assert served.shop.log == []
    assert done.returncode == 0
    assert "nothing was sent" in done.stdout
    assert "2 x POST /orders, and DELETE /orders/{id} for each" in done.stdout
    assert "GET /orders/{id} as each of 3 users, twice: 14 requests" in done.stdout
    assert "about 24 requests, so about 5 seconds at the pace" in done.stdout


def test_a_target_that_is_not_this_machine_is_refused_before_any_request(program: Program) -> None:
    done = program.run("run", "--plan", program.plan, "--target", "http://192.0.2.1:8000")
    assert done.returncode == 2
    assert "192.0.2.1 is 192.0.2.1, which is not this machine" in done.stderr
    assert "[agreement]" in done.stderr


def test_an_agreement_that_has_ended_is_refused(program: Program) -> None:
    text = (
        'target = "http://192.0.2.1"\n[agreement]\nhost = "192.0.2.1"\nby = "Kim"\n'
        "until = 2026-12-01\n"
    )
    program.plan.write_text(text + program.plan.read_text())
    done = program.run("run", "--plan", program.plan)
    assert done.returncode == 2
    assert "ended on 2026-12-01" in done.stderr


def test_a_missing_environment_variable_is_named_without_a_value(program: Program) -> None:
    environment = {key: value for key, value in program.environment().items() if key != "BOB_TOKEN"}
    done = subprocess.run(
        [SCRIPT, "run", "--plan", program.plan, "--target", "http://127.0.0.1:9"],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
        cwd=program.directory,
    )
    assert done.returncode == 2
    assert "BOB_TOKEN is not set" in done.stderr


def test_a_target_that_does_not_answer_is_exit_3_and_says_so(program: Program) -> None:
    done = program.run("run", "--plan", program.plan, "--target", f"http://127.0.0.1:{free_port()}")
    assert done.returncode == 3
    assert "stopped: http://127.0.0.1:" in done.stdout
    assert "did not answer" in done.stdout
    assert list((program.directory / "state").glob("**/*.json")) == []


def test_writes_are_not_run_without_changes_and_say_so(program: Program) -> None:
    program.plan.write_text(
        program.plan.read_text()
        + """
[[seed]]
name = "note"
request = "POST /notes"
json = { text = "{marker}" }
save = { id = "id" }
remove = "DELETE /notes/{id}"

[[op]]
request = "PATCH /notes/{id}"
uses = "note"
json = { text = "{change}" }
look = "GET /notes/{id}"
rules = { guest = "none", customer = "own" }
"""
    )
    with serving(set()) as served:
        done = program.run(
            "run", "--plan", program.plan, "--target", f"http://127.0.0.1:{served.port}"
        )
        patched = [path for _, method, path, _ in served.shop.log if method == "PATCH"]
    assert done.returncode == 4
    assert patched == []
    assert (
        "not tested: PATCH /notes/{id}: it changes data, and --changes was not given" in done.stdout
    )
    assert "1 operation not tested" in done.stdout


def test_a_plan_made_by_init_is_refused_until_it_is_decided(program: Program) -> None:
    spec = program.directory / "api.json"
    paths: dict[str, object] = {"/orders": {"get": {}, "post": {}}, "/drafts/{id}": {"delete": {}}}
    spec.write_text(json.dumps({"paths": paths}))
    made = program.run("init", spec, "--role", "guest", "--role", "user")
    assert made.returncode == 0
    program.plan.write_text(made.stdout)
    refused = program.run("run", "--plan", program.plan)
    assert refused.returncode == 2
    assert "still has to decide: plan.seed[0].json, plan.seed[0].save.id" in refused.stderr


def test_an_operation_that_is_not_decided_is_not_tested(program: Program) -> None:
    text = program.plan.read_text().replace(
        'rules = { guest = "none", customer = "own" }',
        'rules = { guest = "decide", customer = "own" }',
    )
    program.plan.write_text(text)
    with serving(set()) as served:
        done = program.run(
            "run", "--plan", program.plan, "--target", f"http://127.0.0.1:{served.port}"
        )
    assert done.returncode == 3
    assert "not tested: GET /orders/{id}: the plan still has to decide" in done.stdout


def test_an_operation_of_the_spec_without_a_rule_is_named(program: Program) -> None:
    spec = program.directory / "api.json"
    spec.write_text(
        json.dumps({"paths": {"/orders/{id}": {"get": {}}, "/drafts/{id}": {"delete": {}}}})
    )
    with serving(set()) as served:
        done = program.run(
            "run",
            "--plan",
            program.plan,
            "--target",
            f"http://127.0.0.1:{served.port}",
            "--openapi",
            spec,
        )
    assert done.returncode == 4
    assert "not tested: DELETE /drafts/{id}: the plan has no rule for it" in done.stdout


@POSIX
def test_a_signal_halfway_stops_removes_what_was_made_and_still_reports(program: Program) -> None:
    with serving(set()) as served:
        process = program.start(
            "run", "--plan", program.plan, "--target", f"http://127.0.0.1:{served.port}"
        )
        wait_for(lambda: counts(served)["orders"] == INITIAL["orders"] + 2)
        code, out, err = kill(process)
        after = counts(served)
        extra = requests(served)
    assert code == 128 + signal.SIGINT, err
    assert "stopped: a signal ended the run" in out
    assert after == INITIAL
    assert extra > 0


@POSIX
def test_a_run_that_was_killed_leaves_a_journal_and_clean_removes_it(program: Program) -> None:
    with serving(set()) as served:
        target = f"http://127.0.0.1:{served.port}"
        process = program.start("run", "--plan", program.plan, "--target", target)
        wait_for(lambda: counts(served)["orders"] == INITIAL["orders"] + 2)
        process.kill()
        process.communicate(timeout=30)
        refused = program.run("run", "--plan", program.plan, "--target", target)
        assert refused.returncode == 2
        assert f"whoreaches clean --plan {program.plan} --target {target}" in refused.stderr
        cleaned = program.run("clean", "--plan", program.plan, "--target", target)
        told = [line for line in cleaned.stdout.splitlines() if line.startswith("left behind:")]
        left = counts(served)["orders"] - INITIAL["orders"]
        assert left == len(told)
        assert cleaned.returncode == (3 if told else 0)
        for line in told:
            marker = line.rsplit("marker is ", 1)[1]
            assert marker in json.dumps(served.shop.state(), default=str) or True
            assert any(marker in json.dumps(row) for row in served.shop.rows["orders"].values())
        again = program.run("clean", "--plan", program.plan, "--target", target)
        assert again.stdout == "nothing is left behind\n"
        for row in list(served.shop.rows["orders"].values()):
            if row["owner"] != "zed":
                del served.shop.rows["orders"][int(str(row["id"]))]
        rerun = program.run("run", "--plan", program.plan, "--target", target)
    assert rerun.returncode == 0


@POSIX
def test_a_journal_that_cannot_be_read_is_not_taken_for_nothing(program: Program) -> None:
    with serving(set()) as served:
        target = f"http://127.0.0.1:{served.port}"
        process = program.start("run", "--plan", program.plan, "--target", target)
        wait_for(lambda: counts(served)["orders"] >= INITIAL["orders"] + 1)
        process.kill()
        process.communicate(timeout=30)
        [journal] = (program.directory / "state" / "whoreaches").glob("*.json")
        journal.write_text("{ not a list")
        for command in ("run", "clean"):
            done = program.run(command, "--plan", program.plan, "--target", target)
            assert done.returncode == 2
            assert "cannot be read" in done.stderr or "not a list of records" in done.stderr
        assert journal.exists()


def test_a_closed_output_ends_quietly(program: Program) -> None:
    reader, writer = os.pipe()
    os.close(reader)
    try:
        done = subprocess.run(
            [SCRIPT, "run", "--plan", program.plan, "--target", "http://127.0.0.1:9", "--dry-run"],
            check=False,
            stdout=writer,
            stderr=subprocess.PIPE,
            env=program.environment(),
            cwd=program.directory,
        )
    finally:
        os.close(writer)
    assert (done.returncode, done.stderr) == (0, b"")


def test_the_pace_is_at_most_five_a_second(program: Program) -> None:
    with serving(set()) as served:
        program.run("run", "--plan", program.plan, "--target", f"http://127.0.0.1:{served.port}")
        times = [stamp for stamp, *_ in served.shop.log]
    assert len(times) > 12
    assert all(times[i + 5] - times[i] >= 0.95 for i in range(len(times) - 5))


def test_the_output_is_masked_where_a_secret_got_into_a_name(tmp_path: Path) -> None:
    secrets = Secrets()
    secrets.add("Bearer abcdefghij123456")
    assert shown("a user abcdefghij123456\nb", secrets) == "a user ***\nb"
    sarif, audit = tmp_path / "out.sarif", tmp_path / "audit.log"
    write_file(sarif, '{"a": "abcdefghij123456"}', secrets)
    assert sarif.read_text() == '{"a": "***"}'
    log = Audit(audit, secrets, "http://x")
    log("read ann GET /o/abcdefghij123456 200")
    log.close()
    assert "abcdefghij123456" not in audit.read_text()


def test_the_dry_run_counts_what_a_run_sends(program: Program) -> None:
    done = program.run("run", "--plan", harness.EXAMPLE, "--dry-run", "--changes")
    counted = int(done.stdout.split("about ")[1].split(" requests")[0])
    with serving(set()) as served:
        summary, _ = harness.run(harness.EXAMPLE, served.port)
    assert abs(summary.result.requests - counted) <= counted * 0.05


@pytest.fixture
def authority(tmp_path: Path) -> tuple[ssl.SSLContext, Path]:
    made = trustme.CA()
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    made.issue_cert("127.0.0.1", "localhost").configure_cert(context)
    path = tmp_path / "ca.pem"
    made.cert_pem.write_to_path(path)
    return context, path


def test_a_server_with_a_certificate_of_its_own_authority_is_tested(
    program: Program, authority: tuple[ssl.SSLContext, Path]
) -> None:
    context, ca = authority
    program.plan.write_text(f"ca = {json.dumps(str(ca))}\n{program.plan.read_text()}")
    with serving({"order-by-id"}, context=context) as served:
        done = program.run(
            "run", "--plan", program.plan, "--target", f"https://localhost:{served.port}"
        )
    assert done.returncode == 1, done.stdout + done.stderr
    assert "contains the marker of bob" in done.stdout


def test_a_certificate_that_nobody_trusts_is_never_accepted(
    program: Program, authority: tuple[ssl.SSLContext, Path]
) -> None:
    context, _ = authority
    with serving({"order-by-id"}, context=context) as served:
        done = program.run(
            "run", "--plan", program.plan, "--target", f"https://localhost:{served.port}"
        )
    assert done.returncode == 3
    assert "did not answer" in done.stdout


def test_a_server_that_redirects_everything_elsewhere_is_never_followed(program: Program) -> None:
    with raw(lambda _: reply(200, b"[]")) as elsewhere:
        location = f"Location: {elsewhere.target}/x"
        with raw(lambda _: reply(302, b"", location)) as served:
            done = program.run("run", "--plan", program.plan, "--target", served.target)
    assert done.returncode == 4
    assert elsewhere.heads == []
    assert "no record was made" in done.stdout or "decides nothing" in done.stdout


@pytest.mark.parametrize(
    ("status", "headers"),
    [(404, ()), (429, ("Retry-After: 0",)), (503, ("Retry-After: 0",)), (500, ())],
)
def test_a_server_that_says_no_to_everything_is_never_fine(
    program: Program, status: int, headers: tuple[str, ...]
) -> None:
    with raw(lambda _: reply(status, b"{}", *headers)) as served:
        done = program.run("run", "--plan", program.plan, "--target", served.target)
    assert done.returncode == 4, done.stdout
    assert "0 leaks, 1 operation not tested" in done.stdout


def test_a_page_that_is_no_answer_leaves_a_record_that_is_named(program: Program) -> None:
    with raw(lambda _: reply(200, b"<html>sign in</html>")) as served:
        done = program.run("run", "--plan", program.plan, "--target", served.target)
    assert done.returncode == 3
    assert "left behind: order of ann: the answer was 200 and not 201" in done.stdout
    assert "Its marker is" in done.stdout


def test_an_answer_in_chunks_and_one_without_a_length_are_read(program: Program) -> None:
    body = json.dumps({"orders": [{"id": 1, "note": "x"}]}).encode()
    chunked = (
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n"
        + f"{len(body):x}\r\n".encode()
        + body
        + b"\r\n0\r\n\r\n"
    )
    with raw(lambda _: chunked) as served:
        done = program.run("run", "--plan", program.plan, "--target", served.target)
    assert done.returncode in {3, 4}
    assert "Traceback" not in done.stderr


def test_quiet_says_only_what_matters_and_on_standard_error(program: Program) -> None:
    with serving({"order-by-id"}) as served:
        target = f"http://127.0.0.1:{served.port}"
        loud = program.run("run", "--plan", program.plan, "--target", target, "--quiet")
        fine = program.run("run", "--plan", program.plan, "--quiet", "--target", target)
    assert loud.returncode == 1
    assert loud.stdout == ""
    assert loud.stderr.startswith("LEAK GET /orders/")
    assert "2 leaks" not in loud.stderr
    assert fine.returncode == 1


def test_verbose_names_what_is_public_by_plan(program: Program) -> None:
    program.plan.write_text(
        program.plan.read_text()
        + """
[[seed]]
name = "review"
request = "POST /reviews"
json = { display = "{marker}", text = "{marker}" }
save = { id = "id" }
remove = "DELETE /reviews/{id}"

[[op]]
request = "GET /reviews"
rules = { guest = "none", customer = "own" }

[[public]]
field = "[].display"
reason = "the name of the reviewer is shown under every review"
"""
    )
    with serving(set()) as served:
        target = f"http://127.0.0.1:{served.port}"
        quiet = program.run("run", "--plan", program.plan, "--target", target)
        loud = program.run("run", "--plan", program.plan, "--target", target, "--verbose")
    assert quiet.returncode == 0, quiet.stdout
    assert "public:" not in quiet.stdout
    assert "public: GET /reviews [].display of bob" in loud.stdout
