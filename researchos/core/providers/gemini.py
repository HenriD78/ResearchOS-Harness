import asyncio
import os
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from pathlib import Path

from pydantic import BaseModel

from .. import deadline
from ..diagnostics import record
from ..config import Settings
from .base import ProviderError, finish_reason, usage


class Gemini:
    def __init__(self, settings: Settings):
        self.settings = settings

    def _client(self):
        try:
            from dotenv import dotenv_values
            from google import genai
        except ImportError:
            raise ProviderError("Install the gemini extra.") from None

        key = os.getenv("GOOGLE_AI_STUDIO") or dotenv_values(Path(".env")).get("GOOGLE_AI_STUDIO")
        if not key or not key.strip():
            raise ProviderError("Set GOOGLE_AI_STUDIO in the environment or .env.")
        return genai.Client(api_key=key.strip(), vertexai=False, http_options={
            "timeout": max(1, int(deadline.remaining() * 1000)),
            "retry_options": {"attempts": 1},
        })

    def generate[T: BaseModel](self, prompt: str, schema: type[T]) -> T:
        return self.generate_stream(prompt, schema, None)

    def generate_stream[T: BaseModel](self, prompt: str, schema: type[T],
                                      on_text: Callable[[str], None] | None) -> T:
        record("prompt", model=self.settings.gemini_model, prompt=prompt, schema=schema.__name__,
               options={"max_output_tokens": self.settings.max_tokens,
                        "thinking_level": self.settings.gemini_thinking_level})
        pieces = []
        finish = None
        tokens = (None, None)

        def receive(response):
            nonlocal finish, tokens
            deadline.remaining()
            counts = response.usage_metadata
            if counts:
                tokens = (counts.prompt_token_count, counts.candidates_token_count)
            if response.candidates:
                finish = response.candidates[0].finish_reason or finish
            # The SDK's text projection excludes thought parts.
            if part := response.text:
                pieces.append(part)
                if on_text is not None:
                    on_text(part)

        async def request():
            # Each synchronous invocation owns its event loop and SDK transports.
            with self._client() as client:
                from google.genai.types import GenerateContentConfig

                config = {"response_mime_type": "application/json",
                          "response_json_schema": schema.model_json_schema(),
                          "max_output_tokens": self.settings.max_tokens}
                if self.settings.gemini_thinking_level:
                    config["thinking_config"] = {"thinking_level": self.settings.gemini_thinking_level,
                                                 "include_thoughts": False}
                if "automatic_continuation" in GenerateContentConfig.model_fields:
                    config["automatic_continuation"] = False
                kwargs = dict(model=self.settings.gemini_model, contents=prompt, config=config)
                async with client.aio as aio, asyncio.timeout(deadline.remaining()):
                    if on_text is None:
                        receive(await aio.models.generate_content(**kwargs))
                    else:
                        stream = await aio.models.generate_content_stream(**kwargs)
                        async for response in stream:
                            receive(response)

        try:
            with deadline.until(deadline.monotonic() + self.settings.timeout):
                try:
                    asyncio.get_running_loop()
                except RuntimeError:
                    asyncio.run(request())
                else:
                    # A notebook may already own the caller's loop. Join before returning.
                    with ThreadPoolExecutor(max_workers=1) as pool:
                        pool.submit(copy_context().run, asyncio.run, request()).result()
                deadline.remaining()
            if finish != "STOP":
                raise ProviderError("Gemini response incomplete or blocked.")
            text = "".join(pieces)
        except (TimeoutError, ProviderError):
            raise
        except Exception as exc:
            # SDK error messages may contain request data or credentials.
            code = getattr(exc, "code", None)
            if code == 503:
                raise ProviderError("Gemini service unavailable (HTTP 503).") from None
            detail = f" (HTTP {code})" if type(code) is int and 400 <= code <= 599 else ""
            raise ProviderError(f"Gemini request failed{detail}. Check model, credentials and quota.") from None
        finally:
            usage.set(tokens)
            reason = getattr(finish, "value", finish)
            finish_reason.set(reason if isinstance(reason, str) and reason.isupper() and len(reason) < 40 else None)
            record("raw_response", text="".join(pieces))
        if not text:
            raise ProviderError("Empty Gemini response.")
        return schema.model_validate_json(text, strict=True)
