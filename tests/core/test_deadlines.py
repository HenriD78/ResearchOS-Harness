"""Control elapsed time without sleeping or calling a model service."""

import json
import os
from dataclasses import replace
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from examples.v1.fixtures import plugins
from researchos.bootstrap import build
from researchos.contracts import Answer, Request, Route
from researchos.core import deadline
from researchos.core.config import Settings
from researchos.core.history import Summary
from researchos.core.workspace import Workspace

PLAN = Request(session_id="test", action="plan", question="/research accuracy")
RUN = Request(session_id="test", action="run")


@pytest.fixture
def clock(monkeypatch):
    now = Mock(return_value=0.0)
    monkeypatch.setattr(deadline, "monotonic", now)
    return now


@pytest.mark.parametrize("field", ["timeout", "tool_timeout_seconds", "total_timeout_seconds", "embedding_timeout"])
def test_invalid_timeout(field):
    for value in (0, -1, float("nan"), float("inf"), True):
        with pytest.raises(ValidationError):
            Settings(**{field: value})
    with pytest.raises(ValidationError):
        build(Settings().model_copy(update={field: 0}), plugins=[])


def test_routing_counts_but_approval_wait_does_not(tmp_path, clock):
    settings = Settings(session_dir=tmp_path, total_timeout_seconds=6, timeout=5)
    items = plugins()
    model = Mock()

    def route(prompt, schema):
        assert deadline.remaining() == 5
        clock.return_value += 4
        return Route(mode="discover")

    def search(**kwargs):
        assert deadline.remaining() == 2
        clock.return_value += 2
        return []

    model.generate.side_effect = route
    items[0].tools["search"] = Mock(side_effect=search)
    ctl = build(settings, plugins=items, model=model)
    assert ctl.handle(PLAN.model_copy(update={"question": "Survey open retrieval literature"})).status == "planned"
    clock.return_value += 1000
    reopened = build(settings, plugins=items, model=model)
    reply = reopened.handle(RUN)
    assert reply.status == "error" and "time budget" in reply.answer.markdown
    assert [(e.kind, e.outcome) for e in reply.events if e.kind in ("model", "tool")] == [
        ("model", "ok"), ("tool", "timeout")]
    assert reopened.handle(RUN) == reply
    items[0].tools["search"].assert_called_once()


def test_retry_clamps_to_remaining_time(tmp_path, clock):
    settings = Settings(session_dir=tmp_path, tool_timeout_seconds=3, total_timeout_seconds=5)
    items = plugins()
    limits = []

    def search(**kwargs):
        limits.append(deadline.remaining())
        clock.return_value += 3 if len(limits) == 1 else 1
        return []

    items[0].tools["search"] = search
    ctl = build(settings, plugins=items)
    ctl.handle(PLAN)
    reply = ctl.handle(RUN)
    assert limits == [3, 2] and reply.status == "done"
    assert [e.outcome for e in reply.events if e.kind == "tool"] == ["timeout", "ok"]
    assert deadline.remaining() == float("inf")


@pytest.mark.parametrize("total", [5, 6])
def test_restart_charges_completed_time_and_unfinished_reservation(tmp_path, clock, total):
    settings = Settings(session_dir=tmp_path, total_timeout_seconds=total, tool_timeout_seconds=3)
    items = plugins()
    model = Mock()

    def generate(prompt, schema):
        clock.return_value += 2
        return Answer(markdown="Saved")

    def execute(plan, ctx):
        saved = ctx.generate("Summarize", Answer)
        ctx.call("search", query=plan.question)
        return saved

    model.generate.side_effect = generate
    items[0] = replace(items[0], execute=execute)
    class ProcessCrash(BaseException):
        pass

    search = Mock(side_effect=[ProcessCrash(), []])
    items[0].tools["search"] = search
    ctl = build(settings, plugins=items, model=model)
    ctl.handle(PLAN)
    with pytest.raises(ProcessCrash):
        ctl.handle(RUN)
    path, = tmp_path.glob("*.jsonl")
    last = json.loads(path.read_text(encoding="utf-8").splitlines()[-1])
    assert (last["active_seconds"], last["reserved_seconds"]) == (2, 3)
    clock.return_value += 900
    reply = build(settings, plugins=items, model=model).handle(RUN)
    assert reply.status == ("error" if total == 5 else "done")
    assert search.call_count == (1 if total == 5 else 2)
    assert json.loads(path.read_text(encoding="utf-8").splitlines()[-1])["active_seconds"] == 5
    model.generate.assert_called_once()


def test_default_timeout_leaves_time_to_resume_after_model_crash(tmp_path, clock):
    settings = Settings(session_dir=tmp_path)
    items = plugins()
    items[0] = replace(items[0], execute=lambda p, c: c.generate("Answer", Answer))
    model = Mock()
    model.generate.side_effect = [SystemExit(), Answer(markdown="Done")]
    ctl = build(settings, plugins=items, model=model)
    ctl.handle(PLAN)
    with pytest.raises(SystemExit):
        ctl.handle(RUN)
    clock.return_value += 900
    reply = build(settings, plugins=items, model=model).handle(RUN)
    assert reply.status == "done"
    assert [e.outcome for e in reply.events if e.kind == "model"] == ["interrupted", "ok"]
    path, = tmp_path.glob("*.jsonl")
    assert json.loads(path.read_bytes().splitlines()[-1])["active_seconds"] == settings.timeout


def test_interrupted_model_charges_only_elapsed_time(tmp_path, clock):
    settings = Settings(session_dir=tmp_path, total_timeout_seconds=3, timeout=10)
    items = plugins()
    items[0] = replace(items[0], execute=lambda p, c: c.generate("Answer", Answer))
    model = Mock()

    def generate(prompt, schema):
        if model.generate.call_count == 1:
            assert deadline.remaining() == 3
            clock.return_value += 1
            raise KeyboardInterrupt
        assert deadline.remaining() == 2
        clock.return_value += 1
        return Answer(markdown="Done")

    model.generate.side_effect = generate
    ctl = build(settings, plugins=items, model=model)
    ctl.handle(PLAN)
    with pytest.raises(KeyboardInterrupt):
        ctl.handle(RUN)
    path, = tmp_path.glob("*.jsonl")
    last = json.loads(path.read_text(encoding="utf-8").splitlines()[-1])
    assert (last["type"], last["active_seconds"]) == ("operation_end", 1)
    assert last["event"]["elapsed_ms"] == 1000
    clock.return_value += 900
    result = build(settings, plugins=items, model=model).handle(RUN)
    assert result.status == "done"
    assert [e.outcome for e in result.events if e.kind == "model"] == ["interrupted", "ok"]
    assert json.loads(path.read_text(encoding="utf-8").splitlines()[-1])["active_seconds"] == 2


def test_exhausted_summary_stops_generation(tmp_path, clock):
    settings = Settings(session_dir=tmp_path, total_timeout_seconds=2)
    items = plugins()
    model = Mock()

    def summarize(prompt, schema):
        assert schema is Summary
        clock.return_value += 2
        return Summary(summary="Too late")

    model.generate.side_effect = summarize
    items[0] = replace(items[0], execute=lambda p, c: c.generate("Answer", Answer))
    ctl = build(settings, plugins=items, model=model)
    ctl.handle(PLAN.model_copy(update={"question": "/research " + "x" * 4500}))
    ctl.handle(PLAN)
    reply = ctl.handle(RUN)
    assert reply.status == "error" and "time budget" in reply.answer.markdown
    assert [e.outcome for e in reply.events if e.kind == "model"] == ["timeout"]
    model.generate.assert_called_once()


@pytest.mark.parametrize("committed", [False, True])
def test_timeout_at_atomic_replacement(tmp_path, clock, monkeypatch, committed):
    settings = Settings(session_dir=tmp_path / "logs", workspace_dir=tmp_path, total_timeout_seconds=1)
    items = plugins()
    path = tmp_path / "note.md"
    path.write_text("before", encoding="utf-8")
    original_snapshot = Workspace.snapshot
    original_replace = os.replace

    def snapshot(*args, **kwargs):
        data = original_snapshot(*args, **kwargs)
        if not committed and any(p.is_file() for p in tmp_path.glob(".researchos-*")):
            clock.return_value += 2
        return data

    def commit(*args):
        original_replace(*args)
        clock.return_value += 2

    def execute(plan, ctx):
        ctx.call("write", path="note.md", content="after", overwrite=True)
        return Answer(markdown="Complete")

    monkeypatch.setattr(Workspace, "snapshot", snapshot)
    monkeypatch.setattr(os, "replace", commit)
    items[0] = replace(items[0], execute=execute)
    ctl = build(settings, plugins=items)
    ctl.handle(PLAN)
    reply = ctl.handle(RUN)
    assert reply.status == "error" and "time budget" in reply.answer.markdown
    assert [e.outcome for e in reply.events if e.tool] == ["ok" if committed else "timeout"]
    assert path.read_text(encoding="utf-8") == ("after" if committed else "before")
    assert ctl.handle(RUN) == reply


def test_correction_uses_remaining_time_and_cannot_dispatch_verification(tmp_path, clock):
    from researchos.demo import plugins as demo_plugins

    model = Mock()
    limits = []

    def generate(prompt, schema):
        limits.append(deadline.remaining())
        clock.return_value += 2
        value = "99%" if len(limits) == 1 else "84%"
        return schema.model_validate({"answered": True, "claims": [{
            "passage_id": "P01-b", "quote": "Retrieval accuracy was 84%",
            "statement": f"Retrieval accuracy was {value}."}]})

    model.generate.side_effect = generate
    ctl = build(Settings(session_dir=tmp_path, total_timeout_seconds=3), plugins=demo_plugins(), model=model)
    ctl.handle(PLAN.model_copy(update={"question": "/read P01 accuracy"}))
    reply = ctl.handle(RUN)
    assert limits == [3, 1]
    assert reply.status == "error" and "time budget" in reply.answer.markdown
    assert [e.outcome for e in reply.events if e.kind == "model"] == ["ok", "timeout"]
    assert [e.tool for e in reply.events if e.tool] == ["paper", "passages"]


def test_optional_tutor_supplement_reserves_verification_time(tmp_path, clock):
    from researchos.demo import plugins as demo_plugins

    model = Mock()
    limits = []

    def generate(prompt, schema):
        limits.append(deadline.remaining())
        clock.return_value += 2 if len(limits) == 1 else 3
        return schema.model_validate({"answered": True, "claims": [{
            "passage_id": "P01-b", "quote": "Retrieval accuracy was 84%",
            "statement": "Retrieval accuracy was 84%."}]})

    model.generate.side_effect = generate
    settings = Settings(session_dir=tmp_path, total_timeout_seconds=8, tool_timeout_seconds=3)
    ctl = build(settings, plugins=demo_plugins(), model=model)
    ctl.handle(PLAN.model_copy(update={"question": "/read P01 Explain why accuracy matters"}))
    reply = ctl.handle(RUN)
    assert limits == [8, 3]
    assert reply.status == "done" and reply.answer.refs
    assert [e.outcome for e in reply.events if e.kind == "model"] == ["ok", "timeout"]
    assert [e.tool for e in reply.events if e.tool] == ["paper", "passages", "check_refs"]
