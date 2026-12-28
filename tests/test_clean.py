from whoreaches.clean import MASK, Secrets, clean


def test_control_characters_and_invisible_ones_are_written_out() -> None:
    assert (
        clean("a\x1b[31mred\x07\n\u202eb\u200bc")
        == "a\\u{1b}[31mred\\u{7}\\u{a}\\u{202e}b\\u{200b}c"
    )
    assert clean("plain text, with spaces") == "plain text, with spaces"
    assert clean("tab\there") == "tab\\u{9}here"


def test_a_secret_is_hidden_in_every_form_it_can_take() -> None:
    secrets = Secrets()
    secrets.add("Bearer abc123/secret+value")
    for text in (
        "abc123/secret+value",
        "abc123%2Fsecret%2Bvalue",
        "abc123/secret value",
        "x Bearer abc123/secret+value y",
    ):
        assert "abc123" not in secrets.hide(text), text
    assert secrets.hide("nothing here") == "nothing here"
    assert MASK in secrets.hide("abc123/secret+value")


def test_short_parts_are_not_taken_for_secrets() -> None:
    secrets = Secrets()
    secrets.add("Bearer abc123def")
    assert secrets.hide("Bearer and more") == "Bearer and more"
    assert "abc123def" not in secrets.show("abc123def\n")
    assert secrets.show("a\nb") == "a\\u{a}b"
