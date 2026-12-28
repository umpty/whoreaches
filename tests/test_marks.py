import base64
import json

import pytest

from whoreaches import marks
from whoreaches.marks import Finder


def mark(owner: str = "ann") -> marks.Mark:
    return marks.make(owner, "order", lambda n: (len(owner) * 7 + 3) % n)


def hits(finder: Finder, body: object, headers: list[tuple[str, str]] | None = None) -> list[str]:
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    return [f"{hit.where}:{hit.kind}" for hit in finder.scan(headers or [], raw)]


def test_a_marker_has_three_forms_that_differ() -> None:
    one, other = marks.make("ann", "order"), marks.make("ann", "order")
    assert one.token != other.token
    assert one.email == f"{one.token}@whoreaches.invalid"
    assert one.phone.startswith("+990")
    assert len(one.digits) == 12


def test_finds_the_marker_in_text_fields() -> None:
    one = mark()
    assert hits(Finder([one]), {"a": [{"b": f"x {one.token} y"}]}) == ["a[0].b:text"]


def test_finds_an_email_and_uppercase() -> None:
    one = mark()
    finder = Finder([one])
    assert hits(finder, {"mail": one.email.upper()}) == ["mail:text"]


def test_finds_the_phone_however_it_is_written() -> None:
    one = mark()
    digits = one.digits
    for text in (
        one.phone,
        f"+{digits[:3]} {digits[3:6]} {digits[6:]}",
        f"({digits[:3]}) {digits[3:6]}-{digits[6:]}",
        f"00{digits}",
        f"tel:{digits[:3]}.{digits[3:6]}.{digits[6:]}",
    ):
        assert hits(Finder([one]), {"phone": text}) == ["phone:digits"], text
    assert hits(Finder([one]), {"phone": int(digits)}) == ["phone:digits"]


@pytest.mark.parametrize("before", range(6))
@pytest.mark.parametrize("encode", [base64.b64encode, base64.urlsafe_b64encode])
def test_finds_the_marker_inside_base64_at_every_position(before: int, encode: object) -> None:
    one = mark()
    assert callable(encode)
    blob = encode(b"p" * before + one.token.encode() + b"tail").decode().rstrip("=")
    assert hits(Finder([one]), {"cursor": blob}) == ["cursor:base64"]


def test_finds_it_after_url_decoding() -> None:
    one = mark()
    assert hits(Finder([one]), {"url": f"/u?mail=%{ord(one.token[0]):02x}{one.token[1:]}"}) == [
        "url:text"
    ]


def test_a_near_miss_is_not_found() -> None:
    one = mark()
    changed = one.token[:-1] + ("a" if one.token[-1] != "a" else "b")
    text = {"a": changed, "b": one.digits[:-1], "c": "+990 12 34"}
    assert hits(Finder([one]), text) == []


def test_finds_it_in_headers_keys_and_plain_bodies() -> None:
    one = mark()
    finder = Finder([one])
    assert hits(finder, {}, [("x-owner", one.email)]) == ["header x_owner:text"]
    assert hits(finder, {one.email: 1}) == ["{key} (key):text"]
    assert hits(finder, f"<p>{one.token}</p>".encode()) == ["body:text"]


def test_tells_the_owner_of_every_marker() -> None:
    ann, bob = mark("ann"), mark("robert")
    found = Finder([ann, bob]).scan([], json.dumps([ann.email, bob.token]).encode())
    assert [hit.mark.owner for hit in found] == ["ann", "robert"]


def test_deep_and_broken_json_does_not_crash() -> None:
    one = mark()
    deep = b"[" * 200_000 + one.token.encode() + b"]" * 200_000
    assert [hit.where for hit in Finder([one]).scan([], deep)] == ["body"]
    assert hits(Finder([one]), b'{"a": "' + one.token.encode()) == ["body:text"]
    assert hits(Finder([one]), b"\xff\xfe" + one.token.encode()) == ["body:text"]


def test_an_answer_with_very_many_hits_is_cut() -> None:
    one = mark()
    found = Finder([one]).scan([], json.dumps({f"k{n}": one.token for n in range(500)}).encode())
    assert len(found) == marks.MOST_HITS


def test_odd_key_names_are_not_repeated() -> None:
    one = mark()
    keys = [
        "a b\x1b[31m",
        "ok_name",
        "line2",
        "9f86d081884c7d659a2feaa0c55ad015",
        "alice@example.org",
        "x" * 40,
        "tok-abcdef",
    ]
    body = {key: {"v": one.token} for key in keys}
    found = Finder([one]).scan([], json.dumps(body).encode())
    shown = [hit.where.removesuffix(".v") for hit in found]
    assert shown == ["{key}", "ok_name", "line2"]
    assert not any(key in " ".join(shown) for key in keys[3:])


def test_paths_are_normalised_for_comparing() -> None:
    assert marks.normal_path("a[3].b[12].c") == "a[].b[].c"
