import datetime
import json
import tomllib
from pathlib import Path

import pytest

from whoreaches import openapi
from whoreaches import plan as plans
from whoreaches.cli import build
from whoreaches.errors import UsageError

TODAY = datetime.date(2026, 12, 28)
SPEC = {
    "security": [{"bearer": []}],
    "paths": {
        "/orders": {"get": {}, "post": {}},
        "/orders/{id}": {
            "get": {},
            "patch": {},
            "delete": {"security": []},
            "parameters": [],
        },
        "/health": {"get": {"security": [{}, {"bearer": []}]}},
        "/a/{x}/b": {"put": {"security": [{"key": []}]}, "trace": {}},
        "no-slash": {"get": {}},
        "/skip": "not an item",
    },
}


def test_security_of_an_operation_replaces_the_one_at_the_top() -> None:
    found = {one.text: one.declared for one in openapi.operations(SPEC)}
    assert found["GET /orders"] == "required"
    assert found["DELETE /orders/{id}"] == "none"
    assert found["GET /health"] == "optional"
    assert found["PUT /a/{x}/b"] == "required"


def test_only_known_methods_of_real_paths_are_listed_in_order() -> None:
    texts = [one.text for one in openapi.operations(SPEC)]
    assert texts == [
        "PUT /a/{x}/b",
        "GET /health",
        "GET /orders",
        "POST /orders",
        "GET /orders/{id}",
        "PATCH /orders/{id}",
        "DELETE /orders/{id}",
    ]


def test_a_file_that_is_no_openapi_file_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "a.json"
    for text in ("[]", '{"paths": []}', "42", "a: [", '{"a": 1}'):
        path.write_text(text)
        with pytest.raises(UsageError):
            openapi.operations(openapi.load(path))
    path.write_bytes(b"{" * (6 * 1024 * 1024))
    with pytest.raises(UsageError, match="larger than 5 MiB"):
        openapi.load(path)
    with pytest.raises(UsageError, match="cannot be read"):
        openapi.load(tmp_path / "missing.json")


def test_yaml_is_read_without_running_anything(tmp_path: Path) -> None:
    path = tmp_path / "a.yaml"
    path.write_text("paths:\n  /a:\n    get: {}\nbad: !!python/object/apply:os.system ['true']\n")
    with pytest.raises(UsageError, match="not a JSON or YAML"):
        openapi.load(path)
    path.write_text("paths:\n  /a:\n    get:\n      security: []\n")
    assert [one.declared for one in openapi.operations(openapi.load(path))] == ["none"]


def test_a_plan_from_init_has_nothing_decided_and_is_a_valid_start() -> None:
    text = openapi.write(SPEC, ["guest", "user", "admin"], "http://127.0.0.1:8000")
    data = tomllib.loads(text)
    assert set(data["user"]) == {"guest", "user-a", "user-b", "admin-a", "admin-b"}
    assert data["user"]["user-a"]["value"] == "Bearer {env:USER_A_TOKEN}"
    assert [seed["name"] for seed in data["seed"]] == ["orders"]
    assert all(set(op["rules"].values()) == {"decide"} for op in data["op"])
    assert len(data["op"]) == 6
    assert [op["declared"] for op in data["op"]][:2] == ["required", "optional"]
    assert "ok" not in text.replace("look", "")
    with pytest.raises(UsageError, match="still has to decide"):
        plans.parse(data, TODAY)


def test_a_plan_from_init_without_a_seed_loads_and_every_operation_is_pending() -> None:
    spec: dict[str, object] = {"paths": {"/a/{id}": {"get": {}, "delete": {}}}}
    data = tomllib.loads(openapi.write(spec, ["guest", "user"], "http://127.0.0.1:1"))
    plan = plans.parse(data, TODAY)
    assert [op.is_decided for op in plan.ops] == [False, False]


def test_no_option_of_init_fills_in_rules_from_the_behaviour() -> None:
    init = build()[1]["init"]
    options = {o for action in init._actions for o in action.option_strings}
    assert options == {"-h", "--help", "--role", "--target"}


def test_the_operations_of_a_file_that_the_plan_does_not_name() -> None:
    spec: dict[str, object] = {
        "paths": {"/orders/{id}": {"get": {}}, "/drafts/{id}": {"delete": {}}, "/x": {"get": {}}}
    }
    covered = ["GET /orders/{oid}", "GET /x?q={marker}"]
    assert openapi.without_rule(spec, covered) == ["DELETE /drafts/{id}"]


def test_an_odd_name_for_a_seed_is_made_plain() -> None:
    assert openapi.seed_name("/v1/Order Items/") == "order-items"
    assert openapi.seed_name("/") == "record"
    assert json.loads(openapi.quoted('a"b\n')) == 'a"b\n'
