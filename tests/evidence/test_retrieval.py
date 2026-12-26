import pytest

pytest.importorskip("pymupdf")

from examples.reading.demo import write_pdf
from researchos.contracts import Paper
from researchos.evidence import passages
from researchos.evidence.retrieval import terms

FILLER = ("Neural models map long input sequences onto dense vectors and pass them through "
          "stacked layers before a final projection returns a distribution over the vocabulary, "
          "which the decoder samples one symbol at a time.")


@pytest.fixture
def paper(tmp_path):
    path = write_pdf(tmp_path / "a.pdf", [
        ["Abstract", "We present a retriever for questions about chemistry."],
        [FILLER],
        ["3 Evaluation", "We evaluated accuracy on the DemoQA test split and obtained 84% accuracy."],
        [FILLER.replace("Neural", "Large"), "We thank the reviewers."],
        ["References", "Smith. 2019. Accuracy accuracy accuracy on DemoQA test split. In EMNLP."],
    ])
    return Paper(id="P01", title="T", year=2025, abstract="", source_url="", pdf_path=path)


def pages(found):
    return [p.page for p in found]


def test_best_passage_first_and_repeatable(paper):
    found = passages(paper, "Which accuracy did the evaluation report on DemoQA?")
    assert found[0].page == 3 and "84%" in found[0].text
    assert found == passages(paper, "Which accuracy did the evaluation report on DemoQA?")


def test_reference_list_ranks_below_the_papers_own_result(paper):
    assert pages(passages(paper, "accuracy on DemoQA")) == [3, 5]


def test_k_limits_results(paper):
    assert len(passages(paper, "sequences accuracy retriever", k=1)) == 1
    assert len(passages(paper, "sequences accuracy retriever layers reviewers")) == 4


def test_no_match_returns_an_empty_list(paper):
    assert passages(paper, "zebrafish genome") == []


def test_complementary_queries_cover_distinct_sections(paper):
    found = passages(paper, "chemistry retriever", k=3,
                     queries=["retriever evaluation accuracy", "retriever input sequences"])
    assert len({p.id for p in found}) == len(found) == 3
    assert {1, 3} <= set(pages(found))
    assert any(p.section == "3 Evaluation" for p in found)
    restricted = passages(paper, "page 1 retriever", k=3, queries=["evaluation accuracy"])
    assert pages(restricted) == [1]


def test_page_restricts_retrieval(paper):
    assert pages(passages(paper, "What accuracy is on page 3?")) == [3]
    assert set(pages(passages(paper, "What does page 2 say?"))) == {2}
    assert passages(paper, "What does page 99 say?") == []


def test_question_without_content_words_opens_the_paper(paper):
    assert passages(paper, "Summarize P01")[0].page == 1


def test_terms_merge_inflections_and_line_end_hyphens():
    assert len(set(terms("evaluate evaluated evaluation evaluating evaluates"))) == 1
    assert terms("transduc- tion") == terms("transduction")
    assert terms("41.8 BLEU") == ["41.8", "bleu"]
