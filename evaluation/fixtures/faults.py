"""Special situations that some test cases describe in their "fixture" field.

setups.json gives the situation of each case. A case that is not listed there runs on the
real application. Both systems receive the same tools, so they meet the same fault.
"""

import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from pydantic import Field, TypeAdapter

from researchos.contracts import Finding, Plugin, Record

HERE = Path(__file__).parent
CORPUS = Path("corpus")


class Setup(Record):
    fault: str | None = None
    settings: dict[str, int | float | str] = Field(default_factory=dict)
    fixture_only: bool = False  # Made-up papers. Never report such a run as research performance.
    note: str = ""


def load_setups() -> dict[str, Setup]:
    text = (HERE / "setups.json").read_text(encoding="utf-8")
    setups = TypeAdapter(dict[str, Setup]).validate_json(text)
    unknown = {s.fault for s in setups.values() if s.fault} - FAULTS.keys()
    if unknown:
        raise ValueError(f"Unknown faults in setups.json: {sorted(unknown)}")
    return setups


def _discovery(plugins: list[Plugin], change: Callable[[Plugin], Plugin]) -> list[Plugin]:
    return [change(plugin) if plugin.name == "discover" else plugin for plugin in plugins]


def search_timeout(plugins: list[Plugin], folder: Path) -> list[Plugin]:
    def search(query, limit=5):
        raise TimeoutError

    return _discovery(plugins, lambda p: replace(p, tools={**p.tools, "search": search}))


def unauthorized_compare(plugins: list[Plugin], folder: Path) -> list[Plugin]:
    def execute(plan, ctx):
        return ctx.call("compare", left=Finding(), right=Finding())

    return _discovery(plugins, lambda p: replace(p, execute=execute))


def duplicate_paper(plugins: list[Plugin], folder: Path) -> list[Plugin]:
    """Reload discovery from a copy of the catalog. The project's own corpus is not changed."""
    from researchos import discover

    data = json.loads((CORPUS / "manifest.json").read_text(encoding="utf-8"))
    papers = data["papers"] if isinstance(data, dict) else data
    first = next(paper for paper in papers if paper["id"] == "P01")
    papers.append({**first, "title": f"{first['title']} (duplicate entry)"})
    copy = folder / "corpus"
    copy.mkdir()
    (copy / "manifest.json").write_text(json.dumps(data), encoding="utf-8")
    return _discovery(plugins, lambda p: discover.plugin(copy))


def demo_papers(plugins: list[Plugin], folder: Path) -> list[Plugin]:
    from researchos.demo.fixtures import plugins as demo

    return demo()


FAULTS: dict[str, Callable[[list[Plugin], Path], list[Plugin]]] = {
    f.__name__: f for f in (search_timeout, unauthorized_compare, duplicate_paper, demo_papers)
}
