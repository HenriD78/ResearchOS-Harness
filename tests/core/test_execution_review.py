"""Regression checks for resource validation, corrective model calls and repeated tools."""

import json
from dataclasses import replace
from unittest.mock import Mock

import pytest

from examples.v1.fixtures import PAPERS, plugins
from researchos.bootstrap import build
from researchos.contracts import Answer, Passage, Request, Route
from researchos.core.config import Settings
from researchos.core.sessions import SessionManager


PLAN = Request(session_id="review", action="plan", question="/research accuracy")
RUN = Request(session_id=PLAN.session_id, action="run")


@pytest.mark.parametrize("tool, owner, output, question", [
    ("paper", 0, PAPERS["P02"], "/read P01 accuracy"),
    ("passages", 1, [Passage(id="wrong", paper_id="P02", page=1, text="81%")], "/read P01 accuracy"),
    ("compare", 2, None, "/compare P01 P02 accuracy"),
])
def test_resource_validation_precedes_successful_checkpoint(tmp_path, tool, owner, output, question):
    items = plugins()
    if tool == "compare":
        original = items[owner].tools[tool]
        handler = Mock(side_effect=lambda left, right: original(right, left))
    else:
        handler = Mock(return_value=output)
    items[owner].tools[tool] = handler
    ctl = build(Settings(session_dir=tmp_path), plugins=items)
    ctl.handle(PLAN.model_copy(update={"question": question}))
    reply = ctl.handle(RUN)
    assert reply.status == "error"
    assert [e.outcome for e in reply.events if e.tool == tool] == ["failed"]
    path, = tmp_path.glob("*.jsonl")
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    entry, = [r for r in records if r["type"] == "operation_end" and r["event"]["tool"] == tool]
    assert entry["result"] is None
    handler.assert_called_once()


def test_restored_checkpoint_resource_is_revalidated(tmp_path):
    items = plugins()
    settings = Settings(session_dir=tmp_path)
    check = Mock(side_effect=KeyboardInterrupt)
    items[1].tools["check_refs"] = check
    ctl = build(settings, plugins=items)
    ctl.handle(PLAN.model_copy(update={"question": "/read P01 accuracy"}))
    with pytest.raises(KeyboardInterrupt):
        ctl.handle(RUN)
    path, = tmp_path.glob("*.jsonl")
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    entry, = [r for r in records if r["type"] == "operation_end" and r["event"]["tool"] == "paper"]
    entry["result"] = PAPERS["P02"].model_dump(mode="json")
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    result = build(settings, plugins=items).handle(RUN)
    assert result.status == "error" and "wrong paper" in result.answer.markdown
    check.assert_called_once()


def generating_plugins():
    items = plugins()
    items[0] = replace(items[0], execute=lambda plan, ctx: ctx.generate("Summarize", Answer))
    return items


def test_schema_correction_and_completed_checkpoint_replay(tmp_path):
    items = generating_plugins()
    generate = items[0].execute
    search = Mock(side_effect=[KeyboardInterrupt(), []])
    items[0].tools["search"] = search

    def execute(plan, ctx):
        answer = generate(plan, ctx)
        ctx.call("search", query=plan.question)
        return answer

    items[0] = replace(items[0], execute=execute)
    model = Mock()
    model.generate.side_effect = [{"private invalid value": "raw-invalid-output"}, Answer(markdown="Corrected")]
    settings = Settings(session_dir=tmp_path)
    ctl = build(settings, plugins=items, model=model)
    ctl.handle(PLAN)
    with pytest.raises(KeyboardInterrupt):
        ctl.handle(RUN)
    initial, corrected = model.generate.call_args_list
    assert corrected.args[0].startswith(initial.args[0])
    assert "failed schema validation" in corrected.args[0]
    assert corrected.args[1] is initial.args[1] is Answer
    assert "raw-invalid-output" not in corrected.args[0]
    path, = tmp_path.glob("*.jsonl")
    assert "raw-invalid-output" not in path.read_text(encoding="utf-8")
    reply = build(settings, plugins=items, model=model).handle(RUN)
    assert reply.status == "done" and reply.answer.markdown == "Corrected"
    assert [e.outcome for e in reply.events if e.kind == "model"] == ["invalid_output", "ok"]
    assert model.generate.call_count == 2


@pytest.mark.parametrize("budget, attempts", [(1, 1), (3, 2)])
def test_schema_correction_is_bounded(tmp_path, budget, attempts):
    model = Mock()
    model.generate.return_value = {"missing": "answer"}
    ctl = build(Settings(session_dir=tmp_path, max_model_calls=budget), plugins=generating_plugins(), model=model)
    ctl.handle(PLAN)
    reply = ctl.handle(RUN)
    assert reply.status == "error"
    assert model.generate.call_count == attempts
    assert [e.outcome for e in reply.events if e.kind == "model"] == ["invalid_output"] * attempts


def test_routing_allows_schema_correction(tmp_path):
    model = Mock()
    model.generate.side_effect = [{"mode": "invented"}, Route(mode="discover")]
    ctl = build(Settings(session_dir=tmp_path), plugins=plugins(), model=model)
    proposed = ctl.handle(PLAN.model_copy(update={"question": "Survey open retrieval literature"}))
    assert proposed.status == "planned"
    assert [e.outcome for e in proposed.events if e.kind == "model"] == ["invalid_output", "ok"]
    assert ctl.handle(RUN).status == "done"
    assert model.generate.call_count == 2


def test_schema_correction_can_resume_after_committed_invalid_output(tmp_path, monkeypatch):
    model = Mock()
    model.generate.side_effect = [{"invalid": True}, Answer(markdown="Corrected")]
    items, settings = generating_plugins(), Settings(session_dir=tmp_path)
    ctl = build(settings, plugins=items, model=model)
    ctl.handle(PLAN)
    finish = SessionManager.finish

    def interrupt(session, event, position, result):
        finish(session, event, position, result)
        if event.outcome == "invalid_output":
            raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(SessionManager, "finish", interrupt)
        with pytest.raises(KeyboardInterrupt):
            ctl.handle(RUN)
    reply = build(settings, plugins=items, model=model).handle(RUN)
    assert reply.status == "done" and model.generate.call_count == 2
    assert "failed schema validation" in model.generate.call_args.args[0]


def test_interrupted_correction_does_not_grant_another_correction(tmp_path):
    model = Mock()
    model.generate.side_effect = [{"invalid": True}, KeyboardInterrupt(), Answer(markdown="Extra call")]
    items, settings = generating_plugins(), Settings(session_dir=tmp_path)
    ctl = build(settings, plugins=items, model=model)
    ctl.handle(PLAN)
    with pytest.raises(KeyboardInterrupt):
        ctl.handle(RUN)
    reply = build(settings, plugins=items, model=model).handle(RUN)
    assert reply.status == "error" and model.generate.call_count == 2
    assert [e.outcome for e in reply.events if e.kind == "model"] == ["invalid_output", "interrupted"]


@pytest.mark.parametrize("model_budget, expect_correction", [(2, False), (3, True)])
def test_optional_correction_preserves_remaining_budget(tmp_path, model_budget, expect_correction):
    def execute(plan, ctx):
        answer = ctx.generate("Required answer", Answer)
        extra = ctx.generate("Optional answer", Answer, optional=True)
        return extra or answer

    items = plugins()
    items[0] = replace(items[0], execute=execute)
    model = Mock()
    model.generate.side_effect = [Answer(markdown="Initial"), {"invalid": True}, Answer(markdown="Corrected")]
    ctl = build(Settings(session_dir=tmp_path, max_model_calls=model_budget), plugins=items, model=model)
    ctl.handle(PLAN)
    reply = ctl.handle(RUN)
    assert reply.status == "done" and model.generate.call_count == model_budget
    assert reply.answer.markdown == ("Corrected" if expect_correction else "Initial")


def test_duplicate_read_only_call_is_blocked_without_dispatch(tmp_path):
    items = plugins()
    search = Mock(return_value=[PAPERS["P01"]])
    items[0].tools["search"] = search

    def execute(plan, ctx):
        ctx.call("search", query="accuracy")
        ctx.call("search", query=" accuracy ", limit=5)
        return Answer(markdown="Unexpected duplicate")

    items[0] = replace(items[0], execute=execute)
    ctl = build(Settings(session_dir=tmp_path), plugins=items)
    ctl.handle(PLAN)
    reply = ctl.handle(RUN)
    assert reply.status == "error" and "Repeated search" in reply.answer.markdown
    assert [e.kind for e in reply.events if e.tool == "search"] == ["tool", "blocked"]
    search.assert_called_once()


def test_file_can_be_read_again_after_an_edit(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "note.md").write_text("before", encoding="utf-8")
    settings = Settings(session_dir=tmp_path / "sessions", workspace_dir=workspace)
    items = plugins()

    def execute(plan, ctx):
        assert ctx.call("read", path="note.md").content == "before"
        ctx.call("edit", path="note.md", old_text="before", new_text="after")
        return Answer(markdown=ctx.call("read", path="note.md").content)

    items[0] = replace(items[0], execute=execute)
    ctl = build(settings, plugins=items)
    ctl.handle(PLAN)
    reply = ctl.handle(RUN)
    assert reply.status == "done" and reply.answer.markdown == "after"
    assert [e.tool for e in reply.events if e.kind == "tool"] == ["read", "edit", "read"]
