import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path
from time import perf_counter

from researchos.llm.ollama import Ollama, OllamaError


PROMPT_VERSION = "baseline_a.v1"
PROMPT = files("researchos.baseline_a").joinpath("prompt.txt").read_text(encoding="utf-8").strip()


@dataclass(frozen=True)
class Question:
    id: str
    question: str
    category: str = ""


def load_questions(path: Path) -> list[Question]:
    questions = []
    seen = set()
    with path.open(encoding="utf-8") as source:
        for line_no, line in enumerate(source, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line_no}: {exc.msg}") from exc
            if not isinstance(row, dict):
                raise ValueError(f"{path}:{line_no}: expected a JSON object")
            key = row.get("id", str(line_no))
            text = row.get("question")
            category = row.get("category", "")
            if not isinstance(text, str) or not text.strip():
                raise ValueError(f"{path}:{line_no}: expected a nonempty question")
            if not isinstance(key, str) or not key.strip() or key in seen:
                raise ValueError(f"{path}:{line_no}: expected a unique nonempty string id")
            if not isinstance(category, str):
                raise ValueError(f"{path}:{line_no}: expected a string category")
            seen.add(key)
            questions.append(Question(key, text.strip(), category))
    if not questions:
        raise ValueError(f"{path}: no questions found")
    return questions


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
