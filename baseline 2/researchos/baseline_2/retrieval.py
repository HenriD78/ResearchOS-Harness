"""One exact cosine search over a frozen collection of pre-split passages."""

import hashlib
import json
import math
from dataclasses import dataclass, fields
from importlib.resources import files
from itertools import batched
from pathlib import Path
from time import perf_counter

from researchos.llm.ollama import Ollama, OllamaError


DEFAULT_MODEL = "nomic-embed-text:latest"
DEFAULT_TOP_K = 6


@dataclass(frozen=True)
class Passage:
    id: str
    paper_id: str
    title: str
    source: str
    location: str
    text: str
    authors: str = ""


def load_corpus(path: Path | None = None) -> tuple[list[Passage], str]:
    source = path if path is not None else files(__package__).joinpath("corpus.jsonl")
    raw = source.read_bytes()
    passages = []
    seen = set()
    for line_no, line in enumerate(raw.decode("utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError("expected a JSON object")
            values = {}
            for field in fields(Passage):
                key = field.name
                if key == "authors" and key not in row:
                    continue
                value = row.get(key)
                if not isinstance(value, str) or not value.strip():
                    raise ValueError(f"expected a nonempty string {key}")
                values[key] = value.strip()
            passage = Passage(**values)
            if passage.id in seen:
                raise ValueError(f"duplicate passage id {passage.id!r}")
            seen.add(passage.id)
            passages.append(passage)
        except ValueError as exc:
            raise ValueError(f"{source}:{line_no}: {exc}") from exc
    if not passages:
        raise ValueError(f"{source}: no passages found")
    return passages, hashlib.sha256(raw).hexdigest()


def normalize(vector: list[float], dimension: int | None) -> list[float]:
    if not isinstance(vector, list) or not vector or any(
        type(x) not in (int, float) for x in vector
    ):
        raise OllamaError("Invalid embedding from Ollama")
    if dimension is not None and len(vector) != dimension:
        raise OllamaError("Inconsistent embedding dimensions")
    length = math.hypot(*vector)
    if not math.isfinite(length) or length == 0:
        raise OllamaError("Invalid embedding norm")
    return [x / length for x in vector]


class Index:
    def __init__(self, client: Ollama, corpus: Path | None = None,
                 model: str = DEFAULT_MODEL, top_k: int = DEFAULT_TOP_K):
        self.passages, self.corpus_hash = load_corpus(corpus)
        self.client = client
        self.model = model
        self.top_k = top_k
        client.check_model()
        client.check_model(model)
        start = perf_counter()
        self.vectors = []
        dimension = None
        for batch in batched(self.passages, 32):
            texts = [f"search_document: {p.title}\n{p.text}" for p in batch]
            for vector in client.embed(model, texts):
                self.vectors.append(normalize(vector, dimension))
                dimension = len(vector)
        self.index_ms = round((perf_counter() - start) * 1000, 2)

    def search(self, question: str) -> list[tuple[Passage, float]]:
        vector, = self.client.embed(self.model, [f"search_query: {question}"])
        query = normalize(vector, len(self.vectors[0]))
        scores = [math.sumprod(query, v) for v in self.vectors]
        # Python's stable sort preserves corpus order for equal scores.
        return sorted(zip(self.passages, scores), key=lambda hit: -hit[1])[:self.top_k]
