from typing import Literal


class Stop(Exception):
    """A controlled stop with a client-safe message."""

    def __init__(self, message: str, status: Literal["needs_input", "insufficient", "error"] = "error"):
        super().__init__(message)
        self.status = status
