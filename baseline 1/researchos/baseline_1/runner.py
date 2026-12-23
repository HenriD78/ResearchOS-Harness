from dataclasses import asdict
from datetime import UTC, datetime
from importlib.resources import files
from time import perf_counter

from researchos.evaluation.questions import Question, load_questions
from researchos.llm.ollama import Ollama, OllamaError


PROMPT_VERSION = "baseline_1.v1"
PROMPT = files("researchos.baseline_1").joinpath("prompt.txt").read_text(encoding="utf-8").strip()


def run_question(client: Ollama, item: Question) -> dict:
    prompt = PROMPT.format(question=item.question)
    record = {
        **asdict(item), **asdict(client.config),
        "timestamp": datetime.now(UTC).isoformat(),
        "prompt_version": PROMPT_VERSION, "prompt": prompt,
        "error": None,
    }
    start = perf_counter()
    try:
        reply = client.chat(prompt)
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
