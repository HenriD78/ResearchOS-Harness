"""The reading skill through the real controller, with a scripted model."""

import subprocess
import sys

import pytest

pytest.importorskip("pymupdf")

from examples.reading.demo import PAGES, catalog, write_pdf
from researchos import read
from researchos.bootstrap import build
from researchos.contracts import Paper, Request
from researchos.core.config import Settings

GOOD = {"statement": "It reaches 84% accuracy on the test split.", "passage_id": "P01-p2-1",
        "quote": "The method reaches 84% accuracy"}
QUESTION = "What accuracy does the method reach?"


class Model:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.prompts = []

    def generate(self, prompt, schema):
        self.prompts.append(prompt)
        return schema.model_validate(self.replies.pop(0))


def reading(*claims):
    return {"answered": bool(claims), "claims": list(claims)}


@pytest.fixture
def ask(tmp_path):
    pdf = write_pdf(tmp_path / "a.pdf", PAGES)

    def start(*replies, pdf=pdf):
        paper = Paper(id="P01", title="Synthetic", year=2025, abstract="", source_url="", pdf_path=pdf)
        model = Model(*replies)
        harness = build(Settings(session_dir=tmp_path / "sessions"), model=model,
                        plugins=[catalog(paper), read.plugin()])

        def run(question=QUESTION, ids=("P01",)):
            plan = harness.handle(Request(session_id="s", action="plan", mode="read",
                                          question=question, paper_ids=list(ids)))
            assert plan.status == "planned", plan
            return harness.handle(Request(session_id="s", action="run"))
        return run, model
    return start


def tools(reply):
    return [e.tool for e in reply.events if e.kind == "tool"]


def test_answer_cites_the_page_and_the_exact_excerpt(ask):
    run, model = ask(reading(GOOD))
    reply = run()
    assert reply.status == "done"
    ref, = reply.answer.refs
    assert (ref.paper_id, ref.passage_id, ref.page, ref.quote) == (
        "P01", "P01-p2-1", 2, "The method reaches 84% accuracy")
    assert "[1]" in reply.answer.markdown and "PDF page 2" in reply.answer.markdown
    assert tools(reply) == ["paper", "passages", "check_refs"]
    assert "# Deep Paper Understanding" in model.prompts[0] and "P01-p2-1" in model.prompts[0]


def test_shared_quote_is_listed_once(ask):
    run, _ = ask(reading(GOOD, GOOD | {"statement": "The dataset is DemoQA."}))
    reply = run()
    assert len(reply.answer.refs) == 1 and reply.answer.markdown.count("[1]") == 2


@pytest.mark.parametrize("change", [
    {"quote": "The method reaches 99% accuracy"},
    {"passage_id": "P01-p1-1"},
    {"passage_id": "P09-p1-1"},
    {"quote": "accuracy"},
    {"statement": "It reaches 91.5% accuracy."},
    {"statement": "It reaches 3% accuracy."},  # in the passage, but not in the quote
    {"statement": " "},
])
def test_unsupported_claim_is_withheld(ask, change):
    run, _ = ask(reading(GOOD, GOOD | change))
    reply = run()
    assert reply.status == "done" and len(reply.answer.refs) == 1
    assert "Withheld 1 statement" in reply.answer.markdown
    assert "91.5" not in reply.answer.markdown and "99%" not in reply.answer.markdown


def test_table_row_without_columns_is_withheld(ask, tmp_path):
    pdf = write_pdf(tmp_path / "t.pdf", [["Table 1: Success rate (%) by task.", "Method Pick Clean Heat",
                                          "ReAct 92 58 96", "Single 71.0"]])
    row = {"statement": "ReAct reaches 96% on Clean.", "passage_id": "P01-p1-1", "quote": "ReAct 92 58 96"}
    single = {"statement": "Single reaches 71.0%.", "passage_id": "P01-p1-1",
              "quote": "96 Single 71.0"}
    run, _ = ask(reading(row, single), pdf=pdf)
    reply = run("What is the success rate by task?")
    assert reply.status == "done" and [r.quote for r in reply.answer.refs] == ["96 Single 71.0"]


def test_one_repair_attempt_then_success(ask):
    run, model = ask(reading(GOOD | {"quote": "completely invented words"}), reading(GOOD))
    assert run().status == "done"
    assert "completely invented words" in model.prompts[1]


def test_only_invented_quotes_end_as_insufficient(ask):
    bad = reading(GOOD | {"quote": "completely invented words"})
    run, model = ask(bad, bad)
    reply = run()
    assert reply.status == "insufficient" and not reply.answer.refs
    assert "could not produce a verified answer from the retrieved passages" in reply.answer.markdown
    assert len(model.prompts) == 2 and "check_refs" not in tools(reply)


def test_model_can_report_absent_evidence_without_a_retry(ask):
    run, model = ask({"answered": False, "claims": [GOOD]})
    assert run().status == "insufficient" and len(model.prompts) == 1


def test_workspace_labels_resolve_to_exact_sources_in_stream_and_answer():
    import json
    from researchos.contracts import Passage
    from researchos.read.skill import _prompt, preview, preview_draft

    paper_id = "pdf:69c52bc-207b2e-18ebea15a5fafe0c:papers/a.pdf"
    passage = Passage(id=paper_id + "-p2-1", paper_id=paper_id, page=2,
                      text="The method reaches 84% accuracy on the test split.")
    excerpts = [passage]
    prompt = _prompt(QUESTION, "Synthetic", excerpts, [])
    assert '"passage_id": "p2-1"' in prompt
    assert paper_id not in prompt
    claim = {"passage_id": "p2-1", "quote": GOOD["quote"], "statement": GOOD["statement"]}
    raw = json.dumps(reading(claim))
    [(statement, ref)] = preview(raw, QUESTION, excerpts)
    assert statement == GOOD["statement"] and ref.passage_id == passage.id
    draft = preview_draft(raw[:raw.index("test split")], QUESTION, excerpts)
    assert draft and draft[1] == ref
    for bad in (claim | {"passage_id": "p2-9"},
                claim | {"quote": "The method reaches 99% accuracy"}):
        assert preview(json.dumps(reading(bad)), QUESTION, excerpts) == []


@pytest.mark.parametrize("question", ["zebrafish genome", "What does page 99 say?"])
def test_no_passage_means_no_model_call(ask, question):
    run, model = ask()
    reply = run(question)
    assert reply.status == "insufficient" and "No evidence for P01" in reply.answer.markdown
    assert model.prompts == []


def test_unreadable_pdf_reports_no_text(ask, tmp_path):
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"not a pdf")
    run, _ = ask(pdf=bad)
    reply = run()
    assert reply.status == "insufficient" and "NO_TEXT" in reply.answer.markdown


def test_follow_up_keeps_the_paper(ask):
    run, model = ask(reading(GOOD), reading(GOOD))
    run()
    reply = run("Which split was used for accuracy?", ids=())
    assert reply.status == "done" and reply.plan.paper_ids == ["P01"]
    assert QUESTION in model.prompts[1]
    assert GOOD["statement"] in model.prompts[1]
    assert "operation_start" not in model.prompts[1]
    assert tools(reply) == ["paper", "passages", "check_refs"]


def test_restart_follow_up_requires_fresh_evidence(tmp_path):
    pages = [PAGES[0], [PAGES[1][0], "The evaluation dataset is DemoQA. " + PAGES[1][1]]]
    pdf = write_pdf(tmp_path / "demo.pdf", pages)
    paper = Paper(id="P01", title="Synthetic", year=2025, abstract="", source_url="", pdf_path=pdf)
    settings = Settings(session_dir=tmp_path / "sessions")
    items = [catalog(paper), read.plugin()]
    dataset = GOOD | {"statement": "They used DemoQA.", "quote": "The evaluation dataset is DemoQA"}
    model = Model(reading(GOOD), reading(dataset), reading(GOOD))
    run = Request(session_id="study", action="run")

    def ask_after_restart(question):
        controller = build(settings, plugins=items, model=model)
        planned = controller.handle(Request(session_id="study", action="plan", question=question))
        assert planned.status == "planned" and planned.plan.paper_ids == ["P01"]
        return controller.handle(run)

    assert ask_after_restart("/read P01 evaluation").status == "done"
    follow_up = ask_after_restart("What dataset did they use?")
    assert follow_up.status == "done" and follow_up.answer.refs[0].quote == dataset["quote"]
    missing = ask_after_restart("What zebrafish protein did they study?")
    assert missing.status == "insufficient" and not missing.answer.refs
    assert len(model.prompts) == 2
    reply = ask_after_restart("Which split was used for accuracy?")
    assert reply.status == "done" and reply.answer.refs[0].page == 2
    assert len(model.prompts) == 3
    assert tools(reply) == ["paper", "passages", "check_refs"]


def test_offline_demo_shows_success_and_failure():
    out = subprocess.run([sys.executable, "-m", "examples.reading.demo"], check=True,
                         capture_output=True, encoding="utf-8").stdout
    assert "status: done" in out and "status: insufficient" in out
