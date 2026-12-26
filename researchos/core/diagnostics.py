"""Opt-in request-local captures for the development runner."""

from contextlib import contextmanager
from contextvars import ContextVar

_captures: ContextVar[list | None] = ContextVar("diagnostic_captures", default=None)


@contextmanager
def capture():
    entries = []
    token = _captures.set(entries)
    try:
        yield entries
    finally:
        _captures.reset(token)


def record(stage: str, **data):
    entries = _captures.get()
    if entries is not None:
        entries.append({"stage": stage, **data})
