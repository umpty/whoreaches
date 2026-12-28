import datetime
import tomllib
from pathlib import Path

import pytest
from tests.harness import EXAMPLE

from whoreaches import plan as plans
from whoreaches.errors import UsageError

TODAY = datetime.date(2026, 12, 28)
USERS = """
[user.guest]
role = "guest"
anonymous = true

[user.ann]
role = "customer"
header = "Authorization"
value = "Bearer {env:ANN_TOKEN}"
"""
SEED = """
[[seed]]
name = "order"
request = "POST /orders"
json = { note = "{marker}" }
save = { id = "id" }
remove = "DELETE /orders/{id}"
"""
OP = """
[[op]]
request = "GET /orders/{id}"
uses = "order"
rules = { guest = "none", customer = "own" }
"""


FULL = f"{USERS}{SEED}{OP}"


def parse(text: str) -> plans.Plan:
    return plans.parse(tomllib.loads(text), TODAY)


def refused(text: str) -> str:
    with pytest.raises(UsageError) as caught:
        parse(text)
    return str(caught.value)


def test_the_example_is_a_good_plan() -> None:
    plan = plans.load(EXAMPLE, TODAY)
    assert plan.roles == ("guest", "customer", "support", "admin")
    assert len(plan.ops) == 9
    assert 'request = "GET /orders/{id}"' in EXAMPLE.read_text().splitlines()[plan.ops[0].line - 1]
    assert plan.environment == (
        "ANN_TOKEN",
        "BOB_TOKEN",
        "CLEO_TOKEN",
        "ROOT_TOKEN",
        "SAM_TOKEN",
    )


def test_a_small_plan_is_read() -> None:
    plan = parse(f'target = "http://localhost:8000/api"\n{USERS}{SEED}{OP}')
    assert plan.target is not None
    assert plan.target.text == "http://localhost:8000/api"
    assert plan.users[0].is_anonymous
    assert plan.ops[0].level("customer") == "own"
    assert plan.ops[0].is_decided


def test_an_unknown_key_is_refused_everywhere() -> None:
    assert "the key colour" in refused(f"colour = 1\n{USERS}")
    assert "the key team2" in refused(
        USERS.replace("anonymous = true", 'anonymous = true\nteam2 = "x"')
    )
    assert "the key reason2" in refused(
        f"{USERS}{SEED}{OP}" + '[[public]]\nfield = "a"\nreason = "x"\nreason2 = 1\n'
    )


def test_a_secret_has_to_come_from_the_environment() -> None:
    assert "from the environment" in refused(USERS.replace("{env:ANN_TOKEN}", "hunter2hunter2"))
    assert "needs header and value" in refused(USERS.replace('header = "Authorization"\n', ""))
    assert "is not allowed" in refused(USERS.replace('"Authorization"', '"Host"'))


def test_a_place_to_decide_in_a_user_or_a_seed_stops_the_plan() -> None:
    seed = SEED.replace('remove = "DELETE /orders/{id}"', 'remove = "decide"')
    assert "still has to decide: plan.seed[0].remove" in refused(f"{USERS}{seed}{OP}")
    many = SEED.replace('"POST /orders"', '"decide"').replace('"{marker}"', '"decide"')
    assert "plan.seed[0].request, plan.seed[0].json.note" in refused(f"{USERS}{many}")


def test_a_place_to_decide_in_an_operation_is_allowed_and_marked() -> None:
    op = OP.replace('own" }', 'decide" }')
    assert not parse(f"{USERS}{SEED}{op}").ops[0].is_decided
    uses = OP.replace('uses = "order"', 'uses = "decide"')
    assert not parse(f"{USERS}{SEED}{uses}").ops[0].is_decided


def test_every_role_needs_a_rule_and_only_known_levels_count() -> None:
    assert "no rule for customer" in refused(
        f"{USERS}{SEED}" + OP.replace(', customer = "own"', "")
    )
    assert "names admin" in refused(
        f"{USERS}{SEED}" + OP.replace('"own" }', '"own", admin = "all" }')
    )
    assert "none, own, team or all" in refused(f"{USERS}{SEED}" + OP.replace('"own"', '"most"'))


@pytest.mark.parametrize(
    "request_text",
    ["GET orders", "TRACE /x", "GET /a b", "GET //evil.example/x", "GET /x#y", "GET", "get /x"],
)
def test_a_request_has_to_be_a_method_and_a_path(request_text: str) -> None:
    text = OP.replace('"GET /orders/{id}"', f'"{request_text}"')
    assert "is not a method and a path" in refused(f"{USERS}{SEED}{text}")


def test_a_placeholder_has_to_be_known_here() -> None:
    assert "{nothing}" in refused(f"{USERS}{SEED}" + OP.replace("{id}", "{nothing}"))
    assert "{id}" in refused(f"{USERS}" + SEED.replace('"{marker}"', '"{id}"') + OP)
    assert "environment variable" in refused(f"{USERS}{SEED}" + OP.replace("{id}", "{env:lower}"))


def test_headers_cannot_change_the_request_itself() -> None:
    for name in ("Host", "Content-Length", "Transfer-Encoding", "Connection", "User-Agent"):
        text = OP + f'headers = {{ "{name}" = "x" }}\n'
        assert "not allowed" in refused(f"{USERS}{SEED}{text}")
    assert "one line" in refused(f"{USERS}{SEED}" + OP + 'headers = { A = "a\\nb" }\n')


def test_an_operation_that_writes_needs_a_seed_and_a_look() -> None:
    write = OP.replace('"GET /orders/{id}"', '"PATCH /orders/{id}"')
    assert "how the owner looks" in refused(f"{USERS}{SEED}{write}")
    plain = write.replace('uses = "order"\n', "").replace("/{id}", "")
    assert "which seed it uses" in refused(f"{USERS}{SEED}{plain}")
    assert "not a method and a path" in refused(f"{USERS}{SEED}{write}" + 'look = "PATCH /x"\n')


def test_the_same_operation_twice_is_refused() -> None:
    assert "twice" in refused(f"{USERS}{SEED}{OP}{OP}")


def test_the_target_is_a_host_and_nothing_else() -> None:
    for bad in (
        "localhost:8000",
        "ftp://x",
        "http://u:p@x",
        "http://x?a=1",
        "http://x/%2e",
        "http://",
    ):
        with pytest.raises(UsageError):
            plans.parse_target(bad)
    assert plans.parse_target("https://[::1]:9/a/").text == "https://[::1]:9/a"


def test_an_agreement_is_at_most_a_year_ahead_and_says_who() -> None:
    top = 'target = "http://shop.example"\n[agreement]\nhost = "Shop.Example"\nby = "Kim"\n'
    plan = parse(f"{top}until = 2027-03-31\n{FULL}")
    assert plan.agreement == plans.Agreement("shop.example", "Kim", datetime.date(2027, 3, 31))
    assert "more than a year" in refused(f"{top}until = 2028-03-31\n{USERS}")
    assert "who agreed" in refused(top.replace('"Kim"', '" "') + f"until = 2027-03-31\n{FULL}")
    assert "needs until" in refused(f"{top}\n{FULL}")


def test_limits_have_a_ceiling() -> None:
    assert parse(f"rate = 5\n{FULL}").limits.rate == 5.0
    assert "from 0.1 to 5" in refused(f"rate = 6\n{FULL}")
    assert "from 0.1 to 5" in refused(f"rate = 0\n{FULL}")
    assert "wrong kind" in refused(f"rate = true\n{FULL}")


def test_a_roles_cannot_mix_anonymous_and_signed_in_users() -> None:
    assert "mixes" in refused(
        USERS.replace('role = "customer"', 'role = "guest"')
        + SEED
        + OP.replace('rules = { guest = "none", customer = "own" }', 'rules = { guest = "none" }')
    )


def test_a_seed_may_only_name_users_who_can_own() -> None:
    assert "who cannot own" in refused(f"{USERS}{SEED}" + 'as = ["guest"]\n' + OP)
    assert "who cannot own" in refused(f"{USERS}{SEED}" + 'as = ["nobody"]\n' + OP)


def test_a_plan_that_is_not_toml_or_too_large_or_missing(tmp_path: Path) -> None:
    broken = tmp_path / "a.toml"
    broken.write_text("target = \n")
    with pytest.raises(UsageError, match="not a valid TOML"):
        plans.load(broken, TODAY)
    broken.write_bytes(b"\xff\xfe")
    with pytest.raises(UsageError, match="not a valid TOML"):
        plans.load(broken, TODAY)
    broken.write_text("#" * (1024 * 1024 + 1))
    with pytest.raises(UsageError, match="larger than 1 MiB"):
        plans.load(broken, TODAY)
    with pytest.raises(UsageError, match="cannot be read"):
        plans.load(tmp_path / "missing.toml", TODAY)


def test_names_with_odd_characters_are_not_users() -> None:
    assert "not usable" in refused(USERS + '[user."a b"]\nrole = "x"\nanonymous = true\n')


def test_values_are_escaped_where_they_are_put_in_a_path() -> None:
    values = {"id": "a/b?c d", "marker": "x"}
    assert plans.fill("/o/{id}?q={marker}", values, {}, escape=True) == "/o/a%2Fb%3Fc%20d?q=x"
    assert plans.fill("{env:A}", {}, {"A": "t"}, escape=False) == "t"
    assert plans.normal("/orders/{id}?q={marker}") == "/orders/{}"


def test_a_plan_that_is_nested_too_deeply_is_refused_and_no_crash(tmp_path: Path) -> None:
    path = tmp_path / "deep.toml"
    path.write_text("x = " + "[" * 100_000 + "]" * 100_000 + "\n")
    with pytest.raises(UsageError, match="nested too deeply"):
        plans.load(path, TODAY)
    shallow = "[" * 40 + "]" * 40
    assert "nested more than 32" in refused(
        f"{USERS}{SEED}" + OP.replace("[[op]]", "[[op]]\njson = " + shallow)
    )
    assert plans.depth({"a": [{"b": [1]}]}) == 4
    assert plans.depth("text") == 0


def test_a_placeholder_needs_a_value_where_it_is_used() -> None:
    assert "{marker}" in refused(
        f"{USERS}{SEED}" + OP.replace('uses = "order"\n', "").replace("{id}", "?q={marker}")
    )
    assert "{change}" in refused(f"{USERS}{SEED}" + OP.replace("{id}", "{id}?c={change}"))
    write = (
        OP.replace('"GET /orders/{id}"', '"PATCH /orders/{id}"')
        + 'look = "GET /orders/{id}?c={change}"\njson = { a = "{change}" }\n'
    )
    assert parse(f"{USERS}{SEED}{write}").ops[0].request.is_write


def test_a_plan_without_operations_tests_nothing_and_is_refused() -> None:
    assert "no operations" in refused(f"{USERS}{SEED}")
