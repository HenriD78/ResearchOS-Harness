import pytest

pymupdf = pytest.importorskip("pymupdf")

from examples.reading.demo import write_pdf
from researchos.contracts import Paper, ToolError
from researchos.evidence import passages
from researchos.evidence.pdf import MAX_CHARS, chunk, load, squash

LONG = "The encoder maps an input sequence to a sequence of continuous representations. " * 4


def paper(path, key="P01"):
    return Paper(id=key, title="T", year=2025, abstract="", source_url="", pdf_path=path)


def code(path):
    with pytest.raises(ToolError) as error:
        passages(paper(path), "anything")
    return error.value.code


def test_pages_start_at_one_and_ids_are_stable(tmp_path):
    path = write_pdf(tmp_path / "a.pdf", [["First page text."], [], ["Third page text."]])
    found = load(paper(path))
    assert [(p.id.split("@")[0], p.page, p.text) for p in found] == [
        ("P01-p1-1", 1, "First page text."), ("P01-p3-1", 3, "Third page text.")]
    assert load(paper(path)) == found
    assert load(paper(path, "P02"))[0].id.startswith("P02-p1-1@")


def test_every_passage_is_contiguous_text_on_its_page(tmp_path):
    path = write_pdf(tmp_path / "a.pdf", [["1 Method", LONG, "Short note."], ["2 Results", LONG]])
    with pymupdf.open(path) as document:
        for p in load(paper(path)):
            assert p.text in squash(document[p.page - 1].get_text())


def test_replaced_file_is_read_again(tmp_path):
    path = write_pdf(tmp_path / "a.pdf", [["Old text."]])
    assert load(paper(path))[0].text == "Old text."
    write_pdf(path, [["A new and longer text."]])
    assert load(paper(path))[0].text == "A new and longer text."


def test_unreadable_files_yield_no_text(tmp_path):
    corrupt = tmp_path / "corrupt.pdf"
    corrupt.write_bytes(b"this is not a PDF")
    empty = tmp_path / "empty.pdf"
    empty.write_bytes(b"")
    locked = tmp_path / "locked.pdf"
    with pymupdf.open(write_pdf(tmp_path / "a.pdf", [["Secret."]])) as document:
        document.save(locked, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="u", owner_pw="o")
    blank = write_pdf(tmp_path / "blank.pdf", [[]])  # what a scan without OCR looks like
    for path in (corrupt, empty, locked, blank, tmp_path / "missing.pdf", tmp_path):
        assert code(path) == "NO_TEXT", path.name


def test_chunks_keep_headings_and_tables_together():
    assert chunk(["3.1 Setup", LONG.strip()]) == ["3.1 Setup " + LONG.strip()]
    rows = ["Table 2: Scores on the test split.", "Model Accuracy", "Ours 84.0", "Theirs 81.0"]
    assert chunk(rows + [LONG.strip()]) == [" ".join(rows), LONG.strip()]


def test_omitted_content_is_never_bridged():
    assert chunk(["Left of a gap.", "", "Right of a gap."]) == ["Left of a gap.", "Right of a gap."]


@pytest.mark.parametrize("text", [LONG.strip() * 6, "word " * 900, "x" * 3000])
def test_long_blocks_split_without_losing_text(text):
    text = squash(text)
    parts = chunk([text])
    assert max(map(len, parts)) <= MAX_CHARS
    assert "".join(parts).replace(" ", "") == text.replace(" ", "")


def test_reference_is_bound_to_pdf_and_extracted_text(tmp_path, monkeypatch):
    from researchos.contracts import Ref
    from researchos.evidence import check_refs, pdf

    path = write_pdf(tmp_path / "version.pdf", [["The same quote."]])
    original, = load(paper(path))
    ref = Ref(paper_id="P01", passage_id=original.id, page=1, quote=original.text)
    assert check_refs([ref], load(paper(path)))
    write_pdf(path, [[original.text], ["Another page."]])
    updated = load(paper(path))
    assert updated[0].text == original.text and updated[0].id != original.id
    assert not check_refs([ref], updated)
    monkeypatch.setattr(pdf, "_pages", lambda *_: ((("The same quote. More text.", None),),))
    assert load(paper(path))[0].id != updated[0].id


def test_deadline_stops_extraction_between_pages(tmp_path, monkeypatch):
    from unittest.mock import Mock
    from researchos.core import deadline

    path = write_pdf(tmp_path / "slow.pdf", [["First page."], ["Second page."]])
    original = pymupdf.Page.get_text
    clock = Mock(return_value=0)
    monkeypatch.setattr(deadline, "monotonic", clock)
    seen = []

    def slow(page, *args, **kwargs):
        seen.append(page.number)
        clock.return_value += 2
        return original(page, *args, **kwargs)

    monkeypatch.setattr(pymupdf.Page, "get_text", slow)
    with deadline.until(1), pytest.raises(TimeoutError):
        load(paper(path))
    assert seen == [0]
