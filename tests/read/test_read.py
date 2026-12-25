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
    assert (ref.paper_id, ref.page, ref.quote) == ("P01", 2, "The method reaches 84% accuracy")
    assert ref.passage_id.startswith("P01-p2-1@") and ref.passage_id not in model.prompts[0]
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
    single = {"statement": "Single reaches 71.0.", "passage_id": "P01-p1-1",
              "quote": "96 Single 71.0"}
    run, _ = ask(reading(row, single, single | {"statement": "Single reaches 71.0%."}), pdf=pdf)
    reply = run("What is the success rate by task?")
    assert "71.0%" not in reply.answer.markdown and "Withheld 2" in reply.answer.markdown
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
    passage = Passage(id=paper_id + "-p2-1@" + "a" * 32, paper_id=paper_id, page=2,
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


@pytest.mark.parametrize("source,reported,valid", [
    ("84%", "99%", False), ("84%", "84 percent", True), ("84 percent", "84 %", True),
    ("−3%", "+3%", False), ("−3%", "3%", False), ("−3%", "- 3 %", True),
    ("71.0", "71.0%", False), ("71.0", "71.0 kg", False), ("71.0%", "71.0", False),
    ("90", "$90", False), ("90", "90 €", False),
    ("90 ms", "90 s", False), ("90 ms", "90 milliseconds", True),
    ("90 ms", "0.09 seconds", False), ("90 ms", "90ms", True),
    ("0.84%", "84%", False), ("1.5e−3 s", "1.5e+3 s", False),
])
def test_quantity_checks_in_previews_and_answer(source, reported, valid):
    import json
    from unittest.mock import Mock
    from researchos.contracts import Passage, Plan
    from researchos.read.skill import Reading, execute, preview, preview_draft

    text = f"The result was {source}."
    claim = {"passage_id": "p", "quote": text, "statement": f"They report {reported} in testing."}
    raw = json.dumps(reading(claim))
    question = f"Did they report {reported}?"
    passages = [Passage(id="p", paper_id="P01", page=1, text=text)]
    draft = preview_draft(raw[:raw.index("testing")], question, passages)
    assert bool(draft) == valid
    assert bool(preview(raw, question, passages)) == valid
    ctx = Mock()
    ctx.call.side_effect = [Mock(id="P01", title="Test"), passages, True]
    ctx.generate.return_value = Reading.model_validate(reading(claim))
    answer = execute(Plan(mode="read", question=question, paper_ids=["P01"]), ctx)
    assert bool(answer.refs) == valid
    assert ctx.generate.call_count == (1 if valid else 2)
    if not valid:
        assert answer.verdict == "insufficient" and reported not in answer.markdown


def test_question_number_is_withheld_then_corrected(ask):
    run, model = ask(reading(GOOD | {"statement": "Accuracy was 99%."}), reading(GOOD))
    reply = run("Was accuracy 99%?")
    assert reply.status == "done" and "99%" not in reply.answer.markdown
    assert len(model.prompts) == 2 and "quantities: 99%" in model.prompts[1]


def test_workspace_entry_points_and_historical_replay(tmp_path, monkeypatch):
    import json
    from researchos import bootstrap
    from researchos.core.catalog import pdf_id

    monkeypatch.chdir(tmp_path)
    write_pdf(tmp_path / "a.pdf", PAGES)
    settings = Settings(workspace_dir=tmp_path, session_dir=tmp_path / "sessions", retrieval="bm25")
    model = Model(*[reading(GOOD | {"passage_id": "p2-1"})] * 3)
    monkeypatch.setattr(Settings, "load", lambda: settings)
    monkeypatch.setattr(bootstrap, "provider", lambda settings: model)
    bootstrap._default.cache_clear()
    api = build(settings)
    selected = pdf_id(api.registry.workspace, "a.pdf")
    plan = Request(session_id="api", action="plan", question=QUESTION, mode="read", paper_ids=[selected])
    try:
        replies = []
        for sid, handle in (("api", api.handle), ("cli", bootstrap.build_cli(settings).handle),
                            ("public", bootstrap.handle)):
            proposed = handle(plan.model_copy(update={"session_id": sid}))
            assert proposed.status == "planned"
            reply = handle(Request(session_id=sid, action="run"))
            assert reply.status == "done"
            replies.append((reply.plan, reply.answer))
        assert replies[0] == replies[1] == replies[2] and len(model.prompts) == 3
    finally:
        bootstrap._default.cache_clear()

    assert "paper" not in build(settings, workspace_pdfs=False).registry.tools
    assert "paper" not in build(settings, plugins=[read.plugin()]).registry.tools
    assert "paper" in build(settings, plugins=[read.plugin()], workspace_pdfs=True).registry.tools
    demo = bootstrap.build_cli(settings, demo=True)
    assert demo.handle(Request(session_id="api", action="resume")).status == "needs_input"
    assert demo.registry.skills["read"].version == "demo-1"

    # A previous release stored short IDs and no timing fields.
    log = next(path for path in settings.session_dir.rglob("*.jsonl")
               if json.loads(path.read_text().splitlines()[0])["id"] == "api")
    old_id = selected + "-p2-1"
    lines = log.read_text().replace(replies[0][1].refs[0].passage_id, old_id).splitlines()
    entries = [json.loads(line) for line in lines]
    for entry in entries:
        entry.pop("active_seconds", None)
        entry.pop("reserved_seconds", None)
        if entry.get("plan"):
            entry["signature"] = "previous-version"
    log.write_text("".join(json.dumps(entry) + "\n" for entry in entries))
    write_pdf(tmp_path / "a.pdf", [["New document."]])
    for action in ("resume", "run"):
        old = build(settings).handle(Request(session_id="api", action=action))
        assert old.status == "done" and old.answer.refs[0].passage_id == old_id
    assert len(model.prompts) == 3
