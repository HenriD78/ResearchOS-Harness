"""The runner with scripted models and made-up papers. No network, no real results."""

import json
from unittest.mock import Mock

import pytest

from evaluation import runner
from evaluation.baseline import Output
from evaluation.fixtures.faults import FAULTS, Setup, load_setups
from evaluation.runner import Case, Unavailable, load_cases, run_all, run_case
from examples.v1.fixtures import plugins
from researchos.core.config import Settings
from researchos.core.providers.base import ProviderError

IDENTITY = {"split": "dev", "code": "abc", "settings": {}}


def answer(prompt, schema):
    assert schema is Output  # The fixture skills never call the model.
    return Output(status="done", answer="Answer", verdict=None, paper_ids=[], citations=[])


def model():
    return Mock(spec=["generate"], generate=Mock(side_effect=answer))


def case(actions=("run",), expected="done", id="T-01", **request):
    request = dict(session_id=id, action="plan", mode="compare", question="Compare retrieval accuracy",
                   paper_ids=["P01", "P02"]) | request
    return Case(id=id, request=request, actions=list(actions), expected=expected, required_evidence=["secret label"])


def run(item, system="harness", setup=Setup(), using=None):
    return run_case(item, system, Settings(), setup, plugins=plugins(), model=using or model())


def test_harness_output_has_the_trace_counts_and_verdict():
    result = run(case())
    assert (result["status"], result["verdict"], result["tool_calls"], result["model_calls"]) == ("done", "incompatible", 6, 0)
    assert [step["action"] for step in result["steps"]] == ["plan", "run"]
    assert result["steps"][1]["reply"]["events"]
    json.dumps(result)


def test_baseline_gets_the_question_but_not_the_expected_answer():
    using = model()
    result = run(case(), "baseline", using=using)
    assert (result["tool_calls"], result["model_calls"]) == (4, 1)
    assert [step["action"] for step in result["steps"]] == ["plan", "run"] and "skipped" in result["steps"][1]
    prompt = using.generate.call_args.args[0]
    assert "Compare retrieval accuracy" in prompt and "secret label" not in prompt


def test_restart_keeps_the_saved_run_and_counts_its_calls_once():
    result = run(case(["run", "restart", "resume", "trace", "run"]))
    replies = [step["reply"] for step in result["steps"] if "reply" in step]
    assert replies[-1]["events"] == replies[1]["events"] and result["tool_calls"] == 6


def test_calls_of_a_follow_up_question_are_added():
    follow_up = {"session_id": "T-01", "action": "plan", "mode": "discover", "question": "retrieval"}
    assert run(case(["run", follow_up, "run"]))["tool_calls"] == 7


def test_runs_do_not_share_sessions():
    assert run(case()) | {"seconds": 0, "steps": 0} == run(case()) | {"seconds": 0, "steps": 0}


@pytest.mark.parametrize("fault, status, counts", [
    ("search_timeout", "error", {"tool_calls": 2, "failed_tool_calls": 2}),
    ("unauthorized_compare", "error", {"tool_calls": 0, "blocked_calls": 1}),
])
def test_faults_reach_the_harness(fault, status, counts):
    result = run(case(mode="discover", paper_ids=[]), setup=Setup(fault=fault))
    assert result["status"] == status and counts.items() <= result.items()


def test_the_same_fault_reaches_the_baseline():
    result = run(case(paper_ids=[]), "baseline", Setup(fault="search_timeout"))
    assert (result["tool_calls"], result["failed_tool_calls"], result["model_calls"]) == (1, 1, 1)


def test_setup_changes_the_limit_of_both_systems():
    setup = Setup(settings={"max_tool_attempts": 2})
    assert [run(case(), system, setup)["tool_calls"] for system in runner.SYSTEMS] == [2, 2]


def test_every_setup_belongs_to_a_known_case():
    setups = load_setups()
    known = {c.id for split in ("dev", "test") for c in load_cases(split)}
    assert {name for name in setups if not name.startswith("S2-")} <= known  # S2 arrives with discovery.
    assert {s.fault for s in setups.values() if s.fault} == set(FAULTS)


@pytest.mark.parametrize("message", [
    "Gemini service unavailable (HTTP 503).", "Gemini request failed. Check model, credentials and quota.",
    "Set GOOGLE_AI_STUDIO in the environment or .env.", "Check the local Ollama server and port.",
])
def test_service_or_setup_problem_is_not_a_result(message):
    using = Mock(spec=["generate"], generate=Mock(side_effect=ProviderError(message)))
    with pytest.raises(Unavailable):
        run(case(), "baseline", using=using)


@pytest.mark.parametrize("message", ["Gemini response incomplete or blocked.", "Empty Gemini response.",
                                     "Ollama response incomplete or truncated.", "Invalid Ollama response."])
def test_bad_model_answers_are_results(message):
    using = Mock(spec=["generate"], generate=Mock(side_effect=ProviderError(message)))
    result = run(case(), "baseline", using=using)
    assert (result["status"], result["failed_model_calls"]) == ("error", 1)


def test_one_file_per_case_and_system_after_an_outage(tmp_path):
    outage = ProviderError("Gemini request failed (HTTP 429). Check model, credentials and quota.")
    using = Mock(spec=["generate"], generate=Mock(side_effect=[outage, answer("", Output), answer("", Output)]))
    waits = []
    cases = [case(), case(id="T-02")]
    assert run_all(cases, tmp_path / "r", Settings(), IDENTITY, sleep=waits.append, plugins=plugins(), model=using)
    assert sorted(p.name for p in (tmp_path / "r").iterdir()) == [
        "T-01.baseline.json", "T-01.harness.json", "T-02.baseline.json", "T-02.harness.json", "run.json"]
    saved = json.loads((tmp_path / "r" / "T-01.baseline.json").read_text(encoding="utf-8"))
    assert saved["outages"] == 1 and waits == [10]


def test_long_outage_stops_and_the_same_command_continues(tmp_path):
    down = Mock(spec=["generate"], generate=Mock(side_effect=ProviderError("Gemini service unavailable (HTTP 503).")))
    options = dict(sleep=lambda seconds: None, plugins=plugins())
    assert not run_all([case()], tmp_path, Settings(), IDENTITY, model=down, **options)
    assert not (tmp_path / "T-01.baseline.json").exists()
    before = (tmp_path / "T-01.harness.json").read_bytes()
    assert run_all([case()], tmp_path, Settings(), IDENTITY, model=model(), **options)
    assert (tmp_path / "T-01.baseline.json").exists() and (tmp_path / "T-01.harness.json").read_bytes() == before


def test_results_of_different_code_are_never_mixed(tmp_path):
    options = dict(plugins=plugins(), model=model())
    run_all([case()], tmp_path, Settings(), IDENTITY, **options)
    with pytest.raises(SystemExit, match="different code"):
        run_all([case()], tmp_path, Settings(), IDENTITY | {"code": "changed"}, **options)
