from pathlib import Path

import pytest
from pydantic import ValidationError

from researchos.contracts import Event, Finding, Passage, Reply, Request


def test_v1_defaults_and_round_trip():
    req = Request(session_id="s1", action="run")
    req.paper_ids.append("P01")
    assert Request(session_id="s2", action="trace").paper_ids == []
    assert Finding().value is None
    reply = Reply(session_id="s1", status="needs_input")
    assert Reply.model_validate_json(reply.model_dump_json()) == reply


@pytest.mark.parametrize("data", [
    {"action": "execute"}, {"action": "run", "allowed_tools": ["compare"]},
    {"action": "plan", "mode": "admin"}, {"action": "plan", "paper_ids": [" "]},
])
def test_bad_request(data):
    with pytest.raises(ValidationError):
        Request(session_id="s1", **data)


def test_one_based_pages():
    with pytest.raises(ValidationError):
        Passage(id="a", paper_id="P01", page=0, text="Evidence")


def test_file_event_round_trip():
    event = Event(step=1, kind="tool", outcome="ok", tool="edit", path="notes/review.md")
    assert Event.model_validate_json(event.model_dump_json()) == event
    assert Event(step=1, kind="tool", outcome="ok", tool="paper").path is None
    reply = Reply.model_validate_json(Path("examples/v1/workspace_result.json").read_bytes(), strict=True)
    assert reply.events[2].path == event.path
    assert Reply.model_validate_json(reply.model_dump_json(), strict=True) == reply


def test_passage_event_round_trip():
    event = Event.model_validate_json(Path("examples/v1/passage_event.json").read_bytes(), strict=True)
    assert event.retrieval.method == "embeddinggemma"
    assert event.retrieval.embedding_requests == 1
    assert event.retrieval.query_count == 3 and event.retrieval.section_count == 4
    assert event.retrieval.estimated_evidence_tokens == 2184
    assert Event.model_validate_json(event.model_dump_json(), strict=True) == event
    assert Event(step=1, kind="tool", tool="passages", outcome="ok").retrieval is None


def test_resume_fixture_and_transcript_contract():
    fixture = Path("examples/v1/resume.json")
    reply = Reply.model_validate_json(fixture.read_bytes(), strict=True)
    assert Reply.model_validate_json(reply.model_dump_json(), strict=True) == reply
    assert reply.tokens.history_tokens == 30
    assert reply.tokens.input_tokens == reply.tokens.output_tokens == 0
    assert Reply.model_validate(reply.model_dump(exclude={"tokens"})).tokens is None
    assert [message.role for message in reply.messages] == ["user", "assistant"]
    assert reply.messages[-1].content == reply.answer.markdown
    assert Reply(session_id="other", status="done").messages == []
    with pytest.raises(ValidationError):
        Reply(session_id="s", status="done", messages=[reply.messages[0].model_dump() | {"role": "tool"}])
