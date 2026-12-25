"""Composition root. Pass plugins explicitly only for tests or offline examples."""

from collections.abc import Iterable
from functools import cache
from importlib import import_module
from pathlib import Path

from .contracts import Plugin, Reply, Request
from .core.config import Settings
from .core.controller import Controller
from .core.events import Observer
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
          model: ModelProvider | None = None, workspace: Path | str | None = None,
          workspace_pdfs: bool = False) -> Controller:
    settings = settings or Settings.load()
    if workspace is not None:
        settings = settings.model_copy(update={"workspace_dir": Path(workspace)})
    folder = Workspace(settings, explicit=workspace is not None)
    settings = settings.model_copy(update={"workspace_dir": folder.root, "session_dir": folder.session_dir})
    plugins = _installed() if plugins is None else plugins
    if workspace_pdfs:
        from .core.catalog import with_workspace_pdfs
        plugins = with_workspace_pdfs(list(plugins), folder)
    return Controller(settings, Registry(plugins, folder),
                      model if model is not None else provider(settings))


def build_cli(settings: Settings | None = None, *, workspace: Path | None = None,
              demo: bool = False) -> Controller:
    if demo:
        from .demo import OfflineModel, plugins

        settings = settings or Settings.load()
        settings = settings.model_copy(update={"session_dir": settings.session_dir / "demo"})
        return build(settings, workspace=workspace, plugins=plugins(), model=OfflineModel())
    return build(settings, workspace=workspace, workspace_pdfs=True)


@cache
def _default():
    return build()


def handle(request: Request, *, on_event: Observer | None = None) -> Reply:
    return _default().handle(request, on_event=on_event)
