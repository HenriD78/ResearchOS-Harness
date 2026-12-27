"""The comparison skill through the real controller, PDF tools and rules. Only the model is scripted."""

import pytest

from examples.reading.demo import write_pdf
from researchos import compare, read
from researchos.bootstrap import build
from researchos.compare.extract import Extraction
from researchos.contracts import Request
from researchos.core.catalog import pdf_id
from researchos.core.config import Settings

QUESTION = "Compare the retrieval accuracy"
TOOLS = ["paper", "paper", "passages", "passages", "check_refs", "compare"]


def page(value, split="test"):
    return [["3 Evaluation", f"We measure retrieval accuracy with 5-shot prompts on the {split} split of DemoQA. "
                             f"The method reaches {value}% accuracy."]]


def result(side, value, **changes):
    return dict(passage_id=f"{side}-1", quote=f"The method reaches {value}% accuracy", value=value, unit="%",
                metric="accuracy", dataset="DemoQA", split="test", protocol="5-shot") | changes


class Model:
    def __init__(self, *replies):
        """Each reply answers one call: the first paper, the second paper, then a correction."""
        self.replies, self.prompts = list(replies), []

    def generate(self, prompt, schema):
        assert schema is Extraction
        self.prompts.append(prompt)
        return Extraction.model_validate({"result": self.replies.pop(0)})


@pytest.fixture
def run(tmp_path):
    def execute(model, right=page(81), **settings):
        folder = tmp_path / "workspace"
        folder.mkdir()
        write_pdf(folder / "left.pdf", page(84))
        write_pdf(folder / "right.pdf", right)
        app = build(Settings(session_dir=tmp_path / "sessions", retrieval="bm25", **settings),
                    plugins=[read.plugin(), compare.plugin()], model=model, workspace=folder, workspace_pdfs=True)
        ids = [pdf_id(app.registry.workspace, name) for name in ("left.pdf", "right.pdf")]
        planned = app.handle(Request(session_id="s", action="plan", mode="compare", question=QUESTION, paper_ids=ids))
        assert planned.status == "planned" and not model.prompts
        assert not any(e.kind in ("tool", "model") for e in planned.events)
        return app, app.handle(Request(session_id="s", action="run"))
    return execute


def calls(reply, kind="tool"):
    return [e.tool if kind == "tool" else e.outcome for e in reply.events if e.kind == kind]


def test_matching_conditions_give_a_cited_comparison(run):
    _, reply = run(Model(result(1, 84), result(2, 81)))
    assert reply.status == "done" and reply.answer.verdict == "comparable"
    assert calls(reply) == TOOLS and calls(reply, "model") == ["ok", "ok"]
    text = reply.answer.markdown
    assert "| | left | right |" in text and "| Result | 84% [1] | 81% [2] |" in text
    assert "3 percentage points higher" in text and "Notes" not in text
    assert [r.paper_id for r in reply.answer.refs] == reply.plan.paper_ids
    assert text.rpartition("**Evidence**")[2].count("PDF page 1") == 2


def test_different_split_blocks_the_ranking(run):
    model = Model(result(1, 84), result(2, 81, split="validation"))
    _, reply = run(model, right=page(81, "validation"))
    assert reply.status == "done" and reply.answer.verdict == "incompatible"
    assert calls(reply) == TOOLS
    assert "split (test vs validation)" in reply.answer.markdown and "higher" not in reply.answer.markdown


def test_completed_run_is_replayed_without_new_calls(run):
    model = Model(result(1, 84), result(2, 81))
    app, reply = run(model)
    assert app.handle(Request(session_id="s", action="run")) == reply and len(model.prompts) == 2


def test_missing_result_is_insufficient_without_a_correction(run):
    model = Model(result(1, 84), None)
    _, reply = run(model)
    assert reply.status == "insufficient" and len(model.prompts) == 2
    assert calls(reply) == TOOLS[:-1]
    assert reply.answer.verdict == "insufficient" and len(reply.answer.refs) == 1
    assert "| Result | 84% [1] | not found |" in reply.answer.markdown
    assert "No verified result for the second paper." in reply.answer.markdown


def test_unstated_condition_is_insufficient(run):
    _, reply = run(Model(result(1, 84), result(2, 81, protocol=None)))
    assert reply.status == "insufficient" and calls(reply) == TOOLS
    assert "second result: protocol" in reply.answer.markdown and len(reply.answer.refs) == 2


def test_rejected_result_gets_one_correction(run):
    model = Model(result(1, 84), result(2, 99), result(2, 81))
    _, reply = run(model)
    assert reply.answer.verdict == "comparable" and calls(reply) == TOOLS
    assert len(model.prompts) == 3 and "failed these checks" not in model.prompts[1]
    assert "the quote is not in passage 2-1" in model.prompts[2] and '"1-1"' not in model.prompts[2]


def test_only_one_correction_when_both_results_are_rejected(run):
    model = Model(result(1, 98), result(2, 99), result(1, 84))
    _, reply = run(model)
    assert reply.status == "insufficient" and len(model.prompts) == 3
    assert "| Result | 84% [1] | not found |" in reply.answer.markdown


def test_invented_score_never_reaches_the_answer(run):
    model = Model(result(1, 84), result(2, 99), result(2, 99))
    _, reply = run(model)
    assert reply.status == "insufficient" and len(model.prompts) == 3
    assert "99" not in reply.answer.markdown and "compare" not in calls(reply)


def test_correction_respects_the_model_budget(run):
    model = Model(result(1, 84), result(2, 99))
    _, reply = run(model, max_model_calls=2)
    assert reply.status == "insufficient" and len(model.prompts) == 2


def test_no_verified_result_makes_no_citation_check(run):
    _, reply = run(Model(None, None))
    assert reply.status == "insufficient" and calls(reply) == TOOLS[:4]


def test_each_prompt_contains_the_skill_and_one_paper(run):
    model = Model(result(1, 84), result(2, 81))
    run(model)
    assert "# Scientific Comparison" in model.prompts[0]
    assert '"1-1"' in model.prompts[0] and '"2-1"' not in model.prompts[0]
    assert '"2-1"' in model.prompts[1] and '"1-1"' not in model.prompts[1]
    # The second call looks for the same dataset and metric, never for the same protocol or split.
    assert "is about: DemoQA, accuracy. Prefer" in model.prompts[1] and "is about" not in model.prompts[0]


def test_search_reaches_the_results_section(run):
    # Many passages repeat the question's words. The score is in a section that does not.
    topic = [[f"{n} Background", f"Retrieval accuracy matters. We compare retrieval accuracy, part {n}."]
             for n in range(1, 9)]
    score = [["9 Results", "On the test split of DemoQA with 5-shot prompts, the method reaches 81% exact match."]]
    model = Model(result(1, 84), None)
    run(model, right=topic + score)
    assert "the method reaches 81% exact match" in model.prompts[1]


def test_plugin_is_installed_by_default(tmp_path):
    app = build(Settings(session_dir=tmp_path), model=Model())
    assert app.registry.skills["compare"].version == "5" and "compare" in app.registry.tools
