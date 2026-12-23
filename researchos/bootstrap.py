"""Composition root. Pass plugins explicitly only for tests or offline examples."""

from collections.abc import Iterable
from functools import cache
from importlib import import_module

from .contracts import Plugin, Reply, Request
from .core.config import Settings
from .core.controller import Controller
from .core.providers.base import ModelProvider, provider
from .core.registry import PERMISSIONS, Registry


def _installed():
    for mode in PERMISSIONS:
        name = f"researchos.{mode}"
        try:
            module = import_module(name)
        except ModuleNotFoundError as exc:
            if exc.name != name:
                raise
            continue
        yield module.plugin()


def build(settings: Settings | None = None, *, plugins: Iterable[Plugin] | None = None,
          model: ModelProvider | None = None) -> Controller:
    settings = settings or Settings.load()
    return Controller(settings, Registry(_installed() if plugins is None else plugins),
                      model if model is not None else provider(settings))


@cache
def _default():
    return build()


def handle(request: Request) -> Reply:
    return _default().handle(request)
