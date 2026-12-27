"""Deterministic keyword ranking over the local catalog."""

import re
from collections.abc import Callable, Mapping

from researchos.contracts import Paper

TITLE_WEIGHT = 3
ABSTRACT_WEIGHT = 1
TOKEN = re.compile(r"[a-z0-9]+")
# Function words, plus request words that describe the search rather than its topic.
STOPWORDS = frozenset("""
a about all an and any are as at be been by can do does for from has have how i in into is it
its me my of on or our over show some than that the their them these this those to was we were
what when where which while who why will with you your
find search list recommend discover look papers paper articles article study studies
""".split())


def tokens(text: str) -> list[str]:
    return [word for word in TOKEN.findall(text.lower()) if word not in STOPWORDS]


def _terms(query: str) -> set[str]:
    return set(tokens(query)) if isinstance(query, str) else set()


def score(paper: Paper, terms: set[str]) -> int:
    """Each query term counts once per field: three points in the title, one in the abstract."""
    title, abstract = set(tokens(paper.title)), set(tokens(paper.abstract))
    return sum(TITLE_WEIGHT * (term in title) + ABSTRACT_WEIGHT * (term in abstract) for term in terms)


def matched_terms(paper: Paper, query: str) -> list[str]:
    present = set(tokens(paper.title)) | set(tokens(paper.abstract))
    return sorted(_terms(query) & present)


def rank(papers: list[Paper], query: str, limit: int = 5) -> list[Paper]:
    """Best match first, then newer papers, then ascending ID. Never returns non-matches."""
    terms = _terms(query)
    if limit <= 0 or not terms:
        return []
    scored = [(score(paper, terms), paper) for paper in papers]
    hits = [(points, paper) for points, paper in scored if points > 0]
    hits.sort(key=lambda hit: (-hit[0], -hit[1].year, hit[1].id))
    return [paper for _, paper in hits[:limit]]


def make_search_tool(catalog: Mapping[str, Paper]) -> Callable[..., list[Paper]]:
    def search(query: str, limit: int = 5) -> list[Paper]:
        return rank(list(catalog.values()), query, limit)

    return search
