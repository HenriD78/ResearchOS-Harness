"""Offline tests for the comparison rules. All results are synthetic."""

from dataclasses import replace

import pytest

from researchos.bootstrap import build
from researchos.compare.rules import compare
from researchos.contracts import Finding, Ref, Request
from researchos.core.config import Settings
from researchos.demo.fixtures import plugins


def finding(paper_id="P01", **changes):
    ref = Ref(paper_id=paper_id, passage_id=f"{paper_id}-a", page=1, quote="synthetic result")
    fields = dict(dataset="DemoQA", split="test", metric="accuracy", protocol="5-shot",
                  value=84.0, unit="%", ref=ref)
    return Finding(**(fields | changes))


def test_matching_conditions_report_the_difference():
    result = compare(finding(), finding("P02", value=81.0))
    assert result.verdict == "comparable"
    assert "3 percentage points higher" in result.reason
    assert "does not show statistical significance" in result.reason


@pytest.mark.parametrize("left, right, text", [
    (81.0, 84.0, "3 percentage points lower"),
    (84.3, 81.2, "3.1 percentage points higher"),
    (110.0, 10.0, "100 percentage points higher"),
    (84.0, 84.0, "same value"),
])
def test_difference_is_exact_and_directional(left, right, text):
    assert text in compare(finding(value=left), finding("P02", value=right)).reason


def test_other_units_keep_their_name():
    result = compare(finding(metric="latency", value=12.5, unit="ms"),
                     finding("P02", metric="latency", value=10.0, unit="ms"))
    assert "2.5 ms higher" in result.reason


@pytest.mark.parametrize("field, other", [
    ("dataset", "OtherQA"), ("split", "validation"), ("metric", "F1"),
    ("protocol", "zero-shot"), ("unit", "points"),
])
def test_one_different_condition_blocks_the_ranking(field, other):
    result = compare(finding(), finding("P02", value=81.0, **{field: other}))
    assert result.verdict == "incompatible"
    assert field in result.reason and other in result.reason
    assert "higher" not in result.reason and "lower" not in result.reason


def test_every_different_condition_is_listed():
    result = compare(finding(), finding("P02", split="validation", metric="F1"))
    assert "split (test vs validation)" in result.reason and "metric (accuracy vs F1)" in result.reason


@pytest.mark.parametrize("field", ["dataset", "split", "metric", "protocol", "unit", "value", "ref"])
@pytest.mark.parametrize("side", ["first", "second"])
def test_missing_information_is_insufficient(field, side):
    complete, partial = finding(), finding("P02", **{field: None})
    result = compare(partial, complete) if side == "first" else compare(complete, partial)
    name = "reference" if field == "ref" else field
    assert result.verdict == "insufficient" and f"{side} result: {name}" in result.reason


def test_blank_text_is_missing_but_zero_is_a_value():
    assert compare(finding(split="  "), finding("P02")).verdict == "insufficient"
    assert compare(finding(value=0.0), finding("P02")).verdict == "comparable"


def test_known_difference_is_enough_even_if_another_condition_is_missing():
    result = compare(finding(), finding("P02", split="validation", protocol=None))
    assert result.verdict == "incompatible"
    assert "split (test vs validation)" in result.reason and "second result: protocol" in result.reason


@pytest.mark.parametrize("field", ["value", "ref"])
def test_no_result_is_insufficient_even_with_a_known_difference(field):
    assert compare(finding(), finding("P02", split="validation", **{field: None})).verdict == "insufficient"


def test_condition_missing_from_both_papers_is_insufficient():
    assert compare(finding(protocol=None), finding("P02", protocol=None)).verdict == "insufficient"


@pytest.mark.parametrize("changes", [
    {"split": " TEST "}, {"dataset": "demoqa"}, {"protocol": "5 shot"}, {"unit": "percent"},
])
def test_spelling_variants_match(changes):
    assert compare(finding(), finding("P02", **changes)).verdict == "comparable"


def test_units_are_never_converted():
    assert compare(finding(), finding("P02", value=0.81, unit="fraction")).verdict == "incompatible"


def test_findings_are_returned_unchanged_and_in_order():
    left, right = finding(split=" TEST "), finding("P02")
    result = compare(left, right)
    assert (result.left, result.right) == (left, right)


@pytest.mark.parametrize("matched, verdict", [(False, "incompatible"), (True, "comparable")])
def test_rules_work_through_the_controller(tmp_path, matched, verdict):
    items = plugins(matched=matched)
    items[2] = replace(items[2], tools={"compare": compare})
    controller = build(Settings(session_dir=tmp_path), plugins=items)
    controller.handle(Request(session_id="s", action="plan", mode="compare",
                              question="Compare retrieval accuracy", paper_ids=["P01", "P02"]))
    reply = controller.handle(Request(session_id="s", action="run"))
    assert reply.status == "done" and reply.answer.verdict == verdict
    assert [e.tool for e in reply.events if e.kind == "tool"] == [
        "paper", "paper", "passages", "passages", "check_refs", "compare"]


@pytest.mark.parametrize("name, left, right, verdict", [
    ("dataset", "NaturalQuestions", "Natural Questions", "comparable"),
    ("dataset", "NQ", "Natural Questions", "insufficient"),
    ("dataset", "NQ", "TriviaQA", "incompatible"),
    ("metric", "exact match", "exact match accuracy", "insufficient"),
    ("split", "test set", "test", "comparable"),
    ("split", "test set", "validation set", "incompatible"),
    ("protocol", "5-shot prompting", "5-shot", "comparable"),
    ("protocol", "Open-Domain QA", "open domain", "comparable"),
    ("protocol", "few-shot", "5-shot", "insufficient"),
    ("protocol", "few-shot", "zero-shot", "incompatible"),
    ("protocol", "8-shot chain of thought", "5-shot", "incompatible"),
    ("protocol", "open-book", "closed-book", "incompatible"),
    ("protocol", "3 runs", "greedy decoding", "insufficient"),
])
def test_different_names_are_not_always_different_conditions(name, left, right, verdict):
    for a, b in ((left, right), (right, left)):
        result = compare(finding(**{name: a}), finding("P02", **{name: b}))
        assert result.verdict == verdict
        assert verdict == "comparable" or f"{name} ({a} vs {b})" in result.reason


def test_dataset_name_in_the_metric_is_ignored():
    assert compare(finding(metric="DemoQA accuracy"), finding("P02", metric="accuracy on DemoQA")).verdict == "comparable"
    assert compare(finding(metric="DemoQA accuracy"), finding("P02", metric="DemoQA F1")).verdict == "incompatible"


def test_insufficient_says_what_already_matches():
    reason = compare(finding(), finding("P02", protocol=None)).reason
    assert "Already matching: dataset, split, metric, unit" in reason and "not ranked" in reason
    assert "Already matching" not in compare(finding(), finding("P02", value=None)).reason
