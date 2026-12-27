"""Turn a local text PDF into page-numbered passages with stable IDs."""

import hashlib
import re
from functools import lru_cache
from pathlib import Path

from researchos.contracts import MissingDependencyError, Paper, Passage, ToolError
from researchos.core import deadline

from .tables import CAPTION as TABLE, rebuild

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
def _pages(path: Path, digest: str) -> tuple[tuple[tuple[str, str | None], ...], ...]:
    pymupdf = require_pymupdf()

    # Expand ligatures: a reader searching the page types "fi", not U+FB01.
    flags = pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_MEDIABOX_CLIP
    try:
        with path.open("rb") as stream:
            content = b"".join(deadline.chunks(stream))
        if hashlib.sha256(content).hexdigest() != digest:
            raise ToolError("NO_TEXT")
        with pymupdf.open(stream=content, filetype="pdf") as document:
            if document.needs_pass:
                raise ToolError("NO_TEXT")
            pages = []
            section = None
            for page in document:
                deadline.remaining()
                blocks = page.get_text("blocks", flags=flags)
                cleaned = [_clean(b[4]) if b[6] == 0 else "" for b in blocks]
                headings = [b for b in cleaned if len(b) < HEADING_ROOM and HEADING.fullmatch(b)]
                labeled = []
                for text in chunk(cleaned):
                    for heading in headings:
                        if text == heading or text.startswith(heading + " "):
                            section = heading
                            break
                    labeled.append((text, section))
                # Added after the page's own passages, whose text and IDs stay the same.
                if any(TABLE.search(text) for text in cleaned):
                    words = page.get_text("words", flags=flags)
                    labeled.extend((text, section) for text in rebuild(words, MAX_CHARS))
                pages.append(tuple(labeled))
            return tuple(pages)
    except (RuntimeError, ValueError):  # PyMuPDF errors derive from these.
        raise ToolError("NO_TEXT") from None


def load(paper: Paper) -> list[Passage]:
    """All passages in reading order. IDs bind the document version and extracted span."""
    return load_versioned(paper)[0]


def load_versioned(paper: Paper) -> tuple[list[Passage], str]:
    """Return passages and the content hash used to invalidate the extraction cache."""
    try:
        path = paper.pdf_path.resolve(strict=True)
        with path.open("rb") as source:
            hasher = hashlib.sha256()
            for data in deadline.chunks(source):
                hasher.update(data)
            digest = hasher.hexdigest()
        pages = _pages(path, digest)
    except TimeoutError:
        raise
    except OSError:
        raise ToolError("NO_TEXT") from None
    digest_bytes = bytes.fromhex(digest)
    found = []
    for number, chunks in enumerate(pages, 1):
        deadline.remaining()
        for index, (text, section) in enumerate(chunks, 1):
            version = hashlib.sha256(digest_bytes + text.encode()).hexdigest()[:32]
            found.append(Passage(id=f"{paper.id}-p{number}-{index}@{version}",
                                 paper_id=paper.id, page=number, text=text, section=section))
    if not any(c.isalpha() for p in found for c in p.text):
        raise ToolError("NO_TEXT")
    return found, digest
