"""Makes text from files and servers safe to show, and keeps secrets out of it."""

import unicodedata
from urllib.parse import quote, quote_plus, unquote, unquote_plus

HIDDEN = {"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"}
MASK = "***"
SHORTEST_SECRET = 4
SHORTEST_PART = 8


def clean(text: str) -> str:
    """One line, with nothing in it that steers a terminal or hides itself."""
    return "".join(
        f"\\u{{{ord(sign):x}}}"
        if unicodedata.category(sign) in HIDDEN or (sign.isspace() and sign != " ")
        else sign
        for sign in text
    )


class Secrets:
    """Remembers what may not be shown: every value that came from the environment."""

    def __init__(self) -> None:
        self.known: set[str] = set()

    def add(self, text: str) -> None:
        """The whole text, and the parts of it that are long enough to be a secret by themselves."""
        parts = text.replace(";", " ").replace(",", " ").replace("=", " ").split()
        for part in (text, *(one for one in parts if len(one) >= SHORTEST_PART)):
            if len(part) >= SHORTEST_SECRET:
                self.known |= {part, unquote(part), unquote_plus(part), quote(part, safe="")}
                self.known.add(quote_plus(part))

    def hide(self, text: str) -> str:
        """A secret in the text is covered, and so is a text that is part of a secret."""
        for secret in sorted(self.known, key=len, reverse=True):
            text = text.replace(secret, MASK)
        return text

    def show(self, text: str) -> str:
        """What goes to a person or a file: hidden first, and then written out safely."""
        return clean(self.hide(text))
