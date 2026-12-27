"""The baseline is fixed, uses the harness's own tools and limits, and trusts the model."""

import json
from unittest.mock import Mock

import pytest

from evaluation.baseline import Baseline, Output
from examples.v1.fixtures import PAPERS, plugins
from researchos.bootstrap import build
from researchos.contracts import Request, ToolError
from researchos.core.config import Settings
from researchos.core.providers.base import ProviderError


class Model:
    """Returns one scripted output and keeps the prompts."""

    def __init__(self, **changes):
        self.output = dict(status="done", answer="P01 is better.", verdict="comparable", paper_ids=["P01", "P02"],
                           citations=[{"source": "1-1", "quote": "Invented quote"}]) | changes
        self.prompts = []

    def generate(self, prompt, schema):
        assert schema is Output
        self.prompts.append(prompt)
        return Output(**self.output)


@pytest.fixture
def system(tmp_path):
    def create(model, items=None, **settings):
        return Baseline(build(Settings(session_dir=tmp_path / "sessions", **settings),
                              plugins=items or plugins(), model=model))
    return create


def ask(question="Compare retrieval accuracy", papers=("P01", "P02"), **fields):
    return Request(session_id="s", action="plan", question=question, paper_ids=list(papers), **fields)


def steps(reply):
    return [(e.tool or e.kind, e.outcome) for e in reply.events]


def test_shares_the_tools_model_and_limits_of_the_app(tmp_path):
    app = build(Settings(session_dir=tmp_path), plugins=plugins(), model=Model())
    system = Baseline(app)
    assert (system.tools, system.model, system.settings) == (app.registry.tools, app.provider, app.settings)


def test_fixed_sequence_with_one_model_call(system, tmp_path):
    model = Model()
    reply = system(model).answer(ask())
    assert steps(reply) == [("paper", "ok"), ("passages", "ok"), ("paper", "ok"), ("passages", "ok"), ("model", "ok")]
    assert [e.step for e in reply.events] == [1, 2, 3, 4, 5]
    assert reply.status == "done" and reply.plan is None
    assert not (tmp_path / "sessions").exists()
    data = json.loads(model.prompts[0][model.prompts[0].index("{"):])
    assert [p["id"] for p in data["papers"]] == ["P01", "P02"]
    assert {p["source"] for p in data["passages"]} >= {"1-1", "2-1"} and data["failures"] == []


def test_wrong_verdict_and_invented_quote_are_kept(system):
    # The harness refuses this answer: the fixture papers use different splits.
    reply = system(Model()).answer(ask())
    assert reply.answer.verdict == "comparable"
    assert reply.answer.refs[0].quote == "Invented quote"
    assert "Evidence (not checked)" in reply.answer.markdown


def test_unknown_source_stays_visible_without_a_reference(system):
    reply = system(Model(citations=[{"source": "9-9", "quote": "Text"}])).answer(ask())
    assert reply.answer.refs == [] and "unknown source '9-9'" in reply.answer.markdown


def test_question_without_papers_searches_once(system):
    model = Model(verdict=None, citations=[], paper_ids=["P01"])
    reply = system(model).answer(ask("retrieval", papers=()))
    assert steps(reply) == [("search", "ok"), ("model", "ok")]
    assert PAPERS["P01"].title in model.prompts[0]


def test_tool_failure_is_not_retried_and_is_reported_to_the_model(system):
    items = plugins()
    items[0].tools["search"] = search = Mock(side_effect=TimeoutError())
    model = Model(status="insufficient", verdict=None, citations=[], paper_ids=[])
    reply = system(model, items).answer(ask("memory", papers=()))
    assert steps(reply) == [("search", "timeout"), ("model", "ok")]
    search.assert_called_once()
    assert "search failed: timeout" in model.prompts[0] and reply.status == "insufficient"


def test_unknown_paper_does_not_hide_the_other_one(system):
    items = plugins()
    lookup = items[0].tools["paper"]

    def paper(paper_id):
        if paper_id == "P99":
            raise ToolError("NOT_FOUND")
        return lookup(paper_id=paper_id)

    items[0].tools["paper"] = paper
    model = Model(status="needs_input")
    reply = system(model, items).answer(ask(papers=("P99", "P01")))
    assert steps(reply)[:3] == [("paper", "not_found"), ("paper", "ok"), ("passages", "ok")]
    assert "P99: paper failed with not_found" in model.prompts[0]


def test_tool_limit_is_the_harness_limit(system):
    model = Model()
    reply = system(model, max_tool_attempts=2).answer(ask())
    assert steps(reply) == [("paper", "ok"), ("passages", "ok"), ("model", "ok")]
    assert "P02: paper failed with budget_exhausted" in model.prompts[0]


@pytest.mark.parametrize("error, outcome", [
    (ProviderError("503"), "provider_error"), (TimeoutError(), "timeout"), (RuntimeError("secret"), "failed"),
])
def test_model_failure_ends_with_an_error(system, error, outcome):
    model = Mock()
    model.generate.side_effect = error
    reply = system(model).answer(ask())
    assert reply.status == "error" and reply.events[-1].outcome == outcome
    model.generate.assert_called_once()
    assert "secret" not in reply.model_dump_json()


def test_invalid_model_output_is_not_corrected(system):
    model = Mock()
    model.generate.side_effect = lambda prompt, schema: schema.model_validate_json('{"status": "done"}')
    reply = system(model).answer(ask())
    assert reply.status == "error" and reply.events[-1].outcome == "invalid_output"
    model.generate.assert_called_once()


def test_too_much_evidence_stops_before_the_model(system):
    model = Model()
    reply = system(model, context_budget=1001).answer(ask("x" * 4100))
    assert reply.status == "error" and "context budget" in reply.answer.markdown
    assert not model.prompts and all(e.kind == "tool" for e in reply.events)


def test_total_time_limit_applies_to_every_step(system, monkeypatch):
    clock = iter(range(0, 10_000, 100))
    monkeypatch.setattr("researchos.core.deadline.monotonic", lambda: next(clock))
    reply = system(Model()).answer(ask())
    assert reply.status == "error" and {e.outcome for e in reply.events} == {"timeout"}
