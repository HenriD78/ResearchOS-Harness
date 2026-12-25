"""Bounded local embedding requests, independent of chat generation."""

import json
import math
import socket
from http.client import HTTPConnection, HTTPException
from threading import Timer
from time import monotonic

from ..config import Settings

DIMENSIONS = 768


class EmbeddingError(Exception):
    """A fixed diagnostic suitable for the retrieval trace."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class EmbeddingRequest:
    """One retrieval's shared deadline and physical embedding request count."""

    def __init__(self, settings: Settings):
        self.model = settings.embedding_model
        self.port = settings.ollama_port
        self.deadline = monotonic() + min(settings.embedding_timeout, settings.timeout)
        self.requests = 0

    def remaining(self) -> float:
        remaining = self.deadline - monotonic()
        if remaining <= 0:
            raise EmbeddingError("timeout")
        return remaining

    def _request(self, path, payload=None):
        connection = HTTPConnection("127.0.0.1", self.port, timeout=self.remaining())
        timer = None
        try:
            connection.connect()
            sock = connection.sock

            def interrupt():
                # Interrupt a blocked header or body read, including a slow stream.
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

            timer = Timer(self.remaining(), interrupt)
            timer.daemon = True
            timer.start()
            if payload is None:
                connection.request("GET", path)
            else:
                self.requests += 1
                connection.request("POST", path, json.dumps(payload),
                                   {"Content-Type": "application/json"})
            response = connection.getresponse()
            if response.status != 200:
                reason = "model_missing" if path == "/api/embed" and response.status == 404 else "unavailable"
                raise EmbeddingError(reason)
            # Bound streaming reads by the shared deadline as well as socket inactivity.
            parts = []
            while True:
                remaining = self.remaining()
                if connection.sock is not None:
                    connection.sock.settimeout(remaining)
                part = response.read1(65536)
                if not part:
                    break
                parts.append(part)
            self.remaining()
            data = json.loads(b"".join(parts))
        except TimeoutError:
            raise EmbeddingError("timeout") from None
        except (OSError, HTTPException):
            self.remaining()
            raise EmbeddingError("unavailable") from None
        except ValueError:
            self.remaining()
            raise EmbeddingError("invalid_response") from None
        finally:
            if timer is not None:
                timer.cancel()
            connection.close()
        if not isinstance(data, dict) or data.get("error"):
            raise EmbeddingError("invalid_response")
        return data

    def digest(self) -> str:
        models = self._request("/api/tags").get("models")
        if not isinstance(models, list):
            raise EmbeddingError("invalid_response")
        for model in models:
            if isinstance(model, dict) and model.get("name") == self.model:
                if model.get("remote_host") or model.get("remote_model"):
                    break
                digest = model.get("digest")
                if isinstance(digest, str) and digest:
                    return digest
                raise EmbeddingError("invalid_response")
        raise EmbeddingError("model_missing")

    def embed(self, texts: list[str]) -> list[list[float]]:
        data = self._request("/api/embed", {"model": self.model, "input": texts, "truncate": False})
        vectors = data.get("embeddings")
        if data.get("model") != self.model or not isinstance(vectors, list) or len(vectors) != len(texts):
            raise EmbeddingError("invalid_response")
        normalized = []
        for vector in vectors:
            if (not isinstance(vector, list) or len(vector) != DIMENSIONS
                    or any(type(value) not in (int, float) for value in vector)):
                raise EmbeddingError("invalid_response")
            try:
                norm = math.hypot(*vector)
            except OverflowError:
                raise EmbeddingError("invalid_response") from None
            if not math.isfinite(norm) or not norm:
                raise EmbeddingError("invalid_response")
            normalized.append([value / norm for value in vector])
        self.remaining()
        return normalized
