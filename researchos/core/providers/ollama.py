"""Local HTTP only. Never pull a model or follow a redirect."""

import json
from collections.abc import Callable
from http.client import HTTPConnection, HTTPException

from pydantic import BaseModel

from .. import deadline
from ..diagnostics import record
from ..config import Settings
from .base import ProviderError, bounded_connection, finish_reason, usage


class Ollama:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._checked = False

    def _request(self, path: str, payload: dict | None = None, on_text=None) -> dict:
        conn = HTTPConnection("127.0.0.1", self.settings.ollama_port, timeout=deadline.remaining())
        try:
            with bounded_connection(conn, deadline.remaining):
                if payload is None:
                    conn.request("GET", path)
                else:
                    conn.request("POST", path, json.dumps(payload), {"Content-Type": "application/json"})
                response = conn.getresponse()
                if response.status != 200:
                    raise ProviderError(f"Ollama returned HTTP {response.status}.")
                if on_text is not None:
                    return self._stream(response, on_text)
                body = json.loads(response.read())
        except TimeoutError:
            raise
        except (HTTPException, OSError, ValueError):
            raise ProviderError("Check the local Ollama server and port.") from None
        if not isinstance(body, dict) or body.get("error"):
            raise ProviderError("Invalid Ollama response.")
        return body

    @staticmethod
    def _stream(response, on_text):
        pieces = []
        for line in response:
            deadline.remaining()
            if not line.strip():
                continue
            chunk = json.loads(line)
            if not isinstance(chunk, dict) or chunk.get("error"):
                raise ProviderError("Invalid Ollama stream.")
            message = chunk.get("message")
            if not isinstance(message, dict) or not isinstance(message.get("content"), str):
                raise ProviderError("Invalid Ollama message.")
            if text := message["content"]:
                pieces.append(text)
                on_text(text)
            if chunk.get("done") is True:
                return {**chunk, "message": {"content": "".join(pieces)}}
        raise ProviderError("Ollama response incomplete or truncated.")

    def _check(self):
        name = self.settings.ollama_model
        models = self._request("/api/tags").get("models")
        if isinstance(models, list) and not name.lower().endswith(("-cloud", ":cloud")):
            for model in models:
                if isinstance(model, dict) and model.get("name") == name:
                    if not model.get("remote_host") and not model.get("remote_model"):
                        self._checked = True
                        return
        raise ProviderError("Choose an installed local tag from ollama list.")

    def generate[T: BaseModel](self, prompt: str, schema: type[T]) -> T:
        return self.generate_stream(prompt, schema, None)

    def generate_stream[T: BaseModel](self, prompt: str, schema: type[T],
                                      on_text: Callable[[str], None] | None) -> T:
        with deadline.until(deadline.monotonic() + self.settings.timeout):
            return self._generate(prompt, schema, on_text)

    def _generate(self, prompt, schema, on_text):
        if not self._checked:
            self._check()
        options = {"temperature": self.settings.ollama_temperature, "num_predict": self.settings.max_tokens,
                   "num_ctx": self.settings.ollama_num_ctx}
        record("prompt", model=self.settings.ollama_model, prompt=prompt, schema=schema.__name__, options=options)
        body = self._request("/api/chat", {
            "model": self.settings.ollama_model,
            "messages": [{"role": "user", "content": prompt}],
            "format": schema.model_json_schema(), "stream": on_text is not None, "think": False,
            "options": options,
        }, on_text)
        usage.set((body.get("prompt_eval_count"), body.get("eval_count")))
        reason = body.get("done_reason")
        finish_reason.set(reason if reason in ("stop", "length", "load", "unload") else None)
        message = body.get("message")
        if isinstance(message, dict) and isinstance(message.get("content"), str):
            record("raw_response", text=message["content"])
        if (body.get("done") is not True or body.get("done_reason") == "length"
                or not isinstance(message, dict) or not isinstance(message.get("content"), str)):
            raise ProviderError("Ollama response incomplete or truncated.")
        return schema.model_validate_json(message["content"], strict=True)
