"""EmbeddingGemma passage ranking with a controller-local LRU and lexical fallback."""

import math
from collections import OrderedDict
from itertools import batched
from threading import Lock

from researchos.contracts import Paper, Passage, RetrievalInfo
from researchos.core import deadline
from researchos.core.config import Settings
from researchos.core.events import retrieval_info
from researchos.core.providers.embedding import EmbeddingError, EmbeddingRequest

from .pdf import load_versioned
from .retrieval import PAGE, PAPER_ID, rank_bm25, terms

DOCUMENT_PREFIX = "title: none | text: "
QUERY_PREFIX = "task: search result | query: "


class Retriever:
    def __init__(self, settings: Settings, request_factory=EmbeddingRequest):
        self.settings = settings
        self.request_factory = request_factory
        self.cache = OrderedDict()
        self.lock = Lock()

    def __call__(self, paper: Paper, query: str, k: int = 4) -> list[Passage]:
        found, pdf_digest = load_versioned(paper)
        pages = {int(n) for n in PAGE.findall(query)}
        allowed = [i for i, p in enumerate(found) if not pages or p.page in pages]
        content_query = PAGE.sub(" ", query)
        if (self.settings.retrieval == "bm25" or not allowed
                or not terms(PAPER_ID.sub(" ", content_query))):
            retrieval_info.set(RetrievalInfo(method="bm25"))
            return rank_bm25(found, query, k)

        deadline.remaining()
        request = self.request_factory(self.settings)
        model_digest = None
        try:
            model_digest = request.digest()
            # Include the exact input text and order. The cache is scoped to one
            # controller, so parser/chunker versions and prefixes cannot change.
            texts = tuple(DOCUMENT_PREFIX + p.text for p in found)
            key = (pdf_digest, request.model, model_digest, texts)
            with self.lock:
                vectors = self.cache.get(key)
                if vectors is not None:
                    self.cache.move_to_end(key)
            if vectors is None:
                vectors = []
                for batch in batched(texts, 16):
                    deadline.remaining()
                    vectors.extend(request.embed(list(batch)))
                request.remaining()
                # Publish only a fully built index, even with concurrent callers.
                with self.lock:
                    self.cache[key] = vectors
                    self.cache.move_to_end(key)
                    while len(self.cache) > 12:
                        self.cache.popitem(last=False)
            deadline.remaining()
            question, = request.embed([QUERY_PREFIX + content_query])
            ranked = sorted(allowed, key=lambda i: -math.sumprod(question, vectors[i]))
            request.remaining()
        except EmbeddingError as exc:
            deadline.remaining()
            retrieval_info.set(RetrievalInfo(method="bm25", model=request.model, digest=model_digest,
                                             embedding_requests=request.requests, fallback_reason=exc.reason))
            return rank_bm25(found, query, k)
        retrieval_info.set(RetrievalInfo(method="embeddinggemma", model=request.model, digest=model_digest,
                                         embedding_requests=request.requests))
        return [found[i] for i in ranked[:k]]
