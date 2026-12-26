"""Fixed v1 tool signatures and permissions, independent of plugin instructions."""

from collections.abc import Iterable
from dataclasses import dataclass
from functools import partial
from types import MappingProxyType

from pydantic import Field, TypeAdapter

from researchos.contracts import Comparison, Finding, Identifier, Paper, Passage, Plugin, Record, Ref
from .config import Settings
from .tools.read import read
from .tools.write import write
from .tools.edit import edit
from .tools.types import Read, Write, Edit, FileContent, FileChange
from .workspace import Workspace

SHARED_TOOLS = ("read", "write", "edit")
PERMISSIONS = MappingProxyType({
    "discover": ("search", "paper") + SHARED_TOOLS,
    "read": ("paper", "passages", "check_refs") + SHARED_TOOLS,
    "compare": ("paper", "passages", "check_refs", "compare") + SHARED_TOOLS,
})


class Search(Record):
    query: Identifier
    limit: int = Field(default=5, gt=0)


class Lookup(Record):
    paper_id: Identifier


class Retrieve(Record):
    paper: Paper
    query: Identifier
    k: int = Field(default=4, gt=0)
    queries: list[Identifier] = Field(default_factory=list, max_length=4)


class Verify(Record):
    refs: list[Ref] = Field(min_length=1)
    passages: list[Passage] = Field(min_length=1)


class Compare(Record):
    left: Finding
    right: Finding


@dataclass(frozen=True)
class Signature:
    owner: str
    args: type[Record]
    result: TypeAdapter


SIGNATURES = {
    "read": Signature("core", Read, TypeAdapter(FileContent)),
    "write": Signature("core", Write, TypeAdapter(FileChange)),
    "edit": Signature("core", Edit, TypeAdapter(FileChange)),
    "search": Signature("discover", Search, TypeAdapter(list[Paper])),
    "paper": Signature("discover", Lookup, TypeAdapter(Paper)),
    "passages": Signature("read", Retrieve, TypeAdapter(list[Passage])),
    "check_refs": Signature("read", Verify, TypeAdapter(bool)),
    "compare": Signature("compare", Compare, TypeAdapter(Comparison)),
}


class Registry:
    def __init__(self, plugins: Iterable[Plugin], workspace: Workspace | None = None):
        self.workspace = workspace or Workspace(Settings())
        skills = {}
        tools = {name: partial(handler, self.workspace)
                 for name, handler in (("read", read), ("write", write), ("edit", edit))}
        for plugin in plugins:
            if plugin.name not in PERMISSIONS or plugin.name in skills or not callable(plugin.execute):
                raise ValueError(f"Unknown, invalid or duplicate skill: {plugin.name}")
            skills[plugin.name] = plugin
            for name, tool in plugin.tools.items():
                if (name not in SIGNATURES or SIGNATURES[name].owner != plugin.name
                        or name in tools or not callable(tool)):
                    raise ValueError(f"Unknown, invalid or duplicate tool: {name}")
                tools[name] = tool
        self.skills = MappingProxyType(skills)
        self.tools = MappingProxyType(tools)
        self._instructions = {}

    def instructions(self, mode: str) -> str:
        if mode not in self._instructions:
            text = self.skills[mode].instructions.read_text(encoding="utf-8").strip()
            if not text:
                raise ValueError("Empty SKILL.md")
            self._instructions[mode] = text
        return self._instructions[mode]
