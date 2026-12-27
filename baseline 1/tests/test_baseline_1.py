import csv
import json
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from researchos.baseline_1.__main__ import main
from researchos.baseline_1.runner import load_questions
from researchos.llm.ollama import Generation, Ollama, OllamaError


MODEL = "qwen3.5:4b"


def response(data, status=200):
    body = data if isinstance(data, bytes) else json.dumps(data).encode()
    return Mock(status=status, read=Mock(return_value=body))


def reply(answer, reason="stop"):
    return response({
        "message": {"content": answer}, "done": True, "done_reason": reason,
        "prompt_eval_count": 41, "eval_count": 13,
    })


@pytest.fixture
def connection(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with patch("researchos.llm.ollama.HTTPConnection") as factory:
        yield factory.return_value
        for call in factory.call_args_list:
            assert call.args[0] == "127.0.0.1"


def read_results():
    directory, = Path("results").glob("baseline_1_*")
    records = [json.loads(line) for line in (directory / "results.jsonl").read_text(encoding="utf-8").splitlines()]
    with (directory / "summary.csv").open(newline="", encoding="utf-8") as summary:
        return records, list(csv.DictReader(summary))


def test_single_question(connection, capsys):
    connection.getresponse.side_effect = [
        response({"models": [{"name": MODEL}]}), reply("  Original answer.\n"),
    ]
    assert main(["--question", "Explain {RAG}."]) == 0
    assert "Original answer." in capsys.readouterr().out
    check, inference = connection.request.call_args_list
    assert check.args == ("GET", "/api/tags")
    assert inference.args[:2] == ("POST", "/api/chat")
    body = json.loads(inference.args[2])
    assert body["options"] == {"temperature": 0.0, "num_predict": 2048}
    assert body["model"] == MODEL
    assert body["stream"] is False and body["think"] is False
    assert "tools" not in body
    (record,), (summary,) = read_results()
    assert body["messages"] == [{"role": "user", "content": record["prompt"]}]
    assert record["prompt"].endswith("Question:\nExplain {RAG}.")
    assert record["prompt_version"] == "baseline_1.v1"
    assert record["answer"] == "  Original answer.\n"
    assert record["latency_ms"] >= 0
    assert summary["input_tokens"] == "41" and summary["output_tokens"] == "13"
    assert summary["status"] == "success"


def test_independent_batch_with_timeout_and_truncation(connection):
    rows = [
        {"id": key, "question": f"Prompt {key}", "category": "test", "gold": "private"}
        for key in ["one", "two", "three", "four"]
    ]
    Path("batch.jsonl").write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    connection.getresponse.side_effect = [
        response({"models": [{"name": "other:1b"}]}),
        reply("First answer"), TimeoutError(), reply("Cut off", "length"), reply("Last answer"),
    ]
    assert main(["--input", "batch.jsonl", "--model", "other:1b",
                 "--temperature", "0.2", "--max-tokens", "64", "--timeout", "8"]) == 1
    records, summary = read_results()
    assert [r["status"] for r in summary] == ["success", "error", "truncated", "success"]
    assert [r["id"] for r in records] == [r["id"] for r in rows]
    assert records[0]["answer"] == "First answer"
    assert "timed out" in records[1]["error"]
    assert records[1]["input_tokens"] is None
    assert records[2]["answer"] == "Cut off"
    assert records[3]["answer"] == "Last answer"
    calls = connection.request.call_args_list[1:]
    assert len(calls) == len(rows)
    for row, call in zip(rows, calls):
        body = json.loads(call.args[2])
        assert body["options"] == {"temperature": 0.2, "num_predict": 64}
        message, = body["messages"]
        assert message["content"].endswith(row["question"])
        assert message["content"].count("Prompt ") == 1
        assert "First answer" not in message["content"] and "private" not in message["content"]


@pytest.mark.parametrize("model, tags", [
    ("missing:1b", []),
    ("example:1b-cloud", [{"name": "example:1b-cloud"}]),
    ("alias:latest", [{"name": "alias:latest", "remote_host": "https://example.org"}]),
])
def test_no_chat_for_missing_or_remote_model(connection, model, tags):
    connection.getresponse.return_value = response({"models": tags})
    assert main(["--question", "Private", "--model", model]) == 1
    connection.request.assert_called_once_with("GET", "/api/tags")
    assert not Path("results").exists()


@pytest.mark.parametrize("failure, message", [
    (ConnectionRefusedError(), "Cannot reach"),
    (response(b"bad response", 503), "HTTP 503"),
    (response(b"bad JSON"), "Invalid JSON"),
    (response({"error": "Internal error"}), "Internal error"),
    (response({"done": False}), "Incomplete"),
    (reply(" "), "empty"),
])
def test_client_errors(connection, failure, message):
    connection.getresponse.side_effect = [failure]
    with pytest.raises(OllamaError, match=message):
        Ollama(Generation()).chat("question")
    connection.close.assert_called_once()


@pytest.mark.parametrize("bad_line", ["{", "[]", "{}", '{"question":" "}',
                                      '{"id":"q","question":"Duplicate"}'])
def test_invalid_batch_fails_before_inference(connection, bad_line, capsys):
    Path("bad.jsonl").write_text('{"id":"q","question":"Valid"}\n' + bad_line, encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        main(["--input", "bad.jsonl"])
    assert exc.value.code == 2
    assert "bad.jsonl:2" in capsys.readouterr().err
    connection.request.assert_not_called()


@pytest.mark.parametrize("args", [
    [], ["--question", " "], ["--question", "X", "--input", "file"],
    ["--question", "X", "--max-tokens", "0"], ["--question", "X", "--temperature", "nan"],
    ["--question", "X", "--timeout", "-1"], ["--question", "X", "--port", "65536"],
])
def test_invalid_cli(connection, args):
    with pytest.raises(SystemExit) as exc:
        main(args)
    assert exc.value.code == 2
    connection.request.assert_not_called()


def test_development_dataset():
    items = load_questions(Path(__file__).resolve().parents[1] / "data/dev_questions.jsonl")
    assert len(items) == 8
    assert all(item.id.startswith("dev-") and item.category for item in items)
