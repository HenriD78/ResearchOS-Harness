"""Check that a citation points at text which is really there.

A passing check proves that the quotation exists on the cited page. It says nothing
about whether the quotation supports the claim. A person has to judge that.
"""

import re
import unicodedata

from researchos.contracts import Passage, Ref

from .pdf import squash

QUOTES = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"'})
DASHES = "-\u2010\u2011\u2012\u2013\u2014\u2212\u00ad"


# Treat unknown unit names literally. Never infer a scale or convert between units.
QUANTITY = re.compile(
    rf"(?P<sign>[+±{re.escape(DASHES)}]\s*)?"
    r"(?P<currency>[$€£¥]\s*)?"
    r"(?P<number>(?:\d+(?:[.,]\d+)*|[.,]\d+)(?:[eE][+−-]?\d+)?)"
    r"(?:\s*(?P<unit>percentage\s+points?\b|per\s+cent\b|[%‰×$€£¥]|"
    r"(?!(?:and|or|on|in|of|to|at|for|by|with|from|than|is|was|were|as)\b)"
    r"[°µμa-z]+(?:\s*/\s*[a-z]+)*[²³]?))?", re.I
)
ALIASES = {"percent": "%", "per cent": "%", "percentage point": "percentage points",
           "millisecond": "ms", "milliseconds": "ms", "msec": "ms",
           "second": "s", "seconds": "s", "sec": "s"}


def quantities(text: str):
    for match in QUANTITY.finditer(text):
        sign = (match["sign"] or "").strip()
        number = (match["currency"] or "").strip() + match["number"].replace("−", "-")
        unit = squash(match["unit"] or "")
        yield ("-" if sign and sign in DASHES else sign, number, ALIASES.get(unit.lower(), unit))


def _whole(text: str, start: int, end: int) -> bool:
    """Reject a match that cuts a word or number, such as "4%" inside "84%" or "8.4%"."""
    if start and text[start - 1].isalnum() and text[start].isalnum():
        return False
    if end < len(text) and text[end].isalnum() and text[end - 1].isalnum():
        return False
    return not any(m.start() < start < m.end() or m.start() < end < m.end()
                   for m in QUANTITY.finditer(text))


def _find(text: str, quote: str) -> int:
    start = text.find(quote) if quote else -1
    while start >= 0 and not _whole(text, start, start + len(quote)):
        start = text.find(quote, start + 1)
    return start


def supported(ref: Ref, passages: list[Passage]) -> bool:
    """Exact match on paper, passage, page and quotation, after whitespace normalization."""
    return any(
        (ref.paper_id, ref.passage_id, ref.page) == (p.paper_id, p.id, p.page)
        and _find(squash(p.text), squash(ref.quote)) >= 0
        for p in passages
    )


def check_refs(refs: list[Ref], passages: list[Passage]) -> bool:
    """True only when there is at least one reference and every reference is supported."""
    return bool(refs) and all(supported(ref, passages) for ref in refs)


def _fold(text: str) -> tuple[str, list[int]]:
    """Comparison form of a text, with the source index of each kept character."""
    folded, index = [], []
    for i, char in enumerate(text):
        if char.isspace():
            continue
        if char in DASHES:
            if not re.match(r"\s*[.,]?\d", text[i + 1:]):
                continue
            char = "-"
        for c in unicodedata.normalize("NFKC", char).translate(QUOTES).casefold():
            folded.append(c)
            index.append(i)
    return "".join(folded), index


def locate(quote: str, text: str) -> str | None:
    """Return the source's own wording for a quotation copied with small slips.

    Case, whitespace, dashes, curly quotes and ligatures may differ. Any other change
    returns None. The result is always a verbatim span of the source, never the input.
    """
    text = squash(text)
    needle, _ = _fold(quote.strip().strip("\"'\u201c\u201d\u2018\u2019").rstrip("."))
    if not needle:
        return None
    haystack, index = _fold(text)
    at = haystack.find(needle)
    while at >= 0:
        start, end = index[at], index[at + len(needle) - 1] + 1
        if _whole(text, start, end):
            return text[start:end]
        at = haystack.find(needle, at + 1)
    return None
