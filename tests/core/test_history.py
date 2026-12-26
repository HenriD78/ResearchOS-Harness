"""Exercise context construction through approved runs with scripted providers."""

import json
from dataclasses import replace
from unittest.mock import Mock

import pytest

from examples.v1.fixtures import plugins
from researchos.bootstrap import build
from researchos.contracts import Answer, Request
from researchos.core.config import Settings
from researchos.core.history import Summary
from researchos.core.providers.base import ProviderError


def request(action="plan", question="", session_id="study"):
    return Request(session_id=session_id, action=action, question=question)


RUN = request("run")
RESUME = request("resume")
TRACE = request("trace")


def prepare(tmp_path, model, *, max_model_calls=3):
    settings = Settings(session_dir=tmp_path, max_model_calls=max_model_calls,
                        history_budget=150, keep_recent_tokens=100, summary_max_tokens=50)
    items = plugins()
    ctl = build(settings, plugins=items, model=model)
    for question in ("/research old topic " + "x" * 650, "/research latest topic"):
        assert ctl.handle(request(question=question)).status == "planned"
        assert ctl.handle(RUN).status == "done"
    model.generate.assert_not_called()
    return settings, items


def generate(plan, ctx):
    return ctx.generate("Answer the current question.", Answer)


def log_entries(tmp_path):
    path, = tmp_path.glob("*.jsonl")
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_model_summary_keeps_recent_turn_and_full_transcript(tmp_path):
    model = Mock()
    settings, items = prepare(tmp_path, model)
    items[0] = replace(items[0], execute=generate)
    ctl = build(settings, plugins=items, model=model)
    assert ctl.handle(request(question="/research current question")).status == "planned"
    before = ctl.handle(RESUME)
    assert len(before.messages) == 10
    model.generate.assert_not_called()

    model.generate.side_effect = [Summary(summary="Earlier work on P01."), Answer(markdown="Answer")]
    result = ctl.handle(RUN)
    assert result.status == "done"
    assert result.tokens.history_tokens < before.tokens.history_tokens
    summary_call, draft_call = model.generate.call_args_list
    assert "old topic" in summary_call.args[0] and "latest topic" not in summary_call.args[0]
    assert summary_call.args[1] is Summary
    prompt = draft_call.args[0]
    assert "old topic" not in prompt
    assert "Earlier work on P01." in prompt and "/research latest topic" in prompt
    assert "current question" in prompt and "operation_start" not in prompt
    assert [e.outcome for e in result.events if e.kind == "model"] == ["ok", "ok"]
    compact, = [e for e in log_entries(tmp_path) if e["type"] == "compaction"]
    assert compact["source"] == "model"
    restored = build(settings, plugins=items, model=model)
    messages = restored.handle(RESUME).messages
    assert len(messages) == 12 and "x" * 650 in messages[0].content
    assert compact["firstKeptEntryId"] == messages[4].id
    assert restored.handle(TRACE) == restored.handle(RUN) == result
    assert model.generate.call_count == 2

    model.generate.side_effect = [Answer(markdown="Next answer")]
    assert restored.handle(request(question="/research another")).status == "planned"
    assert restored.handle(RUN).status == "done"
    assert model.generate.call_count == 3
    assert "Earlier work on P01." in model.generate.call_args.args[0]
    assert "current question" in model.generate.call_args.args[0]


@pytest.mark.parametrize("failure", [
    ProviderError("Summary unavailable."), {"invalid": "shape"}, TimeoutError(), None,
])
def test_local_fallback_with_or_without_budget(tmp_path, failure):
    model = Mock()
    settings, items = prepare(tmp_path, model, max_model_calls=1 if failure is None else 2)
    items[0] = replace(items[0], execute=generate)
    model.generate.side_effect = ([] if failure is None else [failure]) + [Answer(markdown="Answer")]
    ctl = build(settings, plugins=items, model=model)
    assert ctl.handle(request(question="/research current")).status == "planned"
    result = ctl.handle(RUN)
    assert result.status == "done"
    assert model.generate.call_count == settings.max_model_calls
    assert "latest topic" in model.generate.call_args.args[0]
    compact, = [e for e in log_entries(tmp_path) if e["type"] == "compaction"]
    assert compact["source"] == "local"
    assert len(compact["summary"]) <= settings.summary_max_tokens * 4
    assert compact["summary"] in model.generate.call_args.args[0]


def test_compaction_and_generation_replay_after_interrupt(tmp_path):
    model = Mock()
    settings, items = prepare(tmp_path, model, max_model_calls=2)

    def interrupted(plan, ctx):
        draft = generate(plan, ctx)
        ctx.call("search", query=plan.question)
        return draft

    items[0] = replace(items[0], execute=interrupted)
    items[0].tools["search"] = Mock(side_effect=[KeyboardInterrupt(), []])
    model.generate.side_effect = [Summary(summary="First study."), Answer(markdown="Saved answer")]
    ctl = build(settings, plugins=items, model=model)
    ctl.handle(request(question="/research current"))
    with pytest.raises(KeyboardInterrupt):
        ctl.handle(RUN)
    ctl = build(settings, plugins=items, model=model)
    result = ctl.handle(RUN)
    assert result.status == "done" and result.answer.markdown == "Saved answer"
    assert model.generate.call_count == 2
    assert len([e for e in log_entries(tmp_path) if e["type"] == "compaction"]) == 1


def test_repeated_compaction_includes_previous_summary(tmp_path):
    model = Mock()
    settings, items = prepare(tmp_path, model)
    items[0] = replace(items[0], execute=generate)
    model.generate.side_effect = [
        Summary(summary="First topic."), Answer(markdown="y" * 700),
        Summary(summary="Both topics."), Answer(markdown="Done."),
    ]
    for question in ("first question", "second question"):
        ctl = build(settings, plugins=items, model=model)
        assert ctl.handle(request(question="/research " + question)).status == "planned"
        assert ctl.handle(RUN).status == "done"
    assert "First topic." in model.generate.call_args_list[2].args[0]
    assert "Both topics." in model.generate.call_args_list[3].args[0]
    assert len(ctl.handle(RESUME).messages) == 16


def test_interrupted_compaction_falls_back_without_spending_another_call(tmp_path):
    model = Mock()
    settings, items = prepare(tmp_path, model, max_model_calls=2)
    items[0] = replace(items[0], execute=generate)
    model.generate.side_effect = [KeyboardInterrupt(), Answer(markdown="Answer")]
    ctl = build(settings, plugins=items, model=model)
    ctl.handle(request(question="/research current"))
    with pytest.raises(KeyboardInterrupt):
        ctl.handle(RUN)
    result = build(settings, plugins=items, model=model).handle(RUN)
    assert result.status == "done"
    assert model.generate.call_count == 2
    assert [e["source"] for e in log_entries(tmp_path) if e["type"] == "compaction"] == ["local"]


def test_over_budget_evidence_stops_before_generation(tmp_path):
    settings = Settings(session_dir=tmp_path)
    items = plugins()
    items[0] = replace(items[0], execute=lambda p, c: c.generate("x" * 33000, Answer))
    model = Mock()
    ctl = build(settings, plugins=items, model=model)
    ctl.handle(request(question="/research current"))
    result = ctl.handle(RUN)
    assert result.status == "insufficient" and "context budget" in result.answer.markdown
    model.generate.assert_not_called()
