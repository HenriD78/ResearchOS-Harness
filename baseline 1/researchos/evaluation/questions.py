import json
from dataclasses import dataclass
from pathlib import Path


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
