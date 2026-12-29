"""Everything the README shows is read or run."""

import datetime
import json
import re
import tomllib
from pathlib import Path

from tests import harness
from tests.harness import serving
from tests.program import Program

from whoreaches import plan as plans
from whoreaches import report
from whoreaches.cli import build

ROOT = Path(__file__).parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")
OUTPUT = (ROOT / "docs" / "output.md").read_text(encoding="utf-8")
TODAY = datetime.date(2026, 12, 28)
NOTE = """
[[seed]]
name = "note"
request = "POST /notes"
json = { text = "{marker}" }
save = { id = "id" }
remove = "DELETE /notes/{id}"
"""


def blocks(language: str) -> list[str]:
    found = re.findall(rf"^( *)```{language}\n(.*?)^ *```", README, re.MULTILINE | re.DOTALL)
    return [re.sub(rf"^{margin}", "", text, flags=re.MULTILINE) for margin, text in found]


def test_the_plan_of_the_readme_runs_on_the_shop(tmp_path: Path) -> None:
    plan = tmp_path / "access.toml"
    plan.write_text(blocks("toml")[0])
    with serving(set()) as served:
        done = Program(tmp_path).run(
            "run", "--plan", plan, "--target", f"http://127.0.0.1:{served.port}"
        )
    assert done.returncode == 0, done.stdout + done.stderr


def test_the_plan_of_the_readme_finds_a_leak_of_the_shop(tmp_path: Path) -> None:
    plan = tmp_path / "access.toml"
    plan.write_text(blocks("toml")[0])
    with serving({"list-all"}) as served:
        done = Program(tmp_path).run(
            "run", "--plan", plan, "--target", f"http://127.0.0.1:{served.port}"
        )
    assert done.returncode == 1
    assert "GET /orders" in done.stdout


def test_every_other_example_of_the_plan_is_a_good_piece_of_one() -> None:
    base = tomllib.loads(blocks("toml")[0] + NOTE)
    extra = [tomllib.loads(text) for text in blocks("toml")[1:]]
    assert len(extra) == 6
    for piece in extra:
        merged = {key: base.get(key) for key in base}
        for key, value in piece.items():
            if key in {"op", "public", "accept", "known"}:
                merged[key] = [*(merged.get(key) or []), *value]
            elif key == "agreement":
                merged["target"] = "https://staging.example.com"
                merged[key] = value
        roles = {role for op in piece.get("op", []) for role in op["rules"]}
        users = dict(base["user"])
        users |= {
            role: {"role": role, "header": "Authorization", "value": "{env:" + role.upper() + "_T}"}
            for role in roles - {"guest", "customer"}
        }
        for op in merged.get("op") or []:
            op["rules"] = {
                role: op["rules"].get(role, "none") for role in {"guest", "customer", *roles}
            }
        merged["user"] = users
        plans.parse(merged, TODAY)


def test_the_example_plan_is_the_one_of_the_tests() -> None:
    assert plans.load(harness.EXAMPLE, TODAY).roles == ("guest", "customer", "support", "admin")


def test_names_every_key_and_option() -> None:
    for key in (
        "target",
        "rate",
        "timeout",
        "wait",
        "contact",
        "ca",
        "agreement",
        "user.<name>",
        "seed",
        "op",
        "public",
        "accept",
        "role",
        "team",
        "header",
        "value",
        "anonymous",
        "name",
        "request",
        "json",
        "body",
        "headers",
        "save",
        "remove",
        "as",
        "remove_as",
        "rules",
        "uses",
        "look",
        "declared",
        "field",
        "reason",
        "finding",
        "until",
        "known",
        "status",
        "makes_nothing",
        "existing",
        "unmarked",
        "kept",
    ):
        assert f"`{key}`" in README, key
    assert "[user.ann]" in README
    for command, one in build()[1].items():
        for action in one._actions:
            for option in action.option_strings:
                if option not in {"-h", "--help"}:
                    assert f"`{option}" in README, (command, option)
    for level in ("none", "own", "team", "all", "decide"):
        assert f"`{level}`" in README
    for code in range(5):
        assert f"| {code} |" in README


def test_the_json_document_is_described_in_every_field() -> None:
    with serving({"list-all", "patch-other"}) as served:
        summary, _ = harness.run(harness.EXAMPLE, served.port)
    document = json.loads(report.dumps(report.document(summary)))
    for name in document:
        assert f"`{name}`" in OUTPUT, name
    for finding in document["findings"]:
        for name in (*finding, *finding["where"][0]):
            assert f"`{name}`" in OUTPUT, name
    for operation in document["operations"]:
        for name in (*operation, *operation["cells"]["customer"]):
            assert f"`{name}`" in OUTPUT, name
