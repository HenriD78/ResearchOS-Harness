import json
from pathlib import Path

import pytest

from researchos.contracts import Passage, Ref
from researchos.evidence import check_refs, locate

TEXT = "The \ufb01nal model reaches 8.4% error,\nand 84% accuracy on the state-of-the-art test split."
PASSAGE = Passage(id="P01-p2-1", paper_id="P01", page=2, text=TEXT)


def ref(quote="84% accuracy", **changes):
    return Ref(**{"paper_id": "P01", "passage_id": "P01-p2-1", "page": 2, "quote": quote} | changes)


def test_exact_quote_passes_after_whitespace_normalization():
    assert check_refs([ref("8.4%  error, and\n84% accuracy")], [PASSAGE])


@pytest.mark.parametrize("changes", [
    {"page": 3}, {"paper_id": "P02"}, {"passage_id": "P01-p2-2"},
    {"quote": "94% accuracy"}, {"quote": "84% Accuracy"},
])
def test_any_wrong_field_fails(changes):
    assert not check_refs([ref(**changes)], [PASSAGE])


@pytest.mark.parametrize("quote", ["4% accuracy", "4% error", "8", "84% accurac"])
def test_part_of_a_number_or_word_is_not_a_quote(quote):
    assert not check_refs([ref(quote)], [PASSAGE])


def test_all_references_must_pass():
    assert not check_refs([ref(), ref("invented words")], [PASSAGE])
    assert not check_refs([], [PASSAGE])
    assert not check_refs([ref()], [])


def test_locate_returns_the_source_wording():
    assert locate('"the final model reaches 8.4% error, and 84% accuracy."', TEXT) == (
        "The \ufb01nal model reaches 8.4% error, and 84% accuracy")
    assert locate("state of the art test split", TEXT) == "state-of-the-art test split"
    assert locate("transduction models", "sequence transduc- tion models") == "transduc- tion models"


@pytest.mark.parametrize("quote", ["", "...", "4% error", "94% accuracy",
                                   "The final model ... accuracy"])
def test_locate_rejects_changed_content(quote):
    assert locate(quote, TEXT) is None


def test_published_samples():
    path = Path(__file__).parents[2] / "examples" / "reading" / "sample.json"
    sample = json.loads(path.read_text(encoding="utf-8"))
    found = [Passage(**p) for p in sample["passages"]]
    assert check_refs([Ref(**r) for r in sample["valid_refs"]], found)
    for bad in sample["invalid_refs"]:
        assert not check_refs([Ref(**bad)], found), bad


@pytest.mark.parametrize("text,quote", [
    ("Change was −3% overall", "3% overall"), ("Change was - 3% overall", "3% overall"),
    ("Change was +3% overall", "3% overall"), ("Change was −3%", "Change was 3%"),
    ("Accuracy was 84%", "Accuracy was 84"), ("It took 90 ms", "It took 90"),
    ("It took .25 seconds", "25 seconds"), ("It took 1e-3 s", "3 s"),
])
def test_quotes_cannot_cut_quantities(text, quote):
    assert locate(quote, text) is None
    assert not check_refs([ref(quote)], [PASSAGE.model_copy(update={"text": text})])


def test_minus_sign_is_preserved_in_source_wording():
    assert locate("-3% overall", "Change was − 3% overall") == "− 3% overall"
