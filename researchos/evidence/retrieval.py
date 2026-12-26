"""Deterministic BM25 over the passages of one paper."""

import math
import re
from collections import Counter

from researchos.contracts import Paper, Passage, RetrievalInfo
from researchos.core import deadline
from researchos.core.events import retrieval_info
from researchos.core.history import CHARS_PER_TOKEN

from .pdf import load

K1, B = 1.5, 0.75
BIBLIOGRAPHY_WEIGHT = 0.2

# Function words, plus words that address the assistant and not the paper's content.
STOPWORDS = frozenset("""
a about all also an and any are as at be been between both but by can could did do does each
for from had has have how i if in into is it its may me more most my no not of on or our please
should so some such than that the their them then there these they this those to was we were
what when where which while who why will with would you your
article author authors describe detail explain give paper pdf read say says show study
summarise summarize summary tell
""".split())

PAGE = re.compile(r"\b(?:pages?|pp?\.)\s*(\d+)\b", re.I)
PAPER_ID = re.compile(r"\bP\d+\b")
REFERENCES = re.compile(r"(?:\d+\.?\s+)?(?:references|bibliography)\b", re.I)
YEAR = re.compile(r"\b(?:19|20)\d\d[a-z]?\b")


def _stem(word: str) -> str:
    """Merge common inflections: evaluate, evaluated, evaluation, evaluating."""
    for suffix in ("ations", "ation", "ating", "ated", "ates", "ate",
                   "ings", "ing", "ions", "ion", "ies", "ed", "es", "s", "e", "y"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[:-len(suffix)]
    return word


def terms(text: str) -> list[str]:
    text = re.sub(r"(?<=[a-z])- (?=[a-z])", "", text)  # rejoin words hyphenated at a line end
    return [_stem(w) for w in re.findall(r"[a-z]+|\d+(?:\.\d+)*", text.lower())
            if w not in STOPWORDS and (len(w) > 1 or w.isdigit())]


def _bibliography(found: list[Passage]) -> set[str]:
    """Reference lists repeat topic words but report no findings of the paper."""
    seen, ids = False, set()
    for passage in found:
        deadline.remaining()
        seen = seen or bool(REFERENCES.match(passage.text))
        if seen and YEAR.search(passage.text):
            ids.add(passage.id)
    return ids


def passages(paper: Paper, query: str, k: int = 4, queries: list[str] | None = None) -> list[Passage]:
    """Return at most k passages, best first. An empty list means no evidence.

    "page N" in the query restricts retrieval to that one-based PDF page. A query
    without content words ("summarize this paper") returns the opening passages.
    """
    found = load(paper)
    questions = [query, *(queries or [])] if not PAGE.search(query) else [query]
    selected = rank_queries(found, questions, k)
    record_retrieval(found, selected, len(questions), RetrievalInfo(method="bm25"))
    return selected


def record_retrieval(found, selected, query_count, info):
    characters = sum(len(p.model_dump_json()) for p in selected)
    retrieval_info.set(info.model_copy(update={
        "query_count": query_count, "candidate_count": len(found),
        "selected_count": len(selected),
        "section_count": len({p.section for p in selected if p.section}),
        "estimated_evidence_tokens": (characters + CHARS_PER_TOKEN - 1) // CHARS_PER_TOKEN,
    }))


def complementary(rankings: list[list[Passage]], k: int) -> list[Passage]:
    if len(rankings) == 1:
        return rankings[0][:k]
    selected = []
    for ranking in rankings:
        candidates = [p for p in ranking if p not in selected]
        sections = {p.section for p in selected if p.section}
        pages = {p.page for p in selected}
        if candidates:
            best = next((p for p in candidates[:3] if p.section and p.section not in sections), None)
            best = best or next((p for p in candidates[:3] if p.page not in pages), candidates[0])
            selected.append(best)
        if len(selected) == k:
            return selected
    for ranking in rankings:
        for passage in ranking:
            if passage not in selected:
                selected.append(passage)
            if len(selected) == k:
                return selected
    return selected


def rank_queries(found: list[Passage], questions: list[str], k: int) -> list[Passage]:
    rankings = [rank_bm25(found, questions[0], k)]
    for query in questions[1:]:
        ranking = rank_bm25(found, query, len(found))
        rankings.append(section_rank(ranking, questions[0], query, k))
    return complementary(rankings, k)


def section_rank(ranking: list[Passage], primary: str, query: str, k: int) -> list[Passage]:
    """Prefer headings matching the new retrieval facet over repeated topic words."""
    facet = set(terms(query)) - set(terms(primary))
    def priority(p):
        bibliography = bool(REFERENCES.match(p.section or "")) and not REFERENCES.search(primary)
        return (bibliography, -len(facet.intersection(terms(p.section or ""))),
                -len(facet.intersection(terms(p.text))))

    return sorted(ranking, key=priority)[:k]


def rank_bm25(found: list[Passage], query: str, k: int) -> list[Passage]:
    bibliography = _bibliography(found)
    documents = []
    for passage in found:
        deadline.remaining()
        documents.append(Counter(terms(passage.text)))

    pages = {int(n) for n in PAGE.findall(query)}
    allowed = [i for i, p in enumerate(found) if not pages or p.page in pages]
    wanted = set(terms(PAPER_ID.sub(" ", PAGE.sub(" ", query))))
    if not wanted:
        return [found[i] for i in allowed[:k]]

    average = sum(d.total() for d in documents) / len(documents) or 1
    frequency = {}
    for term in wanted:
        deadline.remaining()
        frequency[term] = sum(term in d for d in documents)
    ranked = []
    for i in allowed:
        deadline.remaining()
        document = documents[i]
        length = K1 * (1 - B + B * document.total() / average)
        # fsum is exact, so set ordering cannot change a score between processes.
        score = math.fsum(
            math.log(1 + (len(found) - n + 0.5) / (n + 0.5))
            * document[t] * (K1 + 1) / (document[t] + length)
            for t, n in frequency.items() if document[t]
        )
        if score > 0:
            ranked.append((-score * (BIBLIOGRAPHY_WEIGHT if found[i].id in bibliography else 1), i))
    return [found[i] for _, i in sorted(ranked)[:k]]
