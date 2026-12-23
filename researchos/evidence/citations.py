"""Check that a citation points at text which is really there.

A passing check proves that the quotation exists on the cited page. It says nothing
about whether the quotation supports the claim. A person has to judge that.
"""

import unicodedata

from researchos.contracts import Passage, Ref

from .pdf import squash

QUOTES = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"'})
DASHES = "-\u2010\u2011\u2012\u2013\u2014\u2212\u00ad"


def _whole(text: str, start: int, end: int) -> bool:
    """Reject a match that cuts a word or number, such as "4%" inside "84%" or "8.4%"."""
    before, after = text[:start][-2:], text[end:][:2]
    if before and before[-1].isalnum() and text[start].isalnum():
        return False
    if after and after[0].isalnum() and text[end - 1].isalnum():
        return False
    if len(before) == 2 and before[0].isdigit() and before[1] in ".," and text[start].isdigit():
        return False
    return not (len(after) == 2 and after[0] in ".," and after[1].isdigit() and text[end - 1].isdigit())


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
        if char.isspace() or char in DASHES:
            continue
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
