"""Offline discovery tests. No PDFs, network or model are required."""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from researchos import discover
from researchos.bootstrap import build
from researchos.contracts import Answer, Paper, Plan, Request, ToolError
from researchos.core.config import Settings
from researchos.core.registry import PERMISSIONS, SHARED_TOOLS
from researchos.discover.catalog import load_catalog, make_paper_tool
from researchos.discover.search import make_search_tool, matched_terms
from researchos.discover.skill import EMPTY, execute

ENTRIES = [
    {"id": "P01", "title": "Memory for language agents", "year": 2023,
     "abstract": "We study retrieval over long contexts.", "source_url": "https://example.org/1",
     "pdf_path": "pdfs/p01.pdf"},
    {"id": "P02", "title": "Dense retrieval at scale", "year": 2021,
     "abstract": "An index for open-domain question answering.", "source_url": "https://example.org/2",
     "pdf_path": "pdfs/p02.pdf"},
    {"id": "P03", "title": "Tool use in language models", "year": 2023,
     "abstract": "Agents call external tools. Memory is not studied.", "source_url": "https://example.org/3",
     "pdf_path": "pdfs/p03.pdf"},
]


def write_manifest(folder: Path, entries) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "manifest.json").write_text(json.dumps({"papers": entries}), encoding="utf-8")
    return folder


@pytest.fixture
def corpus(tmp_path):
    return write_manifest(tmp_path / "corpus", ENTRIES)


class FakeContext:
    def __init__(self, tools):
        self.tools = tools
        self.calls = []

    def call(self, name, **args):
        self.calls.append((name, args))
        return self.tools[name](**args)

    def generate(self, prompt, schema, *, optional=False):
        raise AssertionError("Discovery must not call a model.")


def plan(question):
    return Plan(mode="discover", question=question, allowed_tools=list(PERMISSIONS["discover"]))


def test_plugin_registers_exactly_the_discovery_tools(corpus):
    item = discover.plugin(corpus)
    assert item.name == "discover" and item.version == "1"
    assert item.instructions.is_file() and item.instructions.read_text(encoding="utf-8").strip()
    assert set(item.tools) == set(PERMISSIONS["discover"]) - set(SHARED_TOOLS) == {"search", "paper"}


def test_ranking_is_deterministic(corpus):
    search = make_search_tool(load_catalog(corpus))
    first = [p.id for p in search(query="memory retrieval language")]
    assert first == [p.id for p in search(query="memory retrieval language")]
    # Scores: P01 = 3 + 3 + 1 (title, title, abstract), P03 = 3 + 1, P02 = 3.
    assert first == ["P01", "P03", "P02"]


def test_ties_break_by_year_then_id(tmp_path):
    base = {"abstract": "", "source_url": "", "pdf_path": "x.pdf"}
    entries = [{**base, "id": "B", "title": "Agents", "year": 2020},
               {**base, "id": "A", "title": "Agents", "year": 2020},
               {**base, "id": "C", "title": "Agents", "year": 2024}]
    search = make_search_tool(load_catalog(write_manifest(tmp_path, entries)))
    assert [p.id for p in search(query="agents")] == ["C", "A", "B"]


def test_title_match_outweighs_abstract_match(corpus):
    search = make_search_tool(load_catalog(corpus))
    # "memory" is in P01's title and only in P03's abstract.
    assert [p.id for p in search(query="memory")] == ["P01", "P03"]
    # "retrieval" is in P02's title and only in P01's abstract, despite P01 being newer.
    assert [p.id for p in search(query="retrieval")] == ["P02", "P01"]


def test_limit_and_empty_results(corpus):
    search = make_search_tool(load_catalog(corpus))
    assert [p.id for p in search(query="memory retrieval language", limit=1)] == ["P01"]
    assert search(query="quantum chromodynamics") == []
    assert search(query="") == []
    assert search(query="   ") == []
    assert search(query="find the papers about") == []
    assert search(query="memory", limit=0) == []
    assert search(query="memory", limit=-3) == []


def test_matched_terms_are_sorted_and_scoped_to_the_paper(corpus):
    catalog = load_catalog(corpus)
    assert matched_terms(catalog["P01"], "Retrieval MEMORY for agents and robots") == [
        "agents", "memory", "retrieval"]
    assert matched_terms(catalog["P02"], "memory") == []


def test_manifest_deduplicates_ids_and_resolves_paths(tmp_path):
    duplicate = {**ENTRIES[0], "title": "Duplicate entry"}
    folder = write_manifest(tmp_path / "corpus", [ENTRIES[0], duplicate, ENTRIES[1]])
    catalog = load_catalog(folder)
    assert list(catalog) == ["P01", "P02"]
    assert catalog["P01"].title == "Memory for language agents"
    assert catalog["P01"].pdf_path == folder / "pdfs" / "p01.pdf"


@pytest.mark.parametrize("pdf_path", ["../outside.pdf", "/etc/paper.pdf", ""])
def test_manifest_rejects_paths_outside_the_corpus(tmp_path, pdf_path):
    folder = write_manifest(tmp_path / "corpus", [{**ENTRIES[0], "pdf_path": pdf_path}])
    with pytest.raises(ValueError):
        load_catalog(folder)


def test_manifest_rejects_invalid_records(tmp_path):
    with pytest.raises(ValueError):
        load_catalog(write_manifest(tmp_path / "a", [{**ENTRIES[0], "extra": 1}]))
    with pytest.raises(ValueError):
        load_catalog(write_manifest(tmp_path / "b", [{**ENTRIES[0], "year": "recent"}]))


def test_missing_manifest_gives_an_empty_catalog(tmp_path):
    item = discover.plugin(tmp_path / "missing")
    assert item.tools["search"](query="memory") == []
    with pytest.raises(ToolError) as error:
        item.tools["paper"](paper_id="P01")
    assert error.value.code == "NOT_FOUND"


def test_paper_lookup(corpus):
    paper = make_paper_tool(load_catalog(corpus))
    found = paper(paper_id="P02")
    assert isinstance(found, Paper) and found.id == "P02" and found.year == 2021
    with pytest.raises(ToolError) as error:
        paper(paper_id="UNKNOWN")
    assert error.value.code == "NOT_FOUND"


def test_execute_renders_matches(corpus):
    ctx = FakeContext(discover.plugin(corpus).tools)
    answer = execute(plan("memory retrieval"), ctx)
    assert isinstance(answer, Answer)
    assert ctx.calls == [("search", {"query": "memory retrieval", "limit": 5})]
    assert answer.paper_ids == ["P01", "P02", "P03"]
    lines = answer.markdown.splitlines()
    assert lines[0] == "| ID | Title | Year | Matched terms |"
    assert lines[2] == "| P01 | Memory for language agents | 2023 | memory, retrieval |"
    assert lines[3] == "| P02 | Dense retrieval at scale | 2021 | retrieval |"
    assert answer.refs == [] and answer.verdict is None


def test_execute_without_matches(corpus):
    ctx = FakeContext(discover.plugin(corpus).tools)
    answer = execute(plan("quantum chromodynamics"), ctx)
    assert answer == Answer(markdown=EMPTY, paper_ids=[])


def test_shipped_corpus_manifest_has_twelve_valid_papers_and_pdfs():
    catalog = load_catalog(Path(__file__).parents[2] / "corpus")
    assert list(catalog) == [f"P{i:02d}" for i in range(1, 13)]
    for paper in catalog.values():
        assert isinstance(paper, Paper)
        assert paper.pdf_path.suffix == ".pdf"
        assert paper.pdf_path.is_file() and paper.pdf_path.stat().st_size > 0


def test_controller_plans_then_runs_discovery(corpus, tmp_path):
    model = Mock()
    controller = build(Settings(session_dir=tmp_path / "sessions"), plugins=[discover.plugin(corpus)],
                       model=model)
    planned = controller.handle(Request(session_id="s", action="plan", question="/research memory"))
    assert planned.status == "planned" and not any(e.kind == "tool" for e in planned.events)
    reply = controller.handle(Request(session_id="s", action="run"))
    assert reply.status == "done" and reply.answer.paper_ids == ["P01", "P03"]
    assert [e.tool for e in reply.events if e.kind == "tool"] == ["search"]
    model.generate.assert_not_called()
