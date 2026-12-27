"""Offline tests for result extraction. The passages are synthetic unless noted."""

import pytest
from pydantic import ValidationError

from researchos.compare.extract import (Extraction, Result, Setting, abbreviations, build_prompt, label_passages, to_finding,
                                        to_protocol)
from researchos.compare.rules import compare
from researchos.contracts import Finding, Paper, Passage
from researchos.evidence import check_refs

TEXT = ("We evaluate 5-shot prompting on the test split of DemoQA. "
        "Our method reaches 84.2% accuracy, a gain of 3 percentage points over the baseline.")
# Layout of a real extracted table: the column headers are gone.
TABLE = "Constrained Generation 28.0 37.0 (\u21919.0) 44.0 67.0 (\u219123.0) Table 1: Results of the method on various tasks."


def passage(text=TEXT, paper_id="P01", n=1):
    return Passage(id=f"{paper_id}-p{n}-1@abc", paper_id=paper_id, page=n, text=text)


def labeled(*texts):
    return label_passages([[passage(t, n=i) for i, t in enumerate(texts or (TEXT,), 1)]])[0]


def result(**changes):
    fields = dict(passage_id="1-1", quote="Our method reaches 84.2% accuracy", value=84.2, unit="%",
                  metric="accuracy", dataset="DemoQA", split="test", protocol="5-shot")
    return Result(**(fields | changes))


def test_supported_result_becomes_a_complete_finding():
    found, problems = to_finding(result(), labeled())
    assert problems == []
    assert (found.dataset, found.split, found.metric, found.protocol) == ("DemoQA", "test", "accuracy", "5-shot")
    assert (found.value, found.unit, found.ref.page) == (84.2, "%", 1)
    assert check_refs([found.ref], [passage()])


@pytest.mark.parametrize("changes, reason", [
    ({"passage_id": "9-9"}, "unknown passage_id"),
    ({"quote": "Our method reaches 99.9% accuracy", "value": 99.9}, "not in passage"),
    ({"quote": "84.2% accuracy"}, "too short"),
    ({"value": 48.2}, "does not contain the value"),
    ({"value": 84}, "does not contain the value"),
    ({"value": None}, "no value"),
    ({"unit": "points"}, "in %, not points"),
])
def test_unsupported_result_is_withheld_completely(changes, reason):
    found, problems = to_finding(result(**changes), labeled())
    assert found == Finding() and reason in problems[0]


def test_value_copied_from_another_paper_is_withheld():
    found, problems = to_finding(result(reported_from="Madaan et al. (2023)"), labeled())
    assert found == Finding() and "copied from another source (Madaan et al. (2023))" in problems[0]


@pytest.mark.parametrize("own", [None, "", " ", "null", "None", "N/A"])
def test_own_result_is_kept(own):
    assert to_finding(result(reported_from=own), labeled())[0].value == 84.2


def test_missing_result_is_an_empty_finding():
    assert to_finding(None, labeled()) == (Finding(), ["no result was extracted"])


@pytest.mark.parametrize("quote", [
    TABLE, "Constrained Generation 28.0 37.0 (\u21919.0) 44.0 67.0 (\u219123.0) Table 1: Results of the method"])
def test_table_row_without_headers_is_rejected(quote):
    found, problems = to_finding(result(quote=quote, value=67.0), labeled(TABLE))
    assert found == Finding() and "table row" in problems[0]


def test_labeled_line_with_two_numbers_is_accepted():
    text = "Standard Prompting (ours) 1 81.8 Self-Correct* 7 75.1"
    assert to_finding(result(quote=text, value=81.8), labeled(text))[0].value == 81.8


def test_quote_ending_at_a_number_includes_the_next_word():
    text = "Standard Prompting (ours) 1 81.8 Self-Correct* 7 75.1"
    source = labeled(text)
    found, _ = to_finding(result(quote="Standard Prompting (ours) 1 81.8", value=81.8), source)
    assert found.value == 81.8 and found.ref.quote == "Standard Prompting (ours) 1 81.8 Self-Correct*"
    assert check_refs([found.ref], list(source.values()))


def test_quote_between_two_table_rows_includes_both_neighbors():
    text = "Self-Correct* 7 61.1 Standard Prompting (ours) 1 81.8 Self-Correct* 7 75.1"
    source = labeled(text)
    found, _ = to_finding(result(quote="Standard Prompting (ours) 1 81.8", value=81.8), source)
    assert found.ref.quote == "61.1 Standard Prompting (ours) 1 81.8 Self-Correct*"
    assert check_refs([found.ref], list(source.values()))


def test_extending_a_quote_reveals_the_unit_and_never_completes_a_number():
    text = "The mean latency is 12.5 ms in total."
    cut = result(quote="The mean latency is 12.5", value=12.5, unit="%")
    assert to_finding(cut, labeled(text))[0].unit is None
    partial = result(quote="The mean latency is 12", value=12, unit="ms")
    assert to_finding(partial, labeled(text))[0] == Finding()


def test_bare_number_is_not_a_condition():
    assert to_finding(result(protocol="5"), labeled())[0].protocol is None


@pytest.mark.parametrize("field", ["dataset", "split", "metric", "protocol"])
def test_condition_absent_from_the_paper_becomes_null(field):
    found, problems = to_finding(result(**{field: "invented"}), labeled())
    assert getattr(found, field) is None and found.value == 84.2
    assert len(problems) == 1 and field in problems[0]


def test_condition_can_come_from_another_passage_of_the_same_paper():
    sources = labeled("Our method reaches 84.2% accuracy.", "All runs use the validation split.")
    found, _ = to_finding(result(split="validation"), sources)
    assert found.split == "validation" and found.dataset is None


def test_words_of_one_condition_cannot_come_from_different_passages():
    sources = labeled("Our method reaches 84.2% accuracy on open data.", "The domain is medical.")
    assert to_finding(result(dataset="open domain"), sources)[0].dataset is None


def test_a_gain_cannot_be_reported_as_a_score():
    quote = "a gain of 3 percentage points over the baseline"
    assert to_finding(result(quote=quote, value=3), labeled())[0] == Finding()
    assert to_finding(result(quote=quote, value=3, unit="percentage points"), labeled())[0].value == 3


def test_percent_written_in_the_quote_fills_a_missing_unit():
    assert to_finding(result(unit=None), labeled())[0].unit == "%"


def test_unit_must_be_stated_when_the_quote_has_none():
    bare = "Our method reaches 84.2 BLEU on DemoQA."
    fields = dict(quote=bare, metric="BLEU")
    assert to_finding(result(**fields), labeled(bare))[0].unit is None
    assert to_finding(result(**fields), labeled(bare + " All scores are in %."))[0].unit == "%"


def test_percent_is_deduced_only_for_a_score_that_cannot_exceed_one():
    def unit(metric, value):
        text = f"Our method reaches {value} {metric} on DemoQA."
        found, problems = to_finding(result(quote=text, metric=metric, value=value, unit=None), labeled(text))
        return found.unit, " ".join(problems)

    assert unit("accuracy", 84.2)[0] == "%" and "deduced" in unit("accuracy", 84.2)[1]
    assert unit("exact match", 44.5)[0] == "%"
    assert unit("accuracy", 0.84)[0] is None  # Never converted.
    assert unit("accuracy", 1)[0] is None
    assert unit("latency", 44.5)[0] is None


def test_abbreviations_come_from_the_passages_only():
    texts = [passage("Natural Questions (NQ) and the standard exact match metric (EM)."), passage("See Figure (AB).")]
    names = abbreviations([texts])
    assert names["NQ"] == "natural questions" and "AB" not in names
    clash = [passage("Natural Questions (NQ)."), passage("Noisy Queries (NQ).")]
    assert abbreviations([clash]) == {}


def test_a_defined_abbreviation_is_written_in_full():
    text = "Our method reaches 84.2% EM on NQ."
    found, _ = to_finding(result(quote=text, metric="EM", dataset="NQ"), labeled(text), {"NQ": "natural questions"})
    assert (found.dataset, found.metric) == ("natural questions", "EM")
    # The paper only writes NQ, and the other paper defines it.
    fields = dict(quote=text, metric="EM", dataset="Natural Questions")
    assert to_finding(result(**fields), labeled(text), {"NQ": "natural questions"})[0].dataset == "Natural Questions"
    assert to_finding(result(**fields), labeled(text))[0].dataset is None


def test_method_name_is_not_a_protocol():
    row = "| Standard prompting | DemoQA accuracy: 84.2 |"
    fields = dict(quote="Standard prompting | DemoQA accuracy: 84.2", unit=None)
    found, problems = to_finding(result(**fields, protocol="standard prompting"), labeled(row))
    assert found.protocol is None and "name of the method" in " ".join(problems)
    row = "| 5-shot | DemoQA accuracy: 84.2 |"
    fields["quote"] = "5-shot | DemoQA accuracy: 84.2"
    assert to_finding(result(**fields, protocol="5-shot"), labeled(row))[0].protocol == "5-shot"


def test_caption_joined_to_a_later_row_keeps_the_row():
    text = "Table 2: Scores.\n| Base model | DemoQA: 70.1 |\n| Ours with search | DemoQA: 84.2 |"
    found, _ = to_finding(result(quote="Table 2: Scores. | Ours with search | DemoQA: 84.2 |"), labeled(text))
    assert found.value == 84.2 and "Ours" in found.ref.quote and "Base" not in found.ref.quote


def test_other_units_and_negative_values():
    text = "The mean latency is 12.5 ms and the score change was -4.5 overall."
    found, _ = to_finding(result(quote="The mean latency is 12.5 ms", value=12.5, unit="ms"), labeled(text))
    assert found.unit == "ms"
    quote = "the score change was -4.5 overall"
    assert to_finding(result(quote=quote, value=-4.5, unit=None), labeled(text))[0].value == -4.5
    assert to_finding(result(quote=quote, value=4.5, unit=None), labeled(text))[0] == Finding()


def test_labels_keep_papers_apart_and_prompt_hides_long_ids():
    first, second = label_passages([[passage()], [passage(paper_id="P02")]])
    assert list(first) == ["1-1"] and list(second) == ["2-1"]
    assert to_finding(result(passage_id="2-1"), first)[0] == Finding()
    paper = Paper(id="P02", title="Title P02", year=2025, abstract="", source_url="", pdf_path="x.pdf")
    prompt = build_prompt("Compare accuracy", paper, second)
    assert "Title P02" in prompt and '"2-1"' in prompt and "@abc" not in prompt
    assert "failed these checks" not in prompt and "other paper is about" not in prompt
    assert "- wrong value" in build_prompt("q", paper, second, problems=["wrong value"])
    assert "other paper is about: DemoQA" in build_prompt("q", paper, second, "DemoQA")


def test_model_output_is_strictly_validated():
    assert Extraction.model_validate_json('{"result": null}').result is None
    with pytest.raises(ValidationError):
        Extraction.model_validate({"result": result().model_dump() | {"winner": True}})
    skipped = result().model_dump(exclude={"metric"})
    with pytest.raises(ValidationError):
        Extraction.model_validate({"result": skipped})


def test_extracted_findings_work_with_the_rules():
    left, _ = to_finding(result(), labeled())
    other = label_passages([[], [passage(TEXT.replace("test", "validation").replace("84.2", "81.2"), "P02")]])[1]
    right, _ = to_finding(result(passage_id="2-1", quote="Our method reaches 81.2% accuracy", value=81.2,
                                 split="validation"), other)
    assert compare(left, right).verdict == "incompatible"
    assert compare(left, to_finding(None, other)[0]).verdict == "insufficient"


REBUILT = ("Table 1: Results of the method on various tasks.\n"
           "| Dialogue Response | GPT-3.5 Base: 36.4 | ChatGPT Base: 40.1 | ChatGPT +Refine: 59.9 |\n"
           "| Constrained Generation | GPT-3.5 Base: 28.0 | ChatGPT Base: 44.0 | ChatGPT +Refine: 67.0 |")


@pytest.mark.parametrize("quote", [
    "ChatGPT +Refine: 67.0", "Constrained Generation | GPT-3.5 Base: 28.0 | ChatGPT Base: 44.0 | ChatGPT +Refine: 67.0",
])
def test_rebuilt_table_row_is_cited_from_its_name(quote):
    found, _ = to_finding(result(quote=quote, value=67.0, unit=None, metric=None, dataset=None, split=None,
                                 protocol=None), labeled(REBUILT))
    assert found.value == 67.0
    assert found.ref.quote == REBUILT.split("\n")[2].strip("| ")
    assert check_refs([found.ref], [passage(REBUILT)])


@pytest.mark.parametrize("quote", ["ChatGPT Base: 44.0", "| ChatGPT Base: 44.0 |"])
def test_rebuilt_table_quote_stops_after_the_reported_value(quote):
    found, _ = to_finding(result(quote=quote, value=44.0, unit=None), labeled(REBUILT))
    assert found.ref.quote == "Constrained Generation | GPT-3.5 Base: 28.0 | ChatGPT Base: 44.0"


def test_value_from_another_rebuilt_row_is_withheld():
    found, problems = to_finding(result(quote="ChatGPT Base: 44.0", value=40.1, unit=None), labeled(REBUILT))
    assert found == Finding() and "does not contain the value" in problems[0]


@pytest.mark.parametrize("sentence, split", [
    ("Scores use the test set.", "test"),
    ("Table 1 gives open-domain test scores.", "test"),
    ("We sample 500 validation questions.", "test"),
    ("We insert a sentence to test performance gains.", "test"),
])
def test_split_must_be_named_as_a_split(sentence, split):
    quote = "Our method reaches 84.2% accuracy"
    found, _ = to_finding(result(split=split), labeled(f"{quote} with 5-shot prompts on DemoQA. {sentence}"))
    assert found.split == (split if "test set" in sentence or "test scores" in sentence else None)


@pytest.mark.parametrize("text, quote, found", [
    # Shortened from real papers: RAG, Fusion-in-Decoder and Cannot Self-Correct.
    ("Table 1: Open-Domain QA Test Scores. | RAG sequence model | NQ: 44.5 |", "Table 1: Open-Domain QA Test Scores", True),
    ("The open-domain version of NaturalQuestions has short answers.", "The open-domain version of NaturalQuestions", True),
    ("Table 1: On TriviaQA, we use the open domain test set. | FiD large model | NQ: 44.5 |",
     "Table 1: On TriviaQA, we use the open domain test set", False),
    ("We test models in an open-domain setting on the same set.", "We test models in an open-domain setting", False),
])
def test_protocol_must_belong_to_the_result(text, quote, found):
    score = "| Method name here | NQ: 44.5 |"
    sources = labeled(text, score)
    cited = "1-1" if "44.5" in text else "1-2"
    ref = to_finding(result(passage_id=cited, quote=text[text.index("| "):] if cited == "1-1" else score,
                            value=44.5, unit=None), sources)[0].ref
    finding = Finding(dataset="Natural Questions", value=44.5, ref=ref)
    protocol, source = to_protocol(Setting(passage_id="1-1", quote=quote, protocol="open-domain"), sources, finding, {})
    assert (protocol, source is not None) == (("open-domain", True) if found else (None, False))


def test_generic_prompting_is_not_a_protocol():
    text = TEXT + " We use standard prompting."
    for name in ("standard prompting", "prompting"):
        assert to_finding(result(protocol=name), labeled(text))[0].protocol is None
    assert to_finding(result(protocol="5-shot prompting"), labeled(text))[0].protocol == "5-shot prompting"
