import tomllib
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from researchos.contracts import Identifier, Record

DEFAULT_WORKSPACE = Path(".researchos/workspace")
NAMED_WORKSPACES = Path(".researchos/workspaces")


class Settings(Record):
    provider: Literal["ollama", "gemini"] = "ollama"
    ollama_model: Identifier = "qwen3.5:4b"
    ollama_port: int = Field(default=11434, ge=1, le=65535)
    ollama_temperature: float = Field(default=0.0, ge=0, le=2)
    ollama_num_ctx: int = Field(default=12288, gt=0)
    retrieval: Literal["auto", "bm25"] = "auto"
    embedding_model: Literal["embeddinggemma-2:440m"] = "embeddinggemma-2:440m"
    embedding_timeout: float = Field(default=15.0, gt=0, strict=True)
    gemini_model: Identifier = "gemini-3.5-flash-lite"
    gemini_thinking_level: Literal["MINIMAL", "LOW", "MEDIUM", "HIGH"] | None = None
    session_dir: Path = Path(".researchos/sessions")
    workspace_dir: Path = DEFAULT_WORKSPACE
    context_budget: int = Field(default=8000, gt=0)
    history_budget: int = Field(default=1000, gt=0)
    keep_recent_tokens: int = Field(default=600, gt=0)
    summary_max_tokens: int = Field(default=400, gt=0)
    timeout: float = Field(default=300.0, gt=0, strict=True)
    tool_timeout_seconds: float = Field(default=30.0, gt=0, strict=True)
    total_timeout_seconds: float = Field(default=240.0, gt=0, strict=True)
    max_tokens: int = Field(default=2048, gt=0)
    max_tool_attempts: int = Field(default=8, ge=0)
    max_model_calls: int = Field(default=3, ge=0)
    max_retries: int = Field(default=1, ge=0, le=1)

    @model_validator(mode="before")
    @classmethod
    def legacy_database(cls, data):
        if isinstance(data, dict) and "database" in data:
            data = data.copy()
            legacy = data.pop("database")
            if "session_dir" not in data:
                if not isinstance(legacy, (str, Path)) or not Path(legacy).name:
                    raise ValueError("Expected a database file path.")
                path = Path(legacy)
                data["session_dir"] = path.with_suffix("" if path.suffix else ".sessions")
        return data

    @model_validator(mode="after")
    def check_context_limits(self):
        if self.history_budget >= self.context_budget:
            raise ValueError("Leave room for the current task in context_budget.")
        if self.keep_recent_tokens + self.summary_max_tokens > self.history_budget:
            raise ValueError("Recent messages and summary must fit in history_budget.")
        return self

    @classmethod
    def load(cls, path: Path = Path("config.toml")):
        if not path.exists():
            return cls()
        with path.open("rb") as source:
            return cls.model_validate(tomllib.load(source))
