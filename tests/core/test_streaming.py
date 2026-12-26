"""Offline checks for request-local event delivery, verification and replay."""

import json
from unittest.mock import Mock

import pytest

from examples.v1.fixtures import PAPERS, plugins
from researchos.bootstrap import build
from researchos.contracts import Request
from researchos.core.config import Settings
from researchos.demo import plugins as demo_plugins

PLAN = Request(session_id="s", action="plan", question="/read P01 accuracy")
RUN = Request(session_id="s", action="run")
RESUME = Request(session_id="s", action="resume")
CLAIM = {"statement": "Retrieval accuracy was 84%.", "passage_id": "P01-b",
         "quote": "Retrieval accuracy was 84%"}
BAD = CLAIM | {"statement": "Retrieval accuracy was 999%."}
FIRST = '{"answered": true, "claims": [' + json.dumps(CLAIM)
LAST = ', ' + json.dumps(BAD) + ']}'


class Chunks:
    def __init__(self, chunks):
        self.chunks = chunks
        self.calls = 0

    def generate(self, prompt, schema):
        self.calls += 1
        return schema.model_validate_json("".join(self.chunks), strict=True)

    def generate_stream(self, prompt, schema, on_text):
        for chunk in self.chunks:
            if isinstance(chunk, BaseException):
                raise chunk
            on_text(chunk)
        return self.generate(prompt, schema)


def harness(tmp_path, model):
    return build(Settings(session_dir=tmp_path), plugins=demo_plugins(), model=model)


def test_partial_claim_is_hidden_until_closed_and_checked(tmp_path):
    events = []

    class Instrumented(Chunks):
        def generate_stream(self, prompt, schema, on_text):
            assert events[-1].kind == "model_start"
            on_text(FIRST[:-1])
            assert not any(e.statement for e in events)
            on_text(FIRST[-1])
            assert events[-1].kind == "claim_verified"
            assert events[-1].statement == CLAIM["statement"]
            assert events[-1].ref.page == 1
            on_text(LAST)
            return self.generate(prompt, schema)

    model = Instrumented([FIRST, LAST])
    controller = harness(tmp_path, model)
    plan = controller.handle(PLAN, on_event=events.append)
    assert [e.kind for e in events] == ["plan_ready"]
    assert events[0].plan == plan.plan and model.calls == 0
    reply = controller.handle(RUN, on_event=events.append)
    assert reply.status == "done" and model.calls == 1
    assert [e.kind for e in events] == [
        "plan_ready", "tool_start", "tool_end", "tool_start", "tool_end", "model_start",
        "model_progress", "model_progress", "claim_verified", "model_progress", "model_end",
        "tool_start", "tool_end", "run_end",
    ]
    assert [e.tool for e in reply.events if e.kind == "tool"] == ["paper", "passages", "check_refs"]
    assert "999" not in repr([e.statement for e in events])
    assert "999" not in reply.answer.markdown
    assert all("999%" not in message.content for message in controller.handle(RESUME).messages)
    assert "model_progress" not in next(tmp_path.glob("*.jsonl")).read_text(encoding="utf-8")
    events.clear()
    assert controller.handle(RUN, on_event=events.append) == reply
    assert controller.handle(RESUME, on_event=events.append).messages[-1].content == reply.answer.markdown
    assert events == [] and model.calls == 1

    nonstream = harness(tmp_path / "nonstream", Chunks([FIRST, LAST]))
    nonstream.handle(PLAN)
    assert nonstream.handle(RUN).answer == reply.answer


def test_draft_streams_after_source_is_checked_and_never_enters_history(tmp_path):
    start = '{"answered":true,"claims":[{"passage_id":"P01-b","quote":"Retrieval accuracy was 84%",'
    chunks = [start, '"statement":"Retrieval', ' accuracy was 8', '4%', '."}]}']
    controller = harness(tmp_path, Chunks(chunks))
    controller.handle(PLAN)
    events = []
    result = controller.handle(RUN, on_event=events.append)
    assert result.status == "done"
    drafts = [e.draft for e in events if e.kind == "model_progress"]
    assert drafts[:4] == ["", "Retrieval", "Retrieval accuracy was", "Retrieval accuracy was 84%"]
    assert drafts[4] == ""
    assert [e.statement for e in events if e.kind == "claim_verified"] == [CLAIM["statement"]]
    assert "model_progress" not in next(tmp_path.glob("*.jsonl")).read_text(encoding="utf-8")


@pytest.mark.parametrize("change", [{"quote": "Invented source quote here"}, {"passage_id": "P02-b"},
                                    {"statement": "Accuracy was 999%."}])
def test_draft_suppresses_bad_evidence_and_unverified_numbers(tmp_path, change):
    claim = {"passage_id": CLAIM["passage_id"], "quote": CLAIM["quote"],
             "statement": CLAIM["statement"]} | change
    raw = json.dumps({"answered": True, "claims": [claim]})
    controller = harness(tmp_path, Chunks([raw[:-4], raw[-4:]]))
    controller.handle(PLAN)
    events = []
    assert controller.handle(RUN, on_event=events.append).status == "insufficient"
    assert not any(e.draft or e.statement for e in events)


@pytest.mark.parametrize("change", [
    {"quote": "a made up quote"}, {"passage_id": "P02-b"}, {"quote": "84%"},
    {"statement": "Retrieval accuracy was 99%."},
])
def test_bad_claims_never_reach_the_renderer(tmp_path, change):
    model = Chunks([json.dumps({"answered": True, "claims": [CLAIM | change]})])
    controller = harness(tmp_path, model)
    controller.handle(PLAN)
    events = []
    assert controller.handle(RUN, on_event=events.append).status == "insufficient"
    assert not any(e.kind == "claim_verified" for e in events)


def test_malformed_stream_cannot_commit_a_partial_answer(tmp_path):
    ctl = harness(tmp_path, Chunks([FIRST[:-2]]))
    ctl.handle(PLAN)
    events = []
    assert ctl.handle(RUN, on_event=events.append).status == "error"
    assert not any(e.statement for e in events)
    assert "84%" not in ctl.handle(RESUME).messages[-1].content


def test_interrupted_stream_reuses_only_completed_work(tmp_path):
    ctl = harness(tmp_path, Chunks([FIRST, KeyboardInterrupt()]))
    ctl.handle(PLAN)
    with pytest.raises(KeyboardInterrupt):
        ctl.handle(RUN, on_event=lambda event: None)
    model = Chunks([FIRST, LAST])
    reopened = harness(tmp_path, model)
    saved = reopened.handle(RESUME)
    assert saved.status == "planned" and model.calls == 0
    assert CLAIM["statement"] not in str(saved.messages)
    events = []
    reply = reopened.handle(RUN, on_event=events.append)
    assert reply.status == "done"
    assert [x.event.tool for x in events if x.kind == "checkpoint_reused"] == ["paper", "passages"]
    assert [e.outcome for e in reply.events if e.kind == "model"] == ["interrupted", "ok"]
    assert [x.event.tool for x in events if x.kind == "tool_start"] == ["check_refs"]


def test_retry_notification_and_observer_failure_are_local(tmp_path):
    items = plugins()
    search = Mock(side_effect=[TimeoutError(), [PAPERS["P01"]], []])
    items[0].tools["search"] = search
    plan = Request(session_id="s", action="plan", question="/research accuracy")
    ctl = build(Settings(session_dir=tmp_path), plugins=items)
    ctl.handle(plan)
    events = []
    assert ctl.handle(RUN, on_event=events.append).status == "done"
    assert [x.kind for x in events] == ["tool_start", "tool_end", "retry", "tool_start", "tool_end", "run_end"]
    assert events[1].event.outcome == "timeout"
    ctl.handle(plan)
    broken = Mock(side_effect=RuntimeError("broken screen"))
    assert ctl.handle(RUN, on_event=broken).status == "done"
    assert search.call_count == 3 and broken.call_count == 1
