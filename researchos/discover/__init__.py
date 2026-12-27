"""Research & Discovery: rank papers in the local catalog by keyword."""

from pathlib import Path

from researchos.contracts import Plugin

from .catalog import DEFAULT_CORPUS, load_catalog, make_paper_tool
from .search import make_search_tool
from .skill import execute

HERE = Path(__file__).parent


def plugin(corpus_dir: Path = DEFAULT_CORPUS) -> Plugin:
    catalog = load_catalog(corpus_dir)
    return Plugin("discover", HERE / "SKILL.md",
                  {"search": make_search_tool(catalog), "paper": make_paper_tool(catalog)},
                  execute, version="1")
