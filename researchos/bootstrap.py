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


def _installed(settings):
    for mode in PERMISSIONS:
        name = f"researchos.{mode}"
        try:
            module = import_module(name)
        except ModuleNotFoundError as exc:
            if exc.name != name:
                raise
            continue
        if mode == "read":
            from .evidence.semantic import Retriever

            yield module.plugin(retriever=Retriever(settings))
        else:
            yield module.plugin()


def build(settings: Settings | None = None, *, plugins: Iterable[Plugin] | None = None,
          model: ModelProvider | None = None, workspace: Path | str | None = None,
          workspace_pdfs: bool | None = None) -> Controller:
    return _build(settings, plugins, model, workspace, workspace_pdfs, demo=False)


def _build(settings, plugins, model, workspace, workspace_pdfs, *, demo):
    settings = Settings.model_validate(settings) if settings is not None else Settings.load()
    if workspace is not None:
        settings = settings.model_copy(update={"workspace_dir": Path(workspace)})
    folder = Workspace(settings, explicit=workspace is not None, demo=demo)
    settings = settings.model_copy(update={"workspace_dir": folder.root, "session_dir": folder.session_dir})
    if workspace_pdfs is None:
        workspace_pdfs = plugins is None
    plugins = _installed(settings) if plugins is None else plugins
    if workspace_pdfs:
        from .core.catalog import with_workspace_pdfs
        plugins = with_workspace_pdfs(list(plugins), folder)
    return Controller(settings, Registry(plugins, folder),
                      model if model is not None else provider(settings))


def build_cli(settings: Settings | None = None, *, workspace: Path | None = None,
              demo: bool = False) -> Controller:
    if demo:
        from .demo import OfflineModel, plugins

        return _build(settings, plugins(), OfflineModel(), workspace, workspace_pdfs=False, demo=True)
    return build(settings, workspace=workspace)


@cache
def _default():
    return build()


def handle(request: Request, *, on_event: Observer | None = None) -> Reply:
    return _default().handle(request, on_event=on_event)
