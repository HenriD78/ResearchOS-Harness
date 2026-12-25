"""One monotonic deadline per synchronous attempt, inherited by async requests."""

from contextlib import contextmanager
from contextvars import ContextVar
from time import monotonic

_expires = ContextVar("expires", default=float("inf"))


def remaining() -> float:
    seconds = _expires.get() - monotonic()
    if seconds <= 0:
        raise TimeoutError
    return seconds


@contextmanager
def until(expires: float):
    token = _expires.set(min(expires, _expires.get()))
    try:
        remaining()
        yield
    finally:
        _expires.reset(token)


def chunks(stream):
    while True:
        remaining()
        data = stream.read(1024 * 1024)
        if not data:
            return
        yield data
