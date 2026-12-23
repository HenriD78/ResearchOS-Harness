import os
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
        try:
            response = self.client.models.generate_content(
                model=self.settings.gemini_model, contents=prompt,
                config={"response_mime_type": "application/json",
                        "response_json_schema": schema.model_json_schema(),
                        "max_output_tokens": self.settings.max_tokens},
            )
            counts = response.usage_metadata
            if counts:
                usage.set((counts.prompt_token_count, counts.candidates_token_count))
            if not response.candidates or response.candidates[0].finish_reason != "STOP":
                raise ProviderError("Gemini response incomplete or blocked.")
            text = response.text
        except (TimeoutError, ProviderError):
            raise
        except Exception:
            # SDK error messages may contain request data or credentials.
            raise ProviderError("Gemini request failed. Check model, credentials and quota.") from None
        if not text:
            raise ProviderError("Empty Gemini response.")
        return schema.model_validate_json(text, strict=True)
