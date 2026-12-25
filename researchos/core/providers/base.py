from collections.abc import Callable
from contextvars import ContextVar
from typing import Protocol, runtime_checkable

from pydantic import BaseModel

from ..config import Settings

# Isolate token counts across simultaneous client threads.
usage: ContextVar[tuple[int | None, int | None]] = ContextVar("usage", default=(None, None))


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
