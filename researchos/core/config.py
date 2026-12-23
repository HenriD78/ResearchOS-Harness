import tomllib
from pathlib import Path
from typing import Literal

from pydantic import Field

from researchos.contracts import Identifier, Record


class Settings(Record):
    provider: Literal["ollama", "gemini"] = "ollama"
    ollama_model: Identifier = "qwen3.5:4b"
    ollama_port: int = Field(default=11434, ge=1, le=65535)
    gemini_model: Identifier = "gemini-3.5-flash-lite"
    database: Path = Path(".researchos/sessions.sqlite3")
    timeout: float = Field(default=180, gt=0)
    max_tokens: int = Field(default=2048, gt=0)
    max_tool_attempts: int = Field(default=8, ge=0)
    max_model_calls: int = Field(default=3, ge=0)
    max_retries: int = Field(default=1, ge=0, le=1)

    @classmethod
    def load(cls, path: Path = Path("config.toml")):
        if not path.exists():
            return cls()
        with path.open("rb") as source:
            return cls.model_validate(tomllib.load(source))
