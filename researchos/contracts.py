"""ResearchOS v1. The stable boundary shared by plugins, clients and evaluation."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal, Protocol

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

Mode = Literal["discover", "read", "compare"]
Status = Literal["planned", "needs_input", "done", "insufficient", "error"]
Verdict = Literal["comparable", "incompatible", "insufficient"]
Identifier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False, revalidate_instances="always")


class Route(Record):
    mode: Mode | None


class Request(Record):
    session_id: Identifier
    action: Literal["plan", "run", "resume", "trace"]
    question: str = ""
    mode: Mode | None = None
    paper_ids: list[Identifier] = Field(default_factory=list)


class Plan(Record):
    mode: Mode
    question: Identifier
    paper_ids: list[Identifier] = Field(default_factory=list)
    allowed_tools: list[str] = Field(default_factory=list)


class Paper(Record):
    id: Identifier
    title: Identifier
    year: int
    abstract: str
    source_url: str
    pdf_path: Path


class Passage(Record):
    id: Identifier
    paper_id: Identifier
    page: int = Field(ge=1)
    text: Identifier
    section: str | None = None


class Ref(Record):
    paper_id: Identifier
    passage_id: Identifier
    page: int = Field(ge=1)
    quote: Identifier


class Finding(Record):
    dataset: str | None = None
    split: str | None = None
    metric: str | None = None
    protocol: str | None = None
    value: float | None = None
    unit: str | None = None
    ref: Ref | None = None


class Comparison(Record):
    verdict: Verdict
    reason: Identifier
    left: Finding
    right: Finding


class Answer(Record):
    markdown: Identifier
    paper_ids: list[Identifier] = Field(default_factory=list)
    refs: list[Ref] = Field(default_factory=list)
    verdict: Verdict | None = None


class RetrievalInfo(Record):
    method: Literal["embeddinggemma", "bm25"]
    model: str | None = None
    digest: str | None = None
    embedding_requests: int = Field(default=0, ge=0)
    fallback_reason: Literal["model_missing", "unavailable", "timeout", "invalid_response"] | None = None
    query_count: int | None = None
    candidate_count: int | None = None
    selected_count: int | None = None
    section_count: int | None = None
    estimated_evidence_tokens: int | None = None


class Event(Record):
    step: int = Field(ge=1)
    kind: str
    tool: str | None = None
    outcome: str
    elapsed_ms: float = Field(default=0, ge=0)
    input_tokens: int | None = None
    output_tokens: int | None = None
    finish_reason: str | None = None
    path: str | None = None
    retrieval: RetrievalInfo | None = None


class ConversationMessage(Record):
    id: Identifier
    timestamp: AwareDatetime
    role: Literal["user", "assistant"]
    content: str
    paper_ids: list[Identifier] = Field(default_factory=list)
    refs: list[Ref] = Field(default_factory=list)


class SessionTokens(Record):
    """Reported model usage across all plans, plus the estimated retained history."""
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    incomplete: bool = False
    history_tokens: int = Field(default=0, ge=0)


class Reply(Record):
    session_id: Identifier
    status: Status
    plan: Plan | None = None
    answer: Answer | None = None
    events: list[Event] = Field(default_factory=list)
    messages: list[ConversationMessage] = Field(default_factory=list)
    tokens: SessionTokens | None = None


class Context(Protocol):
    def call(self, name: str, **args: Any) -> Any: ...
    def generate[T: BaseModel](self, prompt: str, schema: type[T], *, optional: bool = False) -> T | None: ...


@dataclass(frozen=True)
class Plugin:
    name: Mode
    instructions: Path
    tools: Mapping[str, Callable[..., Any]]
    execute: Callable[[Plan, Context], Answer]
    version: str = "1"
    # Optional pure projection of a partial structured response onto checked citations.
    preview: Callable[[str, str, list[Passage]], list[tuple[str, Ref]]] | None = None
    preview_draft: Callable[[str, str, list[Passage]], tuple[str, Ref] | None] | None = None


class MissingDependencyError(ImportError):
    """A fixed, client-safe installation hint for an optional dependency."""


class ToolError(Exception):
    """Raise with a stable code. Never include the raw exception or credentials."""

    def __init__(self, code: Literal["NOT_FOUND", "NO_TEXT", "INSUFFICIENT", "TRANSIENT"]):
        super().__init__(code)
        self.code = code
