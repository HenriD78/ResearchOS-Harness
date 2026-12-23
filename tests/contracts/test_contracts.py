import pytest
from pydantic import ValidationError

from researchos.contracts import Finding, Passage, Reply, Request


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
