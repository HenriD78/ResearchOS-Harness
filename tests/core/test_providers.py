import json
import os
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import pytest
from pydantic import ValidationError

from researchos.contracts import Route
from researchos.core.config import Settings
from researchos.core.providers.base import ProviderError, provider, usage
from researchos.core.providers.gemini import Gemini
from researchos.core.providers.ollama import Ollama


def response(payload):
    return Mock(status=200, read=Mock(return_value=json.dumps(payload).encode()))


def test_example_config():
    assert Settings.load(Path("config.example.toml")) == Settings()


@pytest.fixture
def local():
    with patch("researchos.core.providers.ollama.HTTPConnection") as factory:
        yield factory.return_value
        assert all(call.args[0] == "127.0.0.1" for call in factory.call_args_list)


def tags(**kwargs):
    return response({"models": [{"name": "qwen3.5:4b", **kwargs}]})


def test_local_schema_and_usage(local):
    local.getresponse.side_effect = [
        tags(),
        response({"done": True, "message": {"content": '{"mode":"discover"}'},
                  "prompt_eval_count": 40, "eval_count": 9}),
    ]
    result = Ollama(Settings()).generate("Survey retrieval systems", Route)
    assert result.mode == "discover"
    assert usage.get() == (40, 9)
    _, chat = local.request.call_args_list
    body = json.loads(chat.args[2])
    assert chat.args[1] == "/api/chat"
    assert body["format"] == Route.model_json_schema()
    assert body["stream"] is False and body["think"] is False
    assert "tools" not in body


@pytest.mark.parametrize("data", [
    {"models": []}, {"models": [{"name": "qwen3.5:4b", "remote_model": "cloud"}]},
])
def test_local_refuses_unavailable_or_cloud(local, data):
    local.getresponse.return_value = response(data)
    with pytest.raises(ProviderError):
        Ollama(Settings()).generate("text", Route)
    local.request.assert_called_once_with("GET", "/api/tags")


@pytest.mark.parametrize("body,error", [
    (response({"done": True, "message": {"content": "not JSON"}}), ValidationError),
    (response({"done": True, "done_reason": "length"}), ProviderError),
    (TimeoutError(), TimeoutError),
])
def test_local_provider_failures(local, body, error):
    local.getresponse.side_effect = [tags(), body]
    with pytest.raises(error):
        Ollama(Settings()).generate("text", Route)
    assert local.request.call_count == 2


@pytest.fixture
def google(tmp_path, monkeypatch):
    pytest.importorskip("google.genai")
    pytest.importorskip("dotenv")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GOOGLE_AI_STUDIO", raising=False)
    with patch("google.genai.Client") as client:
        client.return_value.__enter__.return_value = client.return_value
        aio = client.return_value.aio
        aio.__aenter__.return_value = aio
        aio.models.generate_content = AsyncMock()
        aio.models.generate_content_stream = AsyncMock()
        yield client


def test_gemini_requires_key(google):
    with pytest.raises(ProviderError, match="GOOGLE_AI_STUDIO"):
        Gemini(Settings(provider="gemini")).generate("q", Route)
    google.assert_not_called()


def test_gemini_config_and_no_secrets(google):
    Path(".env").write_text("GOOGLE_AI_STUDIO = fake-secret\n", encoding="utf-8")
    generate = google.return_value.aio.models.generate_content
    generate.return_value = Mock(text='{"mode":"read"}', candidates=[Mock(finish_reason="STOP")],
                                 usage_metadata=None)
    client = provider(Settings(provider="gemini", gemini_thinking_level="MINIMAL"))
    assert client.generate("question", Route) == Route(mode="read")
    assert google.call_args.kwargs["api_key"] == "fake-secret"
    assert google.call_args.kwargs["http_options"]["retry_options"]["attempts"] == 1
    assert "fake-secret" not in str(generate.call_args)
    assert generate.call_args.kwargs["config"]["response_json_schema"] == Route.model_json_schema()
    assert generate.call_args.kwargs["config"]["thinking_config"] == {
        "thinking_level": "MINIMAL", "include_thoughts": False}
    fault = RuntimeError("fake-secret")
    fault.code = 503
    generate.side_effect = fault
    with pytest.raises(ProviderError) as err:
        client.generate("question", Route)
    assert "fake-secret" not in str(err.value)
    assert "HTTP 503" in str(err.value)


def test_gemini_bad_json_and_timeout(google, monkeypatch):
    monkeypatch.setenv("GOOGLE_AI_STUDIO", "fake-secret")
    generate = google.return_value.aio.models.generate_content
    generate.side_effect = [
        Mock(text='{"mode":"forbidden"}', candidates=[Mock(finish_reason="STOP")],
             usage_metadata=None), TimeoutError(),
    ]
    client = Gemini(Settings(provider="gemini"))
    with pytest.raises(ValidationError):
        client.generate("question", Route)
    with pytest.raises(TimeoutError):
        client.generate("question", Route)


@pytest.mark.parametrize("name", ["ollama", "gemini"])
def test_opt_in_smoke(name):
    if os.getenv("RESEARCHOS_LIVE_PROVIDER") != name:
        pytest.skip("Set RESEARCHOS_LIVE_PROVIDER to opt into this network test.")
    client = provider(Settings(provider=name))
    assert client.generate("Return mode read.", Route).mode == "read"


def test_local_stream_control_and_usage(local):
    chunks = [
        {"message": {"content": '{"mode":', "thinking": "private"}, "done": False},
        {"message": {"content": '"read"}'}, "done": True, "done_reason": "stop",
         "prompt_eval_count": 40, "eval_count": 10},
    ]
    stream = Mock(status=200)
    stream.__iter__ = Mock(return_value=iter(json.dumps(d).encode() + b"\n" for d in chunks))
    local.getresponse.side_effect = [tags(), stream]
    parts = []
    result = Ollama(Settings()).generate_stream("test", Route, parts.append)
    assert result.mode == "read"
    assert parts == ['{"mode":', '"read"}'] and usage.get() == (40, 10)
    body = json.loads(local.request.call_args.args[2])
    assert body["stream"] is True and body["think"] is False
    assert local.close.call_count == 2


@pytest.mark.parametrize("last", [b"", b'{"error":"private text"}\n',
                                  b'{"done":true,"done_reason":"length","message":{"content":""}}\n'])
def test_local_truncated_stream(local, last):
    stream = Mock(status=200)
    stream.__iter__ = Mock(return_value=iter([b'{"message":{"content":"{}"}}\n', last]))
    local.getresponse.side_effect = [tags(), stream]
    with pytest.raises(ProviderError) as err:
        Ollama(Settings()).generate_stream("q", Route, lambda part: None)
    assert "private text" not in str(err.value)
    assert local.request.call_count == 2 and local.close.call_count == 2


async def responses(items):
    for item in items:
        yield item


def test_gemini_stream_and_usage(google, monkeypatch):
    monkeypatch.setenv("GOOGLE_AI_STUDIO", "fake-secret")
    generate = google.return_value.aio.models.generate_content_stream
    generate.return_value = responses([
        Mock(text='{"mode":', candidates=[Mock(finish_reason=None)], usage_metadata=None),
        Mock(text='"compare"}', candidates=[Mock(finish_reason="STOP")],
             usage_metadata=Mock(prompt_token_count=57, candidates_token_count=7)),
    ])
    pieces = []
    model = provider(Settings(provider="gemini"))
    assert model.generate_stream("q", Route, pieces.append).mode == "compare"
    assert pieces == ['{"mode":', '"compare"}']
    assert usage.get() == (57, 7)
    assert generate.call_args.kwargs["config"]["response_json_schema"] == Route.model_json_schema()
    assert not generate.call_args.kwargs["config"].get("automatic_continuation", False)
    google.return_value.aio.models.generate_content.assert_not_called()
    generate.return_value = responses([Mock(text='{"mode":"read"}', candidates=[Mock(finish_reason=None)],
                                       usage_metadata=None)])
    with pytest.raises(ProviderError):
        model.generate_stream("q", Route, pieces.append)


def test_ollama_interrupts_stream_without_line_breaks(monkeypatch):
    import socket
    import time
    from http.client import HTTPConnection
    from threading import Event, Thread

    client, server = socket.socketpair()
    stop = Event()

    def connect(connection):
        connection.sock = client

    def send():
        with server:
            server.settimeout(1)
            try:
                server.recv(4096)
                server.sendall(b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n")
                for _ in range(200):
                    server.sendall(b" ")
                    if stop.wait(0.01):
                        return
            except OSError:
                pass

    monkeypatch.setattr(HTTPConnection, "connect", connect)
    thread = Thread(target=send)
    thread.start()
    model = Ollama(Settings(timeout=0.15))
    model._checked = True
    start = time.monotonic()
    try:
        with pytest.raises(TimeoutError):
            model.generate_stream("test", Route, lambda part: None)
        assert time.monotonic() - start < 1
    finally:
        stop.set()
        client.close()
        thread.join(timeout=1)
    assert not thread.is_alive()


@pytest.mark.parametrize("streaming", [False, True])
def test_gemini_cancels_stalled_request(google, monkeypatch, streaming):
    import asyncio

    monkeypatch.setenv("GOOGLE_AI_STUDIO", "fake-secret")
    aio = google.return_value.aio
    stopped = Mock()

    async def stalled(**kwargs):
        try:
            await asyncio.sleep(5)
        finally:
            stopped()

    async def stream():
        yield Mock(text='{"mode":', candidates=[], usage_metadata=Mock(
            prompt_token_count=12, candidates_token_count=2))
        await stalled()

    aio.models.generate_content.side_effect = stalled
    aio.models.generate_content_stream.return_value = stream()
    model = Gemini(Settings(timeout=0.1))
    with pytest.raises(TimeoutError):
        model.generate_stream("test", Route, Mock() if streaming else None)
    stopped.assert_called_once()
    aio.__aexit__.assert_awaited_once()
    assert usage.get() == ((12, 2) if streaming else (None, None))
