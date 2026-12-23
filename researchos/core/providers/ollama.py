"""Local HTTP only. Never pull a model or follow a redirect."""

import json
from http.client import HTTPConnection, HTTPException

from pydantic import BaseModel

from ..config import Settings
from .base import ProviderError, usage


class Ollama:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._checked = False

    def _request(self, path: str, payload: dict | None = None) -> dict:
        conn = HTTPConnection("127.0.0.1", self.settings.ollama_port, timeout=self.settings.timeout)
        try:
            if payload is None:
                conn.request("GET", path)
            else:
                conn.request("POST", path, json.dumps(payload), {"Content-Type": "application/json"})
            response = conn.getresponse()
            if response.status != 200:
                raise ProviderError(f"Ollama returned HTTP {response.status}.")
            body = json.loads(response.read())
        except TimeoutError:
            raise
        except (HTTPException, OSError, ValueError):
            raise ProviderError("Check the local Ollama server and port.") from None
        finally:
            conn.close()
        if not isinstance(body, dict) or body.get("error"):
            raise ProviderError("Invalid Ollama response.")
        return body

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
        if not self._checked:
            self._check()
        body = self._request("/api/chat", {
            "model": self.settings.ollama_model,
            "messages": [{"role": "user", "content": prompt}],
            "format": schema.model_json_schema(), "stream": False, "think": False,
            "options": {"temperature": 0, "num_predict": self.settings.max_tokens},
        })
        usage.set((body.get("prompt_eval_count"), body.get("eval_count")))
        message = body.get("message")
        if (body.get("done") is not True or body.get("done_reason") == "length"
                or not isinstance(message, dict) or not isinstance(message.get("content"), str)):
            raise ProviderError("Ollama response incomplete or truncated.")
        return schema.model_validate_json(message["content"], strict=True)
