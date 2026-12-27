"""Tables rebuilt from word positions. A column that is not clear must never get a name."""

import pytest

pymupdf = pytest.importorskip("pymupdf")

from researchos.contracts import Paper, Ref
from researchos.evidence import check_refs
from researchos.evidence.pdf import MAX_CHARS, load

TWO_LEVELS = [
    (100, [(230, "GPT-3.5"), (345, "ChatGPT")]),
    (115, [(80, "Task"), (210, "Base"), (260, "+Refine"), (330, "Base"), (380, "+Refine")]),
    (130, [(80, "Dialogue"), (210, "36.4"), (260, "63.6"), (330, "40.1"), (380, "59.9")]),
    (145, [(80, "Generation"), (210, "28.0"), (260, "37.0"), (330, "44.0"), (380, "67.0")]),
    (165, [(80, "Table 1: Scores of each model.")]),
]


@pytest.fixture
def paper(tmp_path):
    def write(lines, before=()):
        path = tmp_path / "paper.pdf"
        with pymupdf.open() as document:
            page = document.new_page()
            for y, cells in [*before, *lines]:
                for x, text in cells:
                    page.insert_text((x, y), text, fontsize=9)
            document.save(path)
        return Paper(id="P01", title="Paper", year=2024, abstract="A", source_url="https://example.org", pdf_path=path)
    return write


def rebuilt(paper):
    return [p for p in load(paper) if " | " in p.text]


def test_values_keep_both_header_levels(paper):
    [table] = rebuilt(paper(TWO_LEVELS))
    assert table.text.split("\n") == [
        "Table 1: Scores of each model.",
        "| Dialogue | GPT-3.5 Base: 36.4 | GPT-3.5 +Refine: 63.6 | ChatGPT Base: 40.1 | ChatGPT +Refine: 59.9 |",
        "| Generation | GPT-3.5 Base: 28.0 | GPT-3.5 +Refine: 37.0 | ChatGPT Base: 44.0 | ChatGPT +Refine: 67.0 |"]
    assert table.page == 1


def test_rebuilt_quote_passes_the_citation_check(paper):
    [table] = rebuilt(paper(TWO_LEVELS))
    def ref(quote):
        return Ref(paper_id="P01", passage_id=table.id, page=1, quote=quote)
    assert check_refs([ref("Generation | GPT-3.5 Base: 28.0")], [table])
    assert not check_refs([ref("Generation | GPT-3.5 Base: 37.0")], [table])


def test_original_passages_are_unchanged(paper, monkeypatch):
    from researchos.evidence import pdf
    source = paper(TWO_LEVELS)
    after = load(source)
    pdf._pages.cache_clear()
    monkeypatch.setattr(pdf, "rebuild", lambda *args: [])
    before = load(source)
    pdf._pages.cache_clear()
    assert before and after[:len(before)] == before and len(after) == len(before) + 1


def replace(lines, y, cells):
    return [(at, cells if at == y else old) for at, old in lines]


@pytest.mark.parametrize("lines", [
    TWO_LEVELS[2:],                                                       # no header
    TWO_LEVELS[:-1],                                                      # no caption
    TWO_LEVELS[1:],                                                       # "Base" twice, without its model
    replace(TWO_LEVELS, 115, [(80, "Task"), (290, "Scores of the models")]),  # header of no single column
], ids=["header", "caption", "repeated-names", "one-header"])
def test_unclear_tables_are_left_out(paper, lines):
    assert not rebuilt(paper(lines))


def test_repeated_row_names_are_left_out(paper):
    lines = replace(TWO_LEVELS, 145, [(80, "Dialogue"), (210, "28.0"), (260, "37.0"), (330, "44.0"), (380, "67.0")])
    assert not rebuilt(paper(lines))


def test_empty_cell_does_not_shift_the_next_value(paper):
    lines = replace(TWO_LEVELS, 145, [(80, "Generation"), (210, "28.0"), (330, "44.0"), (380, "67.0")])
    [table] = rebuilt(paper(lines))
    assert "Generation | GPT-3.5 Base: 28.0 | ChatGPT Base: 44.0 | ChatGPT +Refine: 67.0" in table.text


def test_prose_with_numbers_is_not_a_table(paper):
    assert not rebuilt(paper([(100, [(80, "Table 1: Scores.")]), (115, [(80, "We ran 3 seeds and 5 models.")]),
                              (130, [(80, "The best reached 84.0 after 10 epochs.")])]))


def test_long_tables_are_split_with_their_caption(paper):
    names = [f"System {a}{b}" for a in "ABCDE" for b in "abcdef"]
    rows = [(130 + 12 * i, [(80, name), (210, "36.4"), (260, "63.6"), (330, "40.1"), (380, "59.9")])
            for i, name in enumerate(names)]
    tables = rebuilt(paper([*TWO_LEVELS[:2], *rows, (505, TWO_LEVELS[-1][1])]))
    assert len(tables) > 1
    assert all(t.text.startswith("Table 1: Scores of each model.\n") and len(t.text) <= MAX_CHARS for t in tables)
    assert [n for n in names if any(f"\n| {n} | " in t.text for t in tables)] == names
