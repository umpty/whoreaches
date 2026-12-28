"""What can go wrong for a reason that the user can act on."""


class StopError(Exception):
    """The run cannot go on, with the reason for the user."""


class UsageError(StopError):
    """The file or the command asks for something that cannot or may not be done."""


class Interrupted(BaseException):
    """A signal asked the program to end, and a request boundary was reached."""

    def __init__(self, number: int) -> None:
        super().__init__("interrupted")
        self.number = number
