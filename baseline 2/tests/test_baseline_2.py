import csv
import hashlib
import json
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from researchos.baseline_2.__main__ import main
from researchos.baseline_2.retrieval import DEFAULT_MODEL, load_corpus
from researchos.evaluation.questions import load_questions
from researchos.llm.ollama import Generation


def response(**data):
    return Mock(status=200, read=Mock(return_value=json.dumps(data).encode()))


def tags():
    return response(models=[{"name": Generation.model}, {"name": DEFAULT_MODEL}])


def reply(text, reason="stop"):
    return response(message={"content": text}, done=True, done_reason=reason,
                    prompt_eval_count=50, eval_count=12)


def passage(key):
    return {"id": key, "paper_id": "paper-" + key, "title": "Title " + key,
            "source": "https://example.org/" + key, "location": "Abstract",
            "text": "Evidence " + key, "gold": "hidden"}


@pytest.fixture
def connection(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("papers.jsonl").write_text("\n".join(json.dumps(passage(k)) for k in "abc"), encoding="utf-8")
    with patch("researchos.llm.ollama.HTTPConnection") as factory:
        yield factory.return_value
        assert all(call.args[0] == "127.0.0.1" for call in factory.call_args_list)


def results():
    directory, = Path("results").glob("baseline_2_*")
    records = [json.loads(line) for line in (directory / "results.jsonl").read_text(encoding="utf-8").splitlines()]
    with (directory / "summary.csv").open(newline="", encoding="utf-8") as summary:
        return records, list(csv.DictReader(summary))


def test_fixed_cosine_search_and_one_generation(connection, capsys):
    connection.getresponse.side_effect = [
        tags(), tags(), response(embeddings=[[100, 100], [3, 0], [1, 0]]),
        response(embeddings=[[2, 0]]), reply("Found [1]."),
    ]
    assert main(["--question", "Find {x}", "--corpus", "papers.jsonl", "--top-k", "2"]) == 0
    captured = capsys.readouterr()
    assert captured.out == "Found [1].\n"
    assert "[1] Title b" in captured.err
    (row,), (summary,) = results()
    assert row["answer"] == "Found [1]."
    assert row["prompt_version"] == "baseline_2.v3"
    assert row["corpus_sha256"] == hashlib.sha256(Path("papers.jsonl").read_bytes()).hexdigest()
    assert row["corpus_size"] == 3 and row["top_k"] == 2
    assert row["latency_ms"] >= row["retrieval_ms"] >= 0
    assert [hit["id"] for hit in row["retrieved"]] == ["b", "c"]
    assert row["retrieved"][0]["score"] == pytest.approx(1)
    assert row["prompt"].endswith("Question:\nFind {x}")
    assert "Evidence a" not in row["prompt"] and "hidden" not in row["prompt"]
    assert row["prompt"].index("[1] Title b") < row["prompt"].index("[2] Title c")
    assert summary["input_tokens"] == "50" and summary["output_tokens"] == "12"
    calls = connection.request.call_args_list
    assert [c.args[1] for c in calls] == [
        "/api/tags", "/api/tags", "/api/embed", "/api/embed", "/api/chat",
    ]
    documents, query, chat = [json.loads(c.args[2]) for c in calls[2:]]
    assert documents["model"] == query["model"] == DEFAULT_MODEL
    assert documents["truncate"] is False
    assert documents["input"] == [f"search_document: Title {k}\nEvidence {k}" for k in "abc"]
    assert query["input"] == ["search_query: Find {x}"]
    assert chat["model"] == Generation.model
    assert chat["options"] == {"temperature": 0.0, "num_predict": 2048}
    assert chat["messages"] == [{"role": "user", "content": row["prompt"]}]


def test_batch_reuses_index_and_continues_after_failures(connection):
    Path("batch.jsonl").write_text("\n".join(
        json.dumps({"question": q, "gold": "private"}) for q in ["First", "Second", "Third", "Last"]
    ), encoding="utf-8")
    connection.getresponse.side_effect = [
        tags(), tags(), response(embeddings=[[1, 0], [0, 1], [-1, 0]]),
        response(embeddings=[[1, 0]]), reply("Cut off", "length"),
        TimeoutError(),
        response(embeddings=[[0, 1]]), TimeoutError(),
        response(embeddings=[[-1, 0]]), reply("Done"),
    ]
    assert main(["--input", "batch.jsonl", "--corpus", "papers.jsonl"]) == 1
    rows, summary = results()
    assert [r["status"] for r in summary] == ["truncated", "error", "error", "success"]
    assert rows[0]["answer"] == "Cut off"
    assert rows[1]["prompt"] is None and rows[1]["retrieved"] == []
    assert "timed out" in rows[1]["error"]
    assert rows[2]["retrieved"][0]["id"] == "b" and rows[2]["answer"] is None
    assert rows[3]["retrieved"][0]["id"] == "c" and len(rows[3]["retrieved"]) == 3
    assert "private" not in rows[3]["prompt"] and "Cut off" not in rows[3]["prompt"]
    assert rows[3]["answer"] == "Done"


@pytest.mark.parametrize("bad", ["", "{", "[]", "{}", '{"text":3}', json.dumps(passage("a"))])
def test_bad_corpus_rejected_before_inference(connection, bad):
    Path("bad.jsonl").write_text(json.dumps(passage("a")) + "\n" + bad if bad else "", encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        main(["--question", "Q", "--corpus", "bad.jsonl"])
    assert exc.value.code == 2
    connection.request.assert_not_called()


@pytest.mark.parametrize("args", [["--top-k", "0"], ["--top-k", "-1"], ["--timeout", "nan"]])
def test_bad_options(connection, args):
    with pytest.raises(SystemExit) as exc:
        main(["--question", "Q", *args])
    assert exc.value.code == 2
    connection.request.assert_not_called()


@pytest.mark.parametrize("models", [[], [{"name": DEFAULT_MODEL, "remote_host": "example.org"}]])
def test_embedding_model_must_be_local(connection, models):
    connection.getresponse.side_effect = [tags(), response(models=models)]
    assert main(["--question", "Q"]) == 1
    assert all(call.args[0] == "GET" for call in connection.request.call_args_list)
    assert not Path("results").exists()


@pytest.mark.parametrize("vectors", [[], [[0], [1], [1]], [[1], [2, 3], [4]],
                                     [[1], ["x"], [1]], [[1], [float("nan")], [2]]])
def test_invalid_index_stops_before_chat(connection, vectors):
    connection.getresponse.side_effect = [tags(), tags(), response(embeddings=vectors)]
    assert main(["--question", "Q", "--corpus", "papers.jsonl"]) == 1
    assert not Path("results").exists()


def test_default_cutoff_and_attribution(connection):
    papers, _ = load_corpus()
    connection.getresponse.side_effect = [
        tags(), tags(), response(embeddings=[[1, 0]] * len(papers)),
        response(embeddings=[[1, 0]]), reply("See [1]."),
    ]
    assert main(["--question", "Explain attention."]) == 0
    (row,), _ = results()
    assert len(row["retrieved"]) == row["top_k"] == 6
    for rank, passage in enumerate(papers[:6], 1):
        assert f"[{rank}] {passage.title} — {passage.authors}" in row["prompt"]
    assert papers[6].title not in row["prompt"]


def test_development_data():
    papers, _ = load_corpus()
    assert len({p.paper_id for p in papers}) == 30
    assert all(p.authors for p in papers)
    assert all(p.source.startswith("https://arxiv.org/abs/" + p.paper_id + "v") for p in papers)
    project = Path(__file__).resolve().parents[1]
    data = project / "data/dev_questions.jsonl"
    assert data.read_bytes() == (project.parent / "baseline 1/data/dev_questions.jsonl").read_bytes()
    assert len(load_questions(data)) == 8
