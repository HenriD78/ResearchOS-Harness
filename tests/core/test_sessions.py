import json
from dataclasses import replace
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from examples.v1.fixtures import PAPERS, plugins
from researchos.bootstrap import build
from researchos.contracts import Answer, Passage, Request
from researchos.core.config import Settings
from researchos.core.events import Stop
from researchos.core.providers.base import usage
from researchos.core.storage import storage_lock


def req(action="plan", question="", session="s1", **fields):
    return Request(session_id=session, action=action, question=question, **fields)


def records(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_storage_allows_multiple_writers_but_excludes_reset(tmp_path):
    with storage_lock(tmp_path):
        with storage_lock(tmp_path), pytest.raises(Stop, match="storage is busy"):
            with storage_lock(tmp_path, exclusive=True):
                pytest.fail("Reset acquired storage during active sessions")
    with storage_lock(tmp_path, exclusive=True), pytest.raises(Stop, match="storage is busy"):
        with storage_lock(tmp_path):
            pytest.fail("Session acquired storage during reset")


def test_model_checkpoint_redacts_prompt_and_preserves_usage(tmp_path):
    settings = Settings(session_dir=tmp_path)
    items = plugins()
    model = Mock()

    def generate(prompt, schema):
        usage.set((27, 8))
        return Answer(markdown="Sample result")

    def execute(plan, ctx):
        result = ctx.generate("private text", Answer)
        ctx.call("search", query=plan.question)
        return result

    model.generate.side_effect = generate
    items[0] = replace(items[0], execute=execute)
    items[0].tools["search"] = Mock(side_effect=[KeyboardInterrupt(), []])
    ctl = build(settings, plugins=items, model=model)
    ctl.handle(req(question="/research retrieval"))
    with pytest.raises(KeyboardInterrupt):
        ctl.handle(req("run"))
    path, = tmp_path.glob("*.jsonl")
    assert "private text" not in path.read_text(encoding="utf-8")
    restored = build(settings, plugins=items, model=model)
    result = restored.handle(req("run"))
    assert result.status == "done"
    event, = [e for e in result.events if e.kind == "model"]
    assert (event.input_tokens, event.output_tokens, event.outcome) == (27, 8, "ok")
    assert (result.tokens.input_tokens, result.tokens.output_tokens) == (27, 8)
    model.generate.assert_called_once()


def test_session_tokens_include_routing_and_partial_calls_across_plans(tmp_path):
    from researchos.contracts import Route

    settings = Settings(session_dir=tmp_path)
    items = plugins()
    items[0] = replace(items[0], execute=lambda plan, ctx: ctx.generate("Answer", Answer))
    counts = iter([(12, 3), (100, 25), (None, 5)])

    def generate(prompt, schema):
        usage.set(next(counts))
        return Route(mode="discover") if schema is Route else Answer(markdown="Answer")

    model = Mock()
    model.generate.side_effect = generate
    ctl = build(settings, plugins=items, model=model)
    plan = ctl.handle(req(question="Survey recent retrieval work"))
    assert (plan.tokens.input_tokens, plan.tokens.output_tokens) == (12, 3)
    first = ctl.handle(req("run"))
    assert (first.tokens.input_tokens, first.tokens.output_tokens) == (112, 28)
    assert not first.tokens.incomplete
    second = ctl.handle(req(question="/research more"))
    assert second.tokens.history_tokens > first.tokens.history_tokens
    assert second.tokens.input_tokens == 112
    result = ctl.handle(req("run"))
    assert (result.tokens.input_tokens, result.tokens.output_tokens) == (112, 33)
    assert result.tokens.incomplete
    reopened = build(settings, plugins=items, model=model)
    for action in ("resume", "trace", "run"):
        assert reopened.handle(req(action)).tokens == result.tokens
    other = reopened.handle(req(question="/research more", session="other"))
    assert other.tokens.input_tokens == other.tokens.output_tokens == 0
    assert not other.tokens.incomplete
    assert model.generate.call_count == 3


def test_linear_log_reopen_and_timeout_milestone(tmp_path):
    settings = Settings(session_dir=tmp_path)
    items = plugins()
    model = Mock()
    search = Mock(side_effect=[TimeoutError(), [PAPERS["P01"]]])
    items[0].tools["search"] = search
    ctl = build(settings, plugins=items, model=model)
    assert ctl.handle(req(question="/research retrieval")).status == "planned"
    search.assert_not_called()
    reply = ctl.handle(req("run"))
    assert reply.status == "done"
    path, = tmp_path.glob("*.jsonl")
    before = path.read_bytes()
    header, *entries = records(path)
    assert (header["type"], header["version"], header["id"]) == ("session", 1, "s1")
    assert [entry["parentId"] for entry in entries] == [None] + [e["id"] for e in entries[:-1]]
    assert len({e["id"] for e in entries}) == len(entries)
    assert all(e["timestamp"].endswith("Z") for e in entries)
    assert [e["type"] for e in entries].count("operation_start") == 2
    assert [e["type"] for e in entries].count("operation_end") == 2
    assert [e.outcome for e in reply.events if e.kind == "tool"] == ["timeout", "ok"]
    reopened = build(settings, plugins=items, model=model)
    assert reopened.handle(req("run")) == reopened.handle(req("trace")) == reply
    assert reopened.handle(req("resume")).messages[-1].content == reply.answer.markdown
    assert path.read_bytes() == before
    assert search.call_count == 2
    model.generate.assert_not_called()


def test_conversation_selection_ranks_and_isolation(tmp_path):
    settings = Settings(session_dir=tmp_path)
    model = Mock()
    ctl = build(settings, plugins=plugins(), model=model)
    assert ctl.handle(req(question="/research retrieval")).status == "planned"
    assert ctl.handle(req("run")).answer.paper_ids == ["P01", "P02"]
    ctl = build(settings, plugins=plugins(), model=model)
    assert ctl.handle(req(question="Explain the second one")).plan.paper_ids == ["P02"]
    assert ctl.handle(req("run")).status == "done"
    ctl = build(settings, plugins=plugins(), model=model)
    assert ctl.handle(req(question="What dataset did they use?")).plan.paper_ids == ["P02"]
    assert ctl.handle(req(question="Compare the second and first papers")).plan.paper_ids == ["P02", "P01"]
    assert ctl.handle(req(question="/read the third one")).status == "needs_input"
    assert ctl.handle(req(question="Explain the second one", session="../s2")).status == "needs_input"
    assert len(list(tmp_path.glob("*.jsonl"))) == 2
    messages = ctl.handle(req("resume")).messages
    assert messages[0].content == "/research retrieval"
    assert messages[7].refs[0].paper_id == "P02"
    assert len(ctl.handle(req("resume", session="../s2")).messages) == 2
    model.generate.assert_not_called()


def test_torn_tail_read_and_writer_repair(tmp_path):
    ctl = build(Settings(session_dir=tmp_path), plugins=plugins())
    result = ctl.handle(req(question="/research memory"))
    path, = tmp_path.glob("*.jsonl")
    complete = path.read_bytes()
    with path.open("ab") as log:
        log.write(b'{"type":"message","content":"\xc3')
    assert ctl.handle(req("trace")) == result
    assert path.read_bytes() != complete
    assert ctl.handle(req("run")).status == "done"
    assert path.read_bytes().startswith(complete)
    assert records(path)[-1]["type"] == "run_end"


def test_complete_final_result_without_newline_is_reused(tmp_path):
    settings = Settings(session_dir=tmp_path)
    ctl = build(settings, plugins=plugins())
    ctl.handle(req(question="/research memory"))
    result = ctl.handle(req("run"))
    path, = tmp_path.glob("*.jsonl")
    path.write_bytes(path.read_bytes().rstrip(b"\n"))
    reopened = build(settings, plugins=[])
    assert reopened.handle(req("run")) == result
    assert path.read_bytes().endswith(b"\n")


def test_interrupted_planning_preserves_first_question(tmp_path):
    model = Mock()
    model.generate.side_effect = KeyboardInterrupt()
    settings = Settings(session_dir=tmp_path)
    ctl = build(settings, plugins=plugins(), model=model)
    question = "Survey the retrieval literature"
    with pytest.raises(KeyboardInterrupt):
        ctl.handle(req(question=question))
    restored = build(settings, plugins=plugins(), model=model)
    reply = restored.handle(req("resume"))
    assert reply.status == "needs_input"
    assert [m.content for m in reply.messages] == [question]
    assert restored.handle(req("run")).status == "needs_input"
    assert restored.handle(req(question="/research retrieval")).status == "planned"
    model.generate.assert_called_once()


def test_no_dispatch_when_start_cannot_be_committed(tmp_path, monkeypatch):
    from researchos.core.sessions import SessionManager, SessionError

    items = plugins()
    search = Mock(return_value=[])
    items[0].tools["search"] = search
    ctl = build(Settings(session_dir=tmp_path), plugins=items)
    ctl.handle(req(question="/research memory"))
    write = SessionManager._write

    def fail_start(manager, record):
        if record.type == "operation_start":
            raise SessionError("Private failure details")
        write(manager, record)

    with monkeypatch.context() as patch:
        patch.setattr(SessionManager, "_write", fail_start)
        reply = ctl.handle(req("run"))
        assert reply.status == "error" and "Private failure" not in reply.model_dump_json()
        search.assert_not_called()
    assert ctl.handle(req("run")).status == "done"
    search.assert_called_once()


def test_deduplicate_retrieved_passages_and_reject_oversized_evidence(tmp_path):
    items = plugins()
    original = items[1].tools["passages"]
    check = Mock(wraps=items[1].tools["check_refs"])
    items[1].tools["check_refs"] = check
    items[1].tools["passages"] = lambda **kwargs: original(**kwargs) * 2
    seen = []

    def read(plan, ctx):
        paper = ctx.call("paper", paper_id=plan.paper_ids[0])
        seen.extend(ctx.call("passages", paper=paper, query=plan.question))
        return Answer(markdown="Missing evidence", verdict="insufficient")

    items[1] = replace(items[1], execute=read)
    ctl = build(Settings(session_dir=tmp_path), plugins=items)
    ctl.handle(req(question="/read P01 findings"))
    assert ctl.handle(req("run")).status == "insufficient"
    assert len(seen) == 1
    items[1].tools["passages"] = lambda **kwargs: [
        Passage(paper_id="P01", id="long", page=2, text="word " * 4000)]
    ctl = build(Settings(session_dir=tmp_path), plugins=items)
    ctl.handle(req(question="/read P01 results"))
    result = ctl.handle(req("run"))
    assert result.status == "insufficient" and "passage budget" in result.answer.markdown
    assert len(seen) == 1
    check.assert_not_called()


@pytest.mark.parametrize("damage", ["parent", "header", "duplicate", "line", "version"])
def test_corrupt_log_is_preserved(tmp_path, damage):
    ctl = build(Settings(session_dir=tmp_path), plugins=plugins())
    ctl.handle(req(question="/research retrieval"))
    path, = tmp_path.glob("*.jsonl")
    entries = records(path)
    if damage == "parent":
        entries[2]["parentId"] = None
    elif damage == "header":
        entries[0]["id"] = "another-session"
    elif damage == "duplicate":
        entries[-1]["id"] = entries[1]["id"]
    elif damage == "version":
        entries[0]["version"] = 99
    lines = [json.dumps(e) for e in entries]
    if damage == "line":
        lines[1] = "invalid"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    before = path.read_bytes()
    for request in [req("resume"), req("run"), req(question="Find papers")]:
        assert ctl.handle(request).status == "error"
        assert path.read_bytes() == before


def test_legacy_config_leaves_database_untouched(tmp_path):
    old = tmp_path / "archive.db"
    old.write_bytes(b"old data")
    settings = Settings(database=old)
    assert settings.session_dir == tmp_path / "archive"
    assert Settings(database=old, session_dir=tmp_path).session_dir == tmp_path
    ctl = build(settings, plugins=plugins())
    assert ctl.handle(req("resume")).status == "needs_input"
    assert ctl.handle(req(question="/research papers")).status == "planned"
    assert old.read_bytes() == b"old data"
    with pytest.raises(ValidationError):
        Settings(history_budget=900)
    with pytest.raises(ValidationError):
        Settings(context_budget=1000)
