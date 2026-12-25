"""Turn a local text PDF into page-numbered passages with stable IDs."""

import hashlib
import re
from functools import lru_cache
from pathlib import Path

from researchos.contracts import MissingDependencyError, Paper, Passage, ToolError

MAX_CHARS = 1200    # longest passage before splitting at a sentence
PARAGRAPH = 200     # shorter blocks are headings, captions or table rows
HEADING_ROOM = 80   # a buffer this short is a heading for the next paragraph

HEADING = re.compile(r"(?:\d+(?:\.\d+)*\.?|[A-Z](?:\.\d+)+)\s+[A-Z][^.]*$|"
                     r"(?:abstract|introduction|conclusions?|references|bibliography|"
                     r"acknowledge?ments?|appendix\b.*)$", re.I)
CAPTION = re.compile(r"(?:table|figure|fig\.)\s*\d+", re.I)
SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z(\[])")


def squash(text: str) -> str:
    return " ".join(text.split())


def _clean(raw: str) -> str:
    """Remove control characters. Empty a block whose font has no usable text mapping.

    Isolated unreadable characters stay: removing one would join words that are not
    adjacent on the page and let a quotation span the gap.
    """
    if raw.count("\ufffd") * 5 > len(raw):
        return ""
    text = "".join(c for c in raw if c.isspace() or c.isprintable())
    return squash(text)


def _split(text: str) -> list[str]:
    """Split a long block at sentence ends, or at words when a sentence is too long."""
    parts, current = [], ""
    for sentence in SENTENCE.split(text):
        while len(sentence) > MAX_CHARS:
            cut = sentence.rfind(" ", 0, MAX_CHARS)
            cut = cut if cut > 0 else MAX_CHARS
            if current:
                parts.append(current)
                current = ""
            parts.append(sentence[:cut])
            sentence = sentence[cut:].strip()
        if current and len(current) + len(sentence) + 1 > MAX_CHARS:
            parts.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    return parts + [current] if current else parts


def chunk(blocks: list[str]) -> list[str]:
    """Group one page's blocks: heading with its paragraph, caption with its table.

    An empty block marks omitted content. Text never joins across it.
    """
    chunks, buffer = [], ""

    def flush():
        nonlocal buffer
        if buffer:
            chunks.extend(_split(buffer))
        buffer = ""

    for block in blocks:
        if not block:
            flush()
            continue
        small = len(block) < PARAGRAPH or (CAPTION.match(block) and len(block) < 2 * PARAGRAPH)
        heading = small and len(block) < HEADING_ROOM and HEADING.match(block)
        if heading and len(buffer) >= HEADING_ROOM:
            flush()
        elif not small and (len(buffer) >= HEADING_ROOM or CAPTION.search(buffer)):
            flush()
        elif len(buffer) + len(block) + 1 > MAX_CHARS and len(buffer) >= HEADING_ROOM:
            flush()
        buffer = f"{buffer} {block}".strip()
        if not small:
            flush()
    flush()
    return chunks


def require_pymupdf():
    """Keep plugin discovery usable without the reading extra."""
    try:
        import pymupdf
    except ModuleNotFoundError as exc:
        if exc.name != "pymupdf":
            raise
        raise MissingDependencyError(
            'PDF reading requires PyMuPDF. From the project root, run python -m pip install -e ".[reading]"'
        ) from None
    return pymupdf


@lru_cache(maxsize=32)
def _pages(path: Path, digest: str) -> tuple[tuple[str, ...], ...]:
    pymupdf = require_pymupdf()

    # Expand ligatures: a reader searching the page types "fi", not U+FB01.
    flags = pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_MEDIABOX_CLIP
    try:
        content = path.read_bytes()
        if hashlib.sha256(content).hexdigest() != digest:
            raise ToolError("NO_TEXT")
        with pymupdf.open(stream=content, filetype="pdf") as document:
            if document.needs_pass:
                raise ToolError("NO_TEXT")
            return tuple(
                tuple(chunk([_clean(block[4]) if block[6] == 0 else ""
                             for block in page.get_text("blocks", flags=flags)]))
                for page in document
            )
    except (RuntimeError, ValueError):  # PyMuPDF errors derive from these.
        raise ToolError("NO_TEXT") from None


def load(paper: Paper) -> list[Passage]:
    """All passages in reading order. IDs depend only on the paper ID and the file."""
    return load_versioned(paper)[0]


def load_versioned(paper: Paper) -> tuple[list[Passage], str]:
    """Return passages and the content hash used to invalidate the extraction cache."""
    try:
        path = paper.pdf_path.resolve(strict=True)
        with path.open("rb") as source:
            digest = hashlib.file_digest(source, "sha256").hexdigest()
        pages = _pages(path, digest)
    except OSError:
        raise ToolError("NO_TEXT") from None
    found = [
        Passage(id=f"{paper.id}-p{number}-{index}", paper_id=paper.id, page=number, text=text)
        for number, chunks in enumerate(pages, 1)
        for index, text in enumerate(chunks, 1)
    ]
    if not any(c.isalpha() for p in found for c in p.text):
        raise ToolError("NO_TEXT")
    return found, digest
