"""An explicitly selected workspace PDF can satisfy a reading plan's paper lookup."""

from dataclasses import replace

from researchos.contracts import Paper, Plugin, ToolError

from .events import Stop
from .workspace import Workspace


def pdf_id(workspace: Workspace, relative: str) -> str:
    """Bind selection to the path and file version without reading PDF content at plan time."""
    target = workspace.path(relative)
    if target.suffix.lower() != ".pdf" or not target.is_file():
        raise Stop("Select an existing PDF inside this workspace.")
    info = target.stat()
    # shortcut: metadata identity relies on POSIX ctime, use content hashing if weak timestamps matter.
    return f"pdf:{info.st_ino:x}-{info.st_size:x}-{info.st_mtime_ns:x}-{info.st_ctime_ns:x}:{relative}"


def pdf_name(paper_id: str) -> str | None:
    prefix, _, relative = paper_id.partition(":")
    if prefix == "pdf":
        return relative.partition(":")[2] or None
    return None


def checked_pdf_name(workspace: Workspace, paper_id: str) -> str | None:
    """Resolve a local selection only while it still identifies the same file version."""
    relative = pdf_name(paper_id)
    if relative is None:
        return None
    try:
        if pdf_id(workspace, relative) == paper_id:
            return relative
    except (Stop, OSError):
        pass
    raise Stop("PDF changed or selection is outdated. Select it with /pdf and submit the question again.", "needs_input")


def with_workspace_pdfs(plugins: list[Plugin], workspace: Workspace) -> list[Plugin]:
    """Keep installed catalog tools available. Recheck paths even after paper replay."""
    installed = {plugin.name: plugin for plugin in plugins}
    if len(installed) != len(plugins):
        raise ValueError("Duplicate skill in workspace configuration.")
    reader = installed.get("read")
    if reader is None:
        return plugins
    discovery = installed.get("discover")

    def lookup(paper_id):
        relative = checked_pdf_name(workspace, paper_id)
        if not relative:
            if discovery:
                return discovery.tools["paper"](paper_id=paper_id)
            raise ToolError("NOT_FOUND")
        path = workspace.path(relative)
        # Local files have no catalog metadata. Year zero is never shown as a publication date.
        return Paper(id=paper_id, title=path.stem.strip() or path.name, year=0, abstract="",
                     source_url="", pdf_path=path)

    def passages(paper, query, k=4, queries=None):
        if pdf_name(paper.id) and lookup(paper.id) != paper:
            raise Stop("PDF no longer matches the selected paper.")
        extra = {"queries": queries} if queries else {}
        return reader.tools["passages"](paper=paper, query=query, k=k, **extra)

    def unavailable(plan, ctx):
        raise Stop("Discovery is unavailable.")

    if discovery is None:
        # The controller also requires search before it can plan discovery.
        discovery_adapter = Plugin("discover", reader.instructions, {"paper": lookup},
                                   unavailable, version="workspace-1")
    else:
        discovery_adapter = replace(discovery, tools={**discovery.tools, "paper": lookup},
                                    version=discovery.version + "+workspace-1")
    installed["discover"] = discovery_adapter
    installed["read"] = replace(reader, tools={**reader.tools, "passages": passages})
    return list(installed.values())
