import socket
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Timer
from typing import Protocol, runtime_checkable

from pydantic import BaseModel

from ..config import Settings

# Isolate token counts across simultaneous client threads.
usage: ContextVar[tuple[int | None, int | None]] = ContextVar("usage", default=(None, None))
finish_reason: ContextVar[str | None] = ContextVar("finish_reason", default=None)


@contextmanager
def bounded_connection(connection, remaining):
    """Interrupt even a continuous HTTP stream when its absolute deadline expires."""
    timer = None
    try:
        connection.connect()
        sock = connection.sock

        def interrupt():
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        timer = Timer(remaining(), interrupt)
        timer.daemon = True
        timer.start()
        try:
            yield
        finally:
            # Shutdown can surface as EOF, a truncated response or a socket error.
            remaining()
    finally:
        if timer is not None:
            timer.cancel()
        connection.close()


class ModelProvider(Protocol):
    def generate[T: BaseModel](self, prompt: str, schema: type[T]) -> T: ...


@runtime_checkable
class StreamingProvider(ModelProvider, Protocol):
    def generate_stream[T: BaseModel](self, prompt: str, schema: type[T],
                                      on_text: Callable[[str], None]) -> T: ...


class ProviderError(Exception):
    """Only raise with a safe, fixed diagnostic."""


def provider(settings: Settings) -> ModelProvider:
    if settings.provider == "gemini":
        from .gemini import Gemini
        return Gemini(settings)
    from .ollama import Ollama
    return Ollama(settings)
