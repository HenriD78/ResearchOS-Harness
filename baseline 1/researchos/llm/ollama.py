"""Non-streaming, loopback-only Ollama client. No proxy, redirects or model pulls."""

import json
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException


class OllamaError(Exception):
    """Local model selection, connection or inference failed."""


@dataclass(frozen=True)
class Generation:
    model: str = "qwen3.5:4b"
    temperature: float = 0.0
    max_tokens: int = 2048
    timeout: float = 180.0
    think: bool = False


@dataclass(frozen=True)
class Reply:
    answer: str
    input_tokens: int | None
    output_tokens: int | None
    done_reason: str | None


class Ollama:
    def __init__(self, config: Generation, port: int = 11434):
        self.config = config
        self.port = port

    def _request(self, path: str, payload: dict | None = None) -> dict:
        connection = HTTPConnection("127.0.0.1", self.port, timeout=self.config.timeout)
        try:
            if payload is None:
                connection.request("GET", path)
            else:
                connection.request(
                    "POST", path, json.dumps(payload), {"Content-Type": "application/json"}
                )
            response = connection.getresponse()
            body = response.read()
            if response.status != 200:
                detail = body.decode(errors="replace")[:300]
                raise OllamaError(f"Ollama HTTP {response.status}: {detail}")
            data = json.loads(body)
        except TimeoutError as exc:
            raise OllamaError(f"Ollama timed out after {self.config.timeout:g}s") from exc
        except (OSError, HTTPException) as exc:
            raise OllamaError(
                f"Cannot reach Ollama on 127.0.0.1:{self.port}. Check the server and port. {exc}"
            ) from exc
        except ValueError as exc:
            raise OllamaError("Invalid JSON response from Ollama") from exc
        finally:
            connection.close()
        if not isinstance(data, dict):
            raise OllamaError("Expected an object from Ollama")
        if data.get("error"):
            raise OllamaError(str(data["error"]))
        return data

    def check_model(self, name: str | None = None) -> None:
        if name is None:
            name = self.config.model
        models = self._request("/api/tags").get("models")
        if not isinstance(models, list):
            raise OllamaError("Invalid model list from Ollama")
        for model in models:
            if isinstance(model, dict) and model.get("name") == name:
                if (
                    model.get("remote_host") or model.get("remote_model")
                    or name.lower().endswith(("-cloud", ":cloud"))
                ):
                    raise OllamaError(f"Cloud model {name!r} is disabled. Choose a local model.")
                return
        raise OllamaError(f"Model {name!r} unavailable. Use an exact local tag from 'ollama list'.")

    def embed(self, model: str, inputs: list[str]) -> list[list[float]]:
        data = self._request("/api/embed", {
            "model": model, "input": inputs, "truncate": False,
        })
        vectors = data.get("embeddings")
        if not isinstance(vectors, list) or len(vectors) != len(inputs):
            raise OllamaError("Unexpected number of embeddings from Ollama")
        return vectors

    def chat(self, prompt: str) -> Reply:
        config = self.config
        data = self._request("/api/chat", {
            "model": config.model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "think": config.think,
            "options": {"temperature": config.temperature, "num_predict": config.max_tokens},
        })
        message = data.get("message")
        answer = message.get("content") if isinstance(message, dict) else None
        if data.get("done") is not True or not isinstance(answer, str) or not answer.strip():
            raise OllamaError("Incomplete or empty response from Ollama")
        return Reply(
            answer, data.get("prompt_eval_count"), data.get("eval_count"), data.get("done_reason")
        )
