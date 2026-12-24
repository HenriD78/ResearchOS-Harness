"""Composition root. Pass plugins explicitly only for tests or offline examples."""

from collections.abc import Iterable
from functools import cache
from importlib import import_module
from pathlib import Path

from .contracts import Plugin, Reply, Request
from .core.config import Settings
from .core.controller import Controller
from .core.providers.base import ModelProvider, provider
from .core.registry import PERMISSIONS, Registry
from .core.workspace import Workspace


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
          model: ModelProvider | None = None, workspace: Path | str | None = None) -> Controller:
    settings = settings or Settings.load()
    if workspace is not None:
        settings = settings.model_copy(update={"workspace_dir": Path(workspace)})
    folder = Workspace(settings, explicit=workspace is not None)
    settings = settings.model_copy(update={"workspace_dir": folder.root, "session_dir": folder.session_dir})
    return Controller(settings, Registry(_installed() if plugins is None else plugins, folder),
                      model if model is not None else provider(settings))


@cache
def _default():
    return build()


def handle(request: Request) -> Reply:
    return _default().handle(request)
