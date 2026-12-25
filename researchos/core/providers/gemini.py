import os
from collections.abc import Callable
from functools import cached_property
from pathlib import Path

from pydantic import BaseModel

from ..config import Settings
from .base import ProviderError, usage


class Gemini:
    def __init__(self, settings: Settings):
        self.settings = settings

    @cached_property
    def client(self):
        try:
            from dotenv import dotenv_values
            from google import genai
        except ImportError:
            raise ProviderError("Install the gemini extra.") from None

        key = os.getenv("GOOGLE_AI_STUDIO") or dotenv_values(Path(".env")).get("GOOGLE_AI_STUDIO")
        if not key or not key.strip():
            raise ProviderError("Set GOOGLE_AI_STUDIO in the environment or .env.")
        return genai.Client(api_key=key.strip(), vertexai=False, http_options={
            "timeout": max(1, int(self.settings.timeout * 1000)),
            "retry_options": {"attempts": 1},
        })

    def generate[T: BaseModel](self, prompt: str, schema: type[T]) -> T:
        return self.generate_stream(prompt, schema, None)

    def generate_stream[T: BaseModel](self, prompt: str, schema: type[T],
                                      on_text: Callable[[str], None] | None) -> T:
        try:
            models = self.client.models
            from google.genai.types import GenerateContentConfig

            config = {"response_mime_type": "application/json",
                      "response_json_schema": schema.model_json_schema(),
                      "max_output_tokens": self.settings.max_tokens}
            if "automatic_continuation" in GenerateContentConfig.model_fields:
                config["automatic_continuation"] = False
            kwargs = dict(model=self.settings.gemini_model, contents=prompt, config=config)
            responses = (models.generate_content_stream(**kwargs) if on_text is not None
                         else [models.generate_content(**kwargs)])
            pieces = []
            finish = None
            try:
                for response in responses:
                    counts = response.usage_metadata
                    if counts:
                        usage.set((counts.prompt_token_count, counts.candidates_token_count))
                    if response.candidates:
                        finish = response.candidates[0].finish_reason or finish
                    # The SDK's text projection excludes thought parts.
                    if part := response.text:
                        pieces.append(part)
                        if on_text is not None:
                            on_text(part)
            finally:
                if hasattr(responses, "close"):
                    responses.close()
            if finish != "STOP":
                raise ProviderError("Gemini response incomplete or blocked.")
            text = "".join(pieces)
        except (TimeoutError, ProviderError):
            raise
        except Exception:
            # SDK error messages may contain request data or credentials.
            raise ProviderError("Gemini request failed. Check model, credentials and quota.") from None
        if not text:
            raise ProviderError("Empty Gemini response.")
        return schema.model_validate_json(text, strict=True)
