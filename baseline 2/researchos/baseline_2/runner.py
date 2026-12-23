from dataclasses import asdict
from datetime import UTC, datetime
from importlib.resources import files
from time import perf_counter

from researchos.baseline_2.retrieval import Index
from researchos.evaluation.questions import Question
from researchos.llm.ollama import OllamaError


PROMPT_VERSION = "baseline_2.v3"
PROMPT = files(__package__).joinpath("prompt.txt").read_text(encoding="utf-8").strip()


def run_question(index: Index, item: Question) -> dict:
    record = {
        **asdict(item), **asdict(index.client.config),
        "timestamp": datetime.now(UTC).isoformat(),
        "prompt_version": PROMPT_VERSION, "prompt": None,
        "embedding_model": index.model, "top_k": index.top_k,
        "corpus_sha256": index.corpus_hash, "corpus_size": len(index.passages),
        "index_ms": index.index_ms, "retrieved": [], "error": None,
    }
    start = perf_counter()
    try:
        try:
            hits = index.search(item.question)
        finally:
            record["retrieval_ms"] = round((perf_counter() - start) * 1000, 2)
        context = []
        for rank, (passage, score) in enumerate(hits, 1):
            record["retrieved"].append({"rank": rank, "score": score, **asdict(passage)})
            authors = f" — {passage.authors}" if passage.authors else ""
            context.append(
                f"[{rank}] {passage.title}{authors} ({passage.location})\n"
                f"{passage.source}\n{passage.text}"
            )
        record["prompt"] = PROMPT.format(context="\n\n".join(context), question=item.question)
        reply = index.client.chat(record["prompt"])
    except OllamaError as exc:
        record.update(
            status="error", error=str(exc), answer=None, input_tokens=None,
            output_tokens=None, done_reason=None,
        )
    else:
        record.update(asdict(reply))
        record["status"] = "truncated" if reply.done_reason == "length" else "success"
    record["latency_ms"] = round((perf_counter() - start) * 1000, 2)
    return record
