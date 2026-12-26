"""Offline semantic retrieval and failure handling through the real adapter."""

import json
from unittest.mock import Mock

import pytest

pytest.importorskip("pymupdf")

from examples.reading.demo import PAGES, write_pdf
from researchos.bootstrap import build
from researchos.contracts import Paper, Request, ToolError
from researchos.core.config import Settings
from researchos.core.events import retrieval_info
from researchos.core.providers.embedding import EmbeddingError, EmbeddingRequest
from researchos.evidence.retrieval import passages
from researchos.evidence.semantic import QUERY_PREFIX, Retriever

MODEL = "embeddinggemma-2:440m"


def vector(index):
    values = [0.0] * 768
    values[index] = 2.0
    return values


@pytest.fixture
def paper(tmp_path):
    path = write_pdf(tmp_path / "paper.pdf", PAGES)
    return Paper(id="P01", title="Example", year=2025, abstract="", source_url="", pdf_path=path)


@pytest.fixture
def server(monkeypatch):
    class Server:
        def __init__(self):
            self.digest = "digest-a"
            self.calls = []
            self.error = None
            self.missing = False
            self.remote = False
            self.bad_vectors = False

        def connection(self, host, port, timeout):
            assert host == "127.0.0.1" and timeout > 0
            connection = Mock()

            def request(method, path, body=None, headers=None):
                self.calls.append((path, json.loads(body) if body else None))
                if self.error:
                    raise self.error
                if path == "/api/tags":
                    models = [] if self.missing else [
                        {"name": MODEL, "digest": self.digest, "remote_host": "cloud" if self.remote else ""}
                    ]
                    data = {"models": models}
                else:
                    payload = json.loads(body)
                    assert method == "POST" and path == "/api/embed"
                    assert payload["model"] == MODEL and payload["truncate"] is False
                    inputs = payload["input"]
                    vectors = [vector(1 if "84%" in text or text.startswith(QUERY_PREFIX) else 0)
                               for text in inputs]
                    data = {"model": MODEL, "embeddings": [[]] if self.bad_vectors else vectors}
                connection.getresponse.return_value.status = 200
                connection.getresponse.return_value.read1.side_effect = [json.dumps(data).encode(), b""]

            connection.request.side_effect = request
            return connection

        @property
        def embeds(self):
            return [body["input"] for path, body in self.calls if path == "/api/embed"]

    fake = Server()
    monkeypatch.setattr("researchos.core.providers.embedding.HTTPConnection", fake.connection)
    return fake


def test_semantic_ranking_cache_and_invalidation(paper, server):
    retriever = Retriever(Settings())
    query = "What was the measured performance?"
    assert retriever(paper, query, k=1)[0].page == 2
    assert retrieval_info.get().method == "embeddinggemma"
    assert retrieval_info.get().embedding_requests == 2
    assert len(server.embeds[0]) == 2
    assert server.embeds[1] == [QUERY_PREFIX + query]
    assert retriever(paper, query, k=1)[0].page == 2
    assert retrieval_info.get().embedding_requests == 1
    assert len(server.embeds) == 3
    server.digest = "digest-b"
    retriever(paper, query)
    assert retrieval_info.get().digest == "digest-b"
    assert len(server.embeds) == 5
    write_pdf(paper.pdf_path, [["Updated document."], PAGES[1]])
    retriever(paper, query)
    assert len(server.embeds) == 7
    assert "Updated document" in server.embeds[-2][0]


def test_multi_query_embeddings_are_batched(paper, server):
    found = Retriever(Settings())(paper, "method", k=6, queries=["accuracy", "evaluation"])
    assert len({p.id for p in found}) == len(found) == 2
    assert server.embeds[-1] == [QUERY_PREFIX + q for q in ("method", "accuracy", "evaluation")]
    info = retrieval_info.get()
    assert info.query_count == 3 and info.selected_count == 2


@pytest.mark.parametrize("cause,reason", [
    ("missing", "model_missing"), ("remote", "model_missing"),
    ("timeout", "timeout"), ("unavailable", "unavailable"),
    ("bad_vectors", "invalid_response"),
])
def test_fallback_matches_bm25(paper, server, cause, reason):
    if cause in ("missing", "remote", "bad_vectors"):
        setattr(server, cause, True)
    else:
        server.error = TimeoutError() if cause == "timeout" else ConnectionRefusedError()
    retriever = Retriever(Settings())
    expected = passages(paper, "accuracy")
    assert retriever(paper, "accuracy") == expected
    info = retrieval_info.get()
    assert info.method == "bm25" and info.fallback_reason == reason
    assert len(retriever.cache) == 0
    assert len(server.calls) == (2 if cause == "bad_vectors" else 1)


def test_page_limits_summary_and_explicit_bm25(paper, server):
    retriever = Retriever(Settings())
    assert retriever(paper, "page 99 accuracy") == []
    assert retriever(paper, "Summarize P01")[0].page == 1
    assert not server.calls
    assert Retriever(Settings(retrieval="bm25"))(paper, "accuracy") == passages(paper, "accuracy")
    assert not server.calls
    assert {p.page for p in retriever(paper, "page 1 accuracy")} == {1}
    with pytest.raises(ToolError, match="NO_TEXT"):
        retriever(paper.model_copy(update={"pdf_path": paper.pdf_path.with_name("missing.pdf")}), "accuracy")


def test_budget_uses_shorter_timeout(server, monkeypatch):
    clock = Mock(side_effect=[0, 3])
    monkeypatch.setattr("researchos.core.providers.embedding.monotonic", clock)
    request = EmbeddingRequest(Settings(timeout=2, embedding_timeout=15))
    with pytest.raises(EmbeddingError, match="timeout"):
        request.digest()
    assert not server.calls


def test_default_bootstrap_and_saved_trace(tmp_path, paper, server):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    path = workspace / "paper.pdf"
    path.write_bytes(paper.pdf_path.read_bytes())
    # The catalog assigns a versioned workspace PDF ID.
    from researchos.core.catalog import pdf_id

    settings = Settings(session_dir=tmp_path / "sessions", provider="gemini")
    model = Mock()

    def generate(prompt, schema):
        if "unreported energy" in prompt:
            return schema.model_validate({"answered": False, "claims": []})
        return schema.model_validate({"answered": True, "claims": [{
            "statement": "The method reaches 84% accuracy.",
            "passage_id": "p2-1",
            "quote": "The method reaches 84% accuracy",
        }]})

    model.generate.side_effect = generate
    controller = build(settings, workspace=workspace, workspace_pdfs=True, model=model)
    selected = pdf_id(controller.registry.workspace, "paper.pdf")
    plan = Request(session_id="s", action="plan", mode="read", question="accuracy", paper_ids=[selected])
    run = Request(session_id="s", action="run")
    assert controller.handle(plan).status == "planned"
    assert not server.calls
    reply = controller.handle(run)
    assert reply.status == "done" and reply.answer.refs[0].page == 2
    assert reply.answer.refs[0].passage_id.startswith(f"{selected}-p2-1@")
    event = next(e for e in reply.events if e.tool == "passages")
    assert event.outcome == "ok" and event.retrieval.method == "embeddinggemma"
    assert event.retrieval.embedding_requests == 2
    calls = len(server.calls)
    reopened = build(settings, workspace=workspace, workspace_pdfs=True, model=model)
    assert reopened.handle(run) == reply
    for action in ("resume", "trace"):
        assert reopened.handle(Request(session_id="s", action=action)).events == reply.events
    assert len(server.calls) == calls
    unknown = plan.model_copy(update={"question": "What was the unreported energy consumption?"})
    assert controller.handle(unknown).status == "planned"
    unsupported = controller.handle(run)
    assert unsupported.status == "insufficient" and not unsupported.answer.refs


def test_fallback_keeps_citations_and_trace(tmp_path, paper, server):
    from examples.reading.demo import catalog, ScriptedModel
    from researchos import read
    from researchos.ui.render import retrieval_label

    server.missing = True
    settings = Settings(session_dir=tmp_path / "sessions")
    controller = build(settings, plugins=[catalog(paper), read.plugin(Retriever(settings))],
                       model=ScriptedModel())
    plan = Request(session_id="s", action="plan", mode="read", question="What was the accuracy?",
                   paper_ids=[paper.id])
    assert controller.handle(plan).status == "planned"
    reply = controller.handle(Request(session_id="s", action="run"))
    assert reply.status == "done"
    assert reply.answer.refs[0].page == 2
    event = next(e for e in reply.events if e.tool == "passages")
    assert event.outcome == "ok" and event.retrieval.fallback_reason == "model_missing"
    assert "BM25 (fallback: model missing)" in retrieval_label(event)
    assert [e.tool for e in reply.events if e.kind == "tool"] == ["paper", "passages", "check_refs"]


def test_expired_retrieval_cannot_fall_back_to_bm25(paper, monkeypatch):
    from researchos.core import deadline
    from researchos.core.providers.embedding import EmbeddingError

    clock = Mock(return_value=0)
    monkeypatch.setattr(deadline, "monotonic", clock)
    request = Mock(model=MODEL, requests=0)
    fallback = Mock()
    monkeypatch.setattr("researchos.evidence.semantic.rank_queries", fallback)

    def expire():
        clock.return_value = 3
        raise EmbeddingError("timeout")

    request.digest.side_effect = expire
    with deadline.until(3), pytest.raises(TimeoutError):
        Retriever(Settings(), request_factory=lambda _: request)(paper, "accuracy")
    fallback.assert_not_called()
    request.embed.assert_not_called()
