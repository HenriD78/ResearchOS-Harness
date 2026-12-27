"""The comparison skill through the real controller, PDF tools and rules. Only the model is scripted."""

import pytest

from examples.reading.demo import write_pdf
from researchos import compare, read
from researchos.bootstrap import build
from researchos.compare.extract import Extraction
from researchos.compare.review import Review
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


def side(**fields):
    return dict.fromkeys(("goal", "setup", "baselines", "limitations", "setting")) | fields


def reviewed(first=None, second=None, points=(), explanation=None, experiment=None):
    return dict(first=first or side(), second=second or side(), points=list(points),
                explanation=explanation, experiment=experiment)


class Model:
    def __init__(self, *replies, review=None):
        self.review, self.reviews = review or reviewed(), []
        """Each reply answers one call: the first paper, the second paper, then a correction."""
        self.replies, self.prompts = list(replies), []

    def generate(self, prompt, schema):
        if schema is Review:
            self.reviews.append(prompt)
            return Review.model_validate(self.review)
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
    assert calls(reply) == TOOLS and calls(reply, "model") == ["ok"] * 3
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


def setting(side, quote="We measure retrieval accuracy with 5-shot prompts on the test split of DemoQA", protocol="5-shot"):
    return dict(passage_id=f"{side}-1", quote=quote, protocol=protocol)


def test_missing_protocol_is_searched_once_and_cited(run):
    model = Model(result(1, 84), result(2, 81, protocol=None), review=reviewed(second=side(setting=setting(2))))
    _, reply = run(model)
    assert reply.answer.verdict == "comparable" and calls(reply) == TOOLS and len(model.reviews) == 1
    # The source of the protocol is cited too.
    assert len(reply.answer.refs) == 3 and "with 5-shot prompts" in reply.answer.markdown


@pytest.mark.parametrize("found", [
    None,
    setting(2, quote="We measure retrieval accuracy with zero-shot prompts", protocol="zero-shot"),  # Not in the paper.
    setting(2, protocol="zero-shot"),  # Contradicts its own quote.
    setting(2, quote="The method reaches 81% accuracy"),  # The quote names no setting.
    setting(1),  # The other paper's passage.
    setting(2, quote="We measure retrieval accuracy with 5-shot prompts"),  # Which dataset?
])
def test_unproven_protocol_stays_missing(run, found):
    _, reply = run(Model(result(1, 84), result(2, 81, protocol=None), review=reviewed(second=side(setting=found))))
    assert reply.status == "insufficient" and "second result: protocol" in reply.answer.markdown
    assert len(reply.answer.refs) == 2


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
    assert app.registry.skills["compare"].version == "7" and "compare" in app.registry.tools


QUOTE = "We measure retrieval accuracy with 5-shot prompts"


def aspect(side, summary="Measures accuracy.", quote=QUOTE):
    return dict(passage_id=f"{side}-1", quote=quote, summary=summary)


def point(statement="Both papers measure accuracy.", contradiction=False, second=QUOTE):
    return dict(contradiction=contradiction, statement=statement, first=dict(passage_id="1-1", quote=QUOTE),
                second=dict(passage_id="2-1", quote=second))


def test_review_is_cited_and_interpretation_is_labelled(run):
    review = reviewed(side(setup=aspect(1)), side(setup=aspect(2)), [point(), point("They disagree.", True)],
                      "The prompts may differ.", "Run both methods with the same prompt.")
    _, reply = run(Model(result(1, 84), result(2, 81), review=review))
    text = reply.answer.markdown
    assert "| Setup | Measures accuracy. [3] | Measures accuracy. [4] |" in text
    assert "| Limitations | not found in the passages | not found in the passages |" in text
    assert "- Agreement: Both papers measure accuracy. [3] [4]" in text and "- Contradiction: They disagree." in text
    assert "(interpretation by the model, not verified)" in text and "(a suggestion, not a result)" in text
    assert len(reply.answer.refs) == 4 and calls(reply) == TOOLS
    assert text.rindex("**Evidence**") > text.rindex("**Suggested experiment**")


@pytest.mark.parametrize("review, hidden", [
    (reviewed(side(goal=aspect(1, "INVENTED", "We show that reflection always helps"))), "INVENTED"),
    (reviewed(side(goal=aspect(1, "INVENTED gain of 40%"))), "INVENTED"),  # The number is not in the quote.
    (reviewed(side(goal=aspect(2, "INVENTED"))), "INVENTED"),  # Evidence from the other paper.
    (reviewed(points=[point("INVENTED", second="They claim the exact opposite here")]), "INVENTED"),
    (reviewed(side(limitations=aspect(1, "INVENTED", "The method reaches 84% accuracy"))), "INVENTED"),
    (reviewed(explanation="INVENTED"), "INVENTED"),  # Nothing to explain.
    (reviewed(side(setup=aspect(1)), experiment="INVENTED: use 900 samples."), "INVENTED"),
])
def test_unsupported_review_text_is_removed(run, review, hidden):
    _, reply = run(Model(result(1, 84), result(2, 81), review=review))
    assert reply.answer.verdict == "comparable" and hidden not in reply.answer.markdown


def test_review_works_without_comparable_scores(run):
    review = reviewed(side(setup=aspect(1)), side(setup=aspect(2)), [point()])
    _, reply = run(Model(None, None, review=review))
    assert reply.status == "insufficient" and calls(reply) == TOOLS[:-1]
    assert "- Agreement: Both papers measure accuracy." in reply.answer.markdown and len(reply.answer.refs) == 2


def test_review_is_skipped_when_a_correction_used_the_last_call(run):
    model = Model(result(1, 84), result(2, 99), result(2, 81))
    _, reply = run(model)
    assert not model.reviews and "Not available" in reply.answer.markdown and reply.answer.verdict == "comparable"
