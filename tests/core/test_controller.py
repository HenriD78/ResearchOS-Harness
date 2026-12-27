from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from examples.v1.fixtures import PAPERS, plugins
from researchos.bootstrap import build
from researchos.contracts import Answer, Ref, Request, Route, ToolError
from researchos.core.config import Settings
from researchos.core.registry import Registry


def req(action="plan", question="", **kwargs):
    return Request(session_id="s1", action=action, question=question, **kwargs)


COMPARE = req(question="Compare P01 and P02 on retrieval accuracy")
DISCOVER = req(question="/research retrieval")
RUN = req("run")
TRACE = req("trace")
RESUME = req("resume")


@pytest.fixture
def settings(tmp_path):
    return Settings(session_dir=tmp_path / "sessions")


def attempts(reply):
    return [e.tool for e in reply.events if e.kind == "tool"]


def test_comparison_approval_restart_and_idempotence(settings):
    model = Mock()
    items = plugins()
    ctl = build(settings, plugins=items, model=model)
    assert ctl.handle(RUN).status == "needs_input"
    planned = ctl.handle(COMPARE)
    assert planned.status == "planned"
    assert not attempts(planned)
    assert planned.plan.allowed_tools == ["paper", "passages", "check_refs", "compare",
                                          "read", "write", "edit"]
    assert ctl.handle(req("run", mode="read")).status == "needs_input"
    planned.plan.allowed_tools.append("search")
    assert "search" not in ctl.handle(RESUME).plan.allowed_tools
    result = build(settings, plugins=items, model=model).handle(RUN)
    assert result.status == "done"
    assert result.answer.verdict == "incompatible"
    assert "prevent ranking" in result.answer.markdown
    assert attempts(result) == ["paper", "paper", "passages", "passages", "check_refs", "compare"]
    assert len(result.answer.refs) == 2
    for request in [RUN, TRACE]:
        assert build(settings, plugins=[], model=model).handle(request) == result
    restored = build(settings, plugins=[], model=model).handle(RESUME)
    assert restored.model_copy(update={"messages": []}) == result
    assert [m.role for m in restored.messages] == ["user", "assistant", "user", "assistant"]
    assert restored.messages[-1].refs == result.answer.refs
    model.generate.assert_not_called()


@pytest.mark.parametrize("update", [
    {"action": "bogus"}, {"question": None}, {"paper_ids": [""]}, {"allowed_tools": ["search"]},
])
def test_request_revalidated_before_dispatch(settings, update):
    items = plugins()
    search = Mock(return_value=[PAPERS["P01"]])
    items[0].tools["search"] = search
    ctl = build(settings, plugins=items)
    planned = ctl.handle(DISCOVER)
    invalid = ctl.handle(RUN.model_copy(update=update))
    assert invalid.status == "error" and "Invalid request" in invalid.answer.markdown
    assert ctl.handle(TRACE) == planned
    search.assert_not_called()
    assert ctl.handle(RUN).status == "done"
    search.assert_called_once()


def test_invalid_session_id_rejected_before_opening_session(settings):
    ctl = build(settings, plugins=plugins())
    with pytest.raises(ValidationError):
        ctl.handle(RUN.model_copy(update={"session_id": ""}))
    assert not ctl.list_sessions()


@pytest.mark.parametrize("matched,missing,status,verdict", [
    (True, False, "done", "comparable"), (False, True, "insufficient", None),
])
def test_comparison_variations(settings, matched, missing, status, verdict):
    ctl = build(settings, plugins=plugins(matched=matched, missing=missing))
    ctl.handle(COMPARE)
    reply = ctl.handle(RUN)
    assert (reply.status, reply.answer.verdict) == (status, verdict)
    if matched:
        assert "3 percentage points" in reply.answer.markdown
    else:
        assert "compare" not in attempts(reply)
        assert "P02" in reply.answer.markdown


@pytest.mark.parametrize("change,status,text", [
    ({}, "error", "Comparison verdict missing or inconsistent."),
    ({"paper_ids": ["P01"]}, "insufficient", "Missing selected paper."),
    ({"refs": [Ref(paper_id="P01", passage_id="x", page=1, quote="An invented quote")]}, "insufficient", "unverified evidence"),
])
def test_insufficient_comparison_is_still_validated(settings, change, status, text):
    items = plugins()
    index = next(i for i, item in enumerate(items) if item.name == "compare")
    original = items[index].execute

    def execute(plan, ctx):
        # The rules found a real difference, so the skill may not claim missing evidence.
        return original(plan, ctx).model_copy(update={"verdict": "insufficient", "markdown": "Unsafe", **change})

    items[index] = replace(items[index], execute=execute)
    ctl = build(settings, plugins=items)
    ctl.handle(COMPARE)
    reply = ctl.handle(RUN)
    assert reply.status == status and text in reply.answer.markdown and "Unsafe" not in reply.answer.markdown


@pytest.mark.parametrize("question", [
    "", "Help", "Which retrieval method works better?", "/read methods", "/compare P01",
    "/compare P01 P01", "/compare P01 P02 P03", "/unknown example",
])
def test_missing_input_invalidates_previous_approval(settings, question):
    model = Mock()
    ctl = build(settings, plugins=plugins(), model=model)
    ctl.handle(DISCOVER)
    reply = ctl.handle(req(question=question))
    assert reply.status == "needs_input"
    assert ctl.handle(RUN) == reply
    assert not attempts(reply)
    model.generate.assert_not_called()


def test_follow_up_is_scoped_to_session(settings):
    ctl = build(settings, plugins=plugins())
    ctl.handle(req(question="/read P01 methods"))
    assert ctl.handle(RUN).status == "done"
    assert ctl.handle(req(question="How is accuracy measured?")).plan.paper_ids == ["P01"]
    assert ctl.handle(Request(session_id="other", action="plan", question="/read methods")).status == "needs_input"
    ctl.handle(req(question="/read P02 limitations"))
    assert ctl.handle(RUN).answer.paper_ids == ["P02"]
    ctl.handle(req(question="/read P99 results"))
    assert ctl.handle(RUN).status == "needs_input"


def test_rules_then_model_share_budget(settings):
    items = plugins()
    model = Mock()
    model.generate.return_value = Route(mode="discover")

    def execute(plan, ctx):
        ctx.generate("Summarize", Answer)
        pytest.fail("The budget should have stopped the run")

    items[0] = replace(items[0], execute=execute)
    ctl = build(settings.model_copy(update={"max_model_calls": 1}), plugins=items, model=model)
    assert ctl.handle(req(question="Survey open retrieval literature")).status == "planned"
    result = ctl.handle(RUN)
    assert result.status == "error" and "budget" in result.answer.markdown
    model.generate.assert_called_once()


def test_model_cannot_invent_ids(settings):
    model = Mock()
    model.generate.return_value = Route(mode="compare")
    ctl = build(settings, plugins=plugins(), model=model)
    assert ctl.handle(req(question="Assess both retrieval methods")).status == "needs_input"
    model.generate.assert_called_once()


@pytest.mark.parametrize("tool,args,status", [
    ("compare", {}, "error"), ("random", {}, "error"), ("paper", {"paper_id": "P02"}, "error"),
    ("search", {"query": "q", "limit": 0}, "needs_input"),
    ("search", {"query": "q", "limit": "2"}, "needs_input"),
])
def test_permission_and_input_gates(settings, tool, args, status):
    items = plugins()
    blocked = Mock()
    items[2].tools["compare"] = blocked
    items[0] = replace(items[0], execute=lambda plan, ctx: ctx.call(tool, **args))
    ctl = build(settings, plugins=items)
    ctl.handle(DISCOVER)
    result = ctl.handle(RUN)
    assert result.status == status
    assert not attempts(result)
    blocked.assert_not_called()


@pytest.mark.parametrize("faults,expected", [
    ([TimeoutError(), [PAPERS["P01"]]], "done"),
    ([TimeoutError(), TimeoutError()], "error"),
    ([ToolError("TRANSIENT"), TimeoutError()], "error"),
    ([ToolError("NO_TEXT")], "insufficient"),
    ([["invalid paper"]], "error"),
])
def test_tool_faults(settings, faults, expected):
    items = plugins()
    search = Mock(side_effect=faults)
    items[0].tools["search"] = search
    ctl = build(settings, plugins=items)
    ctl.handle(DISCOVER)
    reply = ctl.handle(RUN)
    assert reply.status == expected
    assert search.call_count == len(faults)
    assert attempts(reply) == ["search"] * len(faults)
    assert ctl.handle(RUN) == reply


def test_budget_includes_retries(settings):
    items = plugins()
    items[0].tools["search"] = Mock(side_effect=TimeoutError())
    ctl = build(settings.model_copy(update={"max_tool_attempts": 1}), plugins=items)
    ctl.handle(DISCOVER)
    result = ctl.handle(RUN)
    assert result.status == "error" and "budget" in result.answer.markdown
    assert attempts(result) == ["search"]


def test_verification_required(settings):
    items = plugins()
    items[1].tools["check_refs"] = lambda **kwargs: False
    ctl = build(settings, plugins=items)
    ctl.handle(COMPARE)
    result = ctl.handle(RUN)
    assert result.status == "insufficient" and "compare" not in attempts(result)


def test_registry_and_missing_packages(settings):
    items = plugins()
    with pytest.raises(ValueError):
        Registry(items + [items[0]])
    with pytest.raises(ValueError):
        Registry([replace(items[0], tools={"compare": print})])
    missing = build(settings, plugins=[])
    assert "Missing" in missing.handle(COMPARE).answer.markdown


def test_checkpoint_replay_after_interrupt(settings):
    items = plugins()
    for item in items:
        for name, tool in item.tools.items():
            item.tools[name] = Mock(wraps=tool)
    verify = items[1].tools["check_refs"]
    verify.side_effect = KeyboardInterrupt
    ctl = build(settings, plugins=items)
    ctl.handle(COMPARE)
    with pytest.raises(KeyboardInterrupt):
        ctl.handle(RUN)
    resumed = build(settings, plugins=items)
    latest = resumed.handle(RESUME)
    assert latest.status == "planned" and latest.events[-1].outcome == "interrupted"
    verify.side_effect = None
    result = resumed.handle(RUN)
    assert result.status == "done"
    assert items[0].tools["paper"].call_count == items[1].tools["passages"].call_count == 2
    assert verify.call_count == 2
    assert len(attempts(result)) == 7
    assert [e.outcome for e in result.events if e.tool == "check_refs"] == ["interrupted", "ok"]


def test_replay_rejects_changed_sequence(settings):
    items = plugins()
    items[1].tools["check_refs"] = Mock(side_effect=KeyboardInterrupt)
    ctl = build(settings, plugins=items)
    ctl.handle(COMPARE)
    with pytest.raises(KeyboardInterrupt):
        ctl.handle(RUN)
    items[2] = replace(items[2], execute=lambda p, c: c.call("paper", paper_id="P02"))
    reply = build(settings, plugins=items).handle(RUN)
    assert reply.status == "error" and "sequence" in reply.answer.markdown
    assert len(attempts(reply)) == 5


def test_incompatible_configuration(settings):
    ctl = build(settings, plugins=plugins())
    ctl.handle(DISCOVER)
    new = build(settings.model_copy(update={"max_tokens": 44}), plugins=plugins())
    assert new.handle(RUN).status == "error"


def test_simultaneous_run_and_trace(settings):
    started, release = Event(), Event()

    def search(**kwargs):
        started.set()
        assert release.wait(5)
        return []

    items = plugins()
    items[0].tools["search"] = search
    ctl = build(settings, plugins=items)
    ctl.handle(DISCOVER)
    other = build(settings, plugins=items)
    with ThreadPoolExecutor() as pool:
        future = pool.submit(ctl.handle, RUN)
        try:
            assert started.wait(5)
            assert "busy" in other.handle(RUN).answer.markdown
            assert "busy" in other.handle(COMPARE).answer.markdown
            assert attempts(other.handle(TRACE)) == ["search"]
        finally:
            release.set()
    assert future.result().status == "done"
    assert other.handle(RUN) == future.result()


def test_crash_in_retry_does_not_grant_another_retry(settings):
    items = plugins()
    search = Mock(side_effect=[TimeoutError(), KeyboardInterrupt()])
    items[0].tools["search"] = search
    ctl = build(settings, plugins=items)
    ctl.handle(DISCOVER)
    with pytest.raises(KeyboardInterrupt):
        ctl.handle(RUN)
    reply = build(settings, plugins=items).handle(RUN)
    assert reply.status == "error" and "retry limit" in reply.answer.markdown
    assert search.call_count == 2


def test_restarted_process_reuses_completed_operations(settings):
    import subprocess
    import sys

    child = """
import os, sys
from examples.v1.fixtures import plugins
from researchos.bootstrap import build
from researchos.core.config import Settings
from researchos.contracts import Request
items = plugins()
items[1].tools["check_refs"] = lambda **kw: os._exit(23)
ctl = build(Settings(session_dir=sys.argv[1]), plugins=items)
ctl.handle(Request(session_id="s1",action="plan",question="Compare P01 and P02"))
ctl.handle(Request(session_id="s1",action="run"))
"""
    result = subprocess.run([sys.executable, "-c", child, str(settings.session_dir)], timeout=15)
    assert result.returncode == 23
    items = plugins()
    items[0].tools["paper"] = Mock(side_effect=AssertionError("Already complete"))
    items[1].tools["passages"] = Mock(side_effect=AssertionError("Already complete"))
    ctl = build(settings, plugins=items)
    assert ctl.handle(RESUME).status == "planned"
    assert ctl.handle(RUN).status == "done"
    items[0].tools["paper"].assert_not_called()
    items[1].tools["passages"].assert_not_called()


def test_size_budget_and_latest_approved_plan(settings):
    ctl = build(settings.model_copy(update={"max_tool_attempts": 2}), plugins=plugins())
    ctl.handle(DISCOVER)
    ctl.handle(COMPARE)
    result = ctl.handle(RUN)
    assert result.status == "error"
    assert attempts(result) == ["paper", "paper"]
    assert "passages" in result.answer.markdown
    assert result == ctl.handle(TRACE)


def test_wrong_answer_is_withheld(settings):
    items = plugins()
    items[1] = replace(items[1], execute=lambda p, c: Answer(markdown="Unverified conclusion"))
    ctl = build(settings, plugins=items)
    ctl.handle(req(question="/read P01 findings"))
    reply = ctl.handle(RUN)
    assert reply.status == "insufficient"
    assert "Unverified conclusion" not in reply.model_dump_json()


def test_cannot_expand_permissions_by_mutating_plan(settings):
    def execute(plan, ctx):
        plan.allowed_tools.append("compare")
        ctx.call("compare")

    items = plugins()
    items[0] = replace(items[0], execute=execute)
    ctl = build(settings, plugins=items)
    ctl.handle(DISCOVER)
    reply = ctl.handle(RUN)
    assert reply.status == "error"
    assert reply.events[-2].kind == "blocked" and reply.events[-2].tool == "compare"
    assert "compare" not in reply.plan.allowed_tools


def test_checkpointed_generation(tmp_path):
    settings = Settings(session_dir=tmp_path, max_model_calls=1)
    model = Mock()
    model.generate.return_value = Answer(markdown="Synthetic result")
    items = plugins()

    def execute(plan, ctx):
        answer = ctx.generate("Summarize", Answer)
        ctx.call("search", query=plan.question)
        return answer

    items[0] = replace(items[0], execute=execute)
    items[0].tools["search"] = Mock(side_effect=[KeyboardInterrupt(), []])
    ctl = build(settings, plugins=items, model=model)
    ctl.handle(Request(session_id="a", action="plan", question="Find papers"))
    run = Request(session_id="a", action="run")
    with pytest.raises(KeyboardInterrupt):
        ctl.handle(run)
    assert build(settings, plugins=items, model=model).handle(run).status == "done"
    model.generate.assert_called_once()
    assert "Find papers" in model.generate.call_args.args[0]
