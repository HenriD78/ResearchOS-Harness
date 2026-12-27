"""The reading skill through the real controller, with a scripted model."""

import os
import subprocess
import sys

import pytest

pytest.importorskip("pymupdf")

from examples.reading.demo import PAGES, catalog, write_pdf
from researchos import read
from researchos.bootstrap import build
from researchos.contracts import Paper, Request, ToolError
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
def test_no_passage_returns_labeled_background(ask, question):
    run, model = ask({"answered": False, "claims": [], "teaching": [
        {"kind": "background", "text": "General explanatory material."}]})
    reply = run(question)
    assert reply.status == "insufficient" and not reply.answer.refs
    assert reply.answer.markdown.startswith("**Grounding notice:**")
    assert "General explanatory material." in reply.answer.markdown
    assert len(model.prompts) == 1 and "Passages:\n[]" in model.prompts[0]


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
    model = Model(reading(GOOD), reading(dataset), reading(), reading(GOOD))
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
    assert len(model.prompts) == 3
    reply = ask_after_restart("Which split was used for accuracy?")
    assert reply.status == "done" and reply.answer.refs[0].page == 2
    assert len(model.prompts) == 4
    assert tools(reply) == ["paper", "passages", "check_refs"]


def test_teaching_and_critical_analysis_keep_valid_sources(ask):
    data = reading(GOOD, GOOD | {"quote": "invented quote"}) | {"teaching": [
        {"kind": "worked_example", "text": "Imagine 10 examples and 7 correct predictions."},
        {"kind": "critical_analysis", "text": "Accuracy alone can hide class imbalance.", "claim_index": 1},
        {"kind": "critical_analysis", "text": "Unsupported interpretation.", "claim_index": 2},
        {"kind": "critical_analysis", "text": "Unverified result was 999%.", "claim_index": 1},
    ]}
    run, model = ask(data)
    reply = run("Explain why accuracy matters")
    assert reply.status == "done" and len(reply.answer.refs) == 1
    assert "Worked example (hypothetical)" in reply.answer.markdown
    assert "10 examples" in reply.answer.markdown
    assert '"The method reaches 84% accuracy" — PDF page 2 [1]' in reply.answer.markdown
    assert "Unsupported interpretation" not in reply.answer.markdown and "999%" not in reply.answer.markdown
    assert "Learning objectives: motivation, concept" in model.prompts[0]


def test_missing_critique_gets_a_bounded_supplement(ask):
    initial = reading(GOOD) | {"teaching": [{"kind": "worked_example", "text": "Imagine 10 cases."}]}
    supplement = reading(GOOD) | {"teaching": [
        {"kind": "critical_analysis", "claim_index": 1, "text": "Accuracy can conceal uneven performance."}]}
    run, model = ask(initial, supplement)
    reply = run("Explain why accuracy matters")
    assert reply.status == "done" and len(reply.answer.refs) == 1
    assert "Imagine 10 cases." in reply.answer.markdown
    assert '"The method reaches 84% accuracy" — PDF page 2 [1]' in reply.answer.markdown
    assert "Accuracy can conceal uneven performance." in reply.answer.markdown
    assert len(model.prompts) == 2 and "Accepted claims:" in model.prompts[-1]


def test_tutorial_keeps_direct_quote_when_paraphrase_fails(ask, tmp_path):
    pdf = write_pdf(tmp_path / "results.pdf", [["The benchmark from 2014 used a test set. "
        "The model attained a score of 84% on that benchmark. "
        "The algorithm requires a constant number of sequential steps."]])
    claims = [
        {"passage_id": "P01-p1-1", "quote": "The model attained a score of 84%", "statement": "The model attained 99%."},
        {"passage_id": "P01-p1-1", "quote": "The algorithm requires a constant number of sequential steps",
         "statement": "The algorithm needs O(1) sequential steps."},
    ]
    draft = reading(*claims) | {"teaching": [
        {"kind": "critical_analysis", "claim_index": 2, "text": "O(1) sequential depth can permit parallel computation; total work may still grow with input length."}]}
    run, model = ask(draft, pdf=pdf)
    reply = run("Explain why the algorithm matters")
    assert reply.status == "done" and len(model.prompts) == 1
    assert "99%" not in reply.answer.markdown
    assert "The model attained a score of 84% on that benchmark" in reply.answer.markdown
    assert "O(1) sequential depth" in reply.answer.markdown
    assert "Withheld 2 statements" in reply.answer.markdown


def test_optional_supplement_failure_and_replay(tmp_path):
    from unittest.mock import Mock

    pdf = write_pdf(tmp_path / "demo.pdf", PAGES)
    paper = Paper(id="P01", title="Synthetic", year=2025, abstract="", source_url="", pdf_path=pdf)
    settings = Settings(session_dir=tmp_path / "sessions")
    model = Model(reading(GOOD))
    reader = read.plugin()
    reader.tools["check_refs"] = Mock(side_effect=[KeyboardInterrupt(), True])
    plugins = [catalog(paper), reader]
    controller = build(settings, model=model, plugins=plugins)
    request = Request(session_id="optional", action="plan", mode="read", paper_ids=[paper.id],
                      question="Explain why accuracy matters")
    assert controller.handle(request).status == "planned"
    run = Request(session_id="optional", action="run")
    with pytest.raises(KeyboardInterrupt):
        controller.handle(run)
    reply = build(settings, model=model, plugins=plugins).handle(run)
    assert reply.status == "done" and len(model.prompts) == 2
    assert [event.outcome for event in reply.events if event.kind == "model"] == ["ok", "failed"]
    assert "critical interpretation" in reply.answer.markdown
    assert reader.tools["check_refs"].call_count == 2


def test_optional_supplement_respects_model_budget(tmp_path):
    from unittest.mock import Mock

    pdf = write_pdf(tmp_path / "demo.pdf", PAGES)
    paper = Paper(id="P01", title="Synthetic", year=2025, abstract="", source_url="", pdf_path=pdf)
    settings = Settings(session_dir=tmp_path / "sessions", max_model_calls=1)
    model = Model(reading(GOOD))
    reader = read.plugin()
    reader.tools["check_refs"] = Mock(side_effect=[KeyboardInterrupt(), True])
    plugins = [catalog(paper), reader]
    controller = build(settings, model=model, plugins=plugins)
    request = Request(session_id="budget", action="plan", mode="read", paper_ids=[paper.id],
                      question="Explain why accuracy matters")
    assert controller.handle(request).status == "planned"
    run = Request(session_id="budget", action="run")
    with pytest.raises(KeyboardInterrupt):
        controller.handle(run)
    reply = build(settings, model=model, plugins=plugins).handle(run)
    assert reply.status == "done" and len(model.prompts) == 1
    assert tools(reply) == ["paper", "passages", "check_refs", "check_refs"]


def test_workspace_broad_question_and_ungrounded_replay(tmp_path):
    from researchos.core.catalog import pdf_id

    write_pdf(tmp_path / "demo.pdf", PAGES)
    model = Model({"answered": False, "claims": [], "teaching": [
        {"kind": "background", "text": "General context."}]}, reading(GOOD | {"passage_id": "p2-1"}))
    settings = Settings(workspace_dir=tmp_path, session_dir=tmp_path / "sessions", retrieval="bm25")
    controller = build(settings, model=model)
    selected = pdf_id(controller.registry.workspace, "demo.pdf")
    plan = Request(session_id="tutor", action="plan", mode="read", paper_ids=[selected],
                   question="Explain why zebrafish research matters")
    assert controller.handle(plan).status == "planned"
    run = Request(session_id="tutor", action="run")
    reply = controller.handle(run)
    assert reply.status == "insufficient" and "General context." in reply.answer.markdown
    retrieval, = [event.retrieval for event in reply.events if event.tool == "passages"]
    assert retrieval.query_count > 1
    assert build(settings, model=model).handle(run) == reply
    followup = plan.model_copy(update={"question": QUESTION, "paper_ids": []})
    assert controller.handle(followup).plan.paper_ids == [selected]
    assert controller.handle(run).status == "done"


@pytest.mark.parametrize("change", [
    "replace", "remove",
    pytest.param("preserve_mtime", marks=pytest.mark.skipif(
        os.name != "posix", reason="POSIX ctime changes on write")),
])
def test_changed_workspace_pdf_blocks_interrupted_replay(tmp_path, change):
    from unittest.mock import Mock

    from researchos.core.catalog import pdf_id

    pdf = write_pdf(tmp_path / "a.pdf", PAGES)
    if change == "preserve_mtime":
        new_pages = [[paragraph.replace("84%", "12%") for paragraph in page] for page in PAGES]
        replacement = write_pdf(tmp_path / "new.pdf", new_pages).read_bytes()
        original = pdf.read_bytes()
        size = max(len(original), len(replacement))
        # PDF readers permit trailing whitespace after the document.
        pdf.write_bytes(original.ljust(size, b"\n"))
        replacement = replacement.ljust(size, b"\n")
    settings = Settings(workspace_dir=tmp_path, session_dir=tmp_path / "sessions", retrieval="bm25")
    model = Mock()
    model.generate.side_effect = KeyboardInterrupt()
    controller = build(settings, model=model)
    selected = pdf_id(controller.registry.workspace, "a.pdf")
    plan = Request(session_id="study", action="plan", mode="read", question=QUESTION, paper_ids=[selected])
    assert controller.handle(plan).status == "planned"
    run = Request(session_id="study", action="run")
    with pytest.raises(KeyboardInterrupt):
        controller.handle(run)
    saved = controller.handle(Request(session_id="study", action="resume"))
    assert saved.status == "planned" and tools(saved) == ["paper", "passages"]
    model.generate.assert_called_once()

    if change == "replace":
        write_pdf(tmp_path / "new.pdf", [["The method reaches 12% accuracy."]]).replace(pdf)
    elif change == "preserve_mtime":
        before = pdf.stat()
        pdf.write_bytes(replacement)
        os.utime(pdf, ns=(before.st_atime_ns, before.st_mtime_ns))
        after = pdf.stat()
        assert (after.st_ino, after.st_size, after.st_mtime_ns) == (
            before.st_ino, before.st_size, before.st_mtime_ns)
    else:
        pdf.unlink()
    model = Model(reading(GOOD | {"passage_id": "p2-1"}))
    reopened = build(settings, model=model)
    reply = reopened.handle(run)
    assert reply.status == "needs_input" and "PDF changed" in reply.answer.markdown
    assert not reply.answer.refs and tools(reply) == ["paper", "passages"]
    assert reply.events[:-1] == saved.events and reply.events[-1].kind == "needs_input"
    assert not model.prompts and reopened.handle(run) == reply


def test_changed_workspace_pdf_blocks_answer_after_generation(tmp_path):
    from researchos.core.catalog import pdf_id

    pdf = write_pdf(tmp_path / "a.pdf", PAGES)
    settings = Settings(workspace_dir=tmp_path, session_dir=tmp_path / "sessions", retrieval="bm25")

    class ReplacingModel(Model):
        def generate(self, prompt, schema):
            write_pdf(tmp_path / "new.pdf", [["The method reaches 12% accuracy."]]).replace(pdf)
            return super().generate(prompt, schema)

    model = ReplacingModel(reading(GOOD | {"passage_id": "p2-1"}))
    ctl = build(settings, model=model)
    selected = pdf_id(ctl.registry.workspace, "a.pdf")
    plan = Request(session_id="study", action="plan", mode="read", question=QUESTION, paper_ids=[selected])
    assert ctl.handle(plan).status == "planned"
    reply = ctl.handle(Request(session_id="study", action="run"))
    assert reply.status == "needs_input" and "PDF changed" in reply.answer.markdown
    assert not reply.answer.refs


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

    assert "paper" not in build(settings, plugins=[], workspace_pdfs=False).registry.tools
    with pytest.raises(ToolError, match="NOT_FOUND"):
        build(settings, workspace_pdfs=False).registry.tools["paper"](paper_id=selected)
    assert "paper" not in build(settings, plugins=[read.plugin()]).registry.tools
    assert "paper" in build(settings, plugins=[read.plugin()], workspace_pdfs=True).registry.tools
    demo = bootstrap.build_cli(settings, demo=True)
    assert demo.handle(Request(session_id="api", action="resume")).status == "needs_input"
    assert demo.registry.skills["read"].version == "demo-1"

    # A previous release stored IDs without ctime, short passage IDs and no timing fields.
    log = next(path for path in settings.session_dir.rglob("*.jsonl")
               if json.loads(path.read_text(encoding="utf-8").splitlines()[0])["id"] == "api")
    prefix, version, relative = selected.split(":", 2)
    old_selected = f"{prefix}:{version.rsplit('-', 1)[0]}:{relative}"
    old_id = old_selected + "-p2-1"
    text = log.read_text(encoding="utf-8").replace(replies[0][1].refs[0].passage_id, old_id)
    lines = text.replace(selected, old_selected).splitlines()
    entries = [json.loads(line) for line in lines]
    for entry in entries:
        entry.pop("active_seconds", None)
        entry.pop("reserved_seconds", None)
        if entry.get("plan"):
            entry["signature"] = "previous-version"
    log.write_text("".join(json.dumps(entry) + "\n" for entry in entries), encoding="utf-8")
    write_pdf(tmp_path / "a.pdf", [["New document."]])
    for action in ("resume", "run"):
        old = build(settings).handle(Request(session_id="api", action=action))
        assert old.status == "done" and old.answer.refs[0].passage_id == old_id
    assert len(model.prompts) == 3
