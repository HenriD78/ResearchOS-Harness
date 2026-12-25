"""Private, versioned JSONL records. Public messages and events are projections."""

from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, JsonValue, TypeAdapter

from researchos.contracts import Answer, Event, Identifier, Mode, Plan, Record
from .tools.types import MutationIntent


class Header(Record):
    type: Literal["session"]
    version: Literal[1]
    id: Identifier
    timestamp: AwareDatetime
    cwd: str
    workspace_id: str | None = None


class Entry(Record):
    id: Identifier
    parentId: Identifier | None
    timestamp: AwareDatetime
    planId: Identifier
    runId: Identifier | None
    active_seconds: float = Field(default=0, ge=0)


class Message(Entry):
    type: Literal["message"]
    role: Literal["user", "assistant"]
    content: str
    paper_ids: list[Identifier]
    mode: Mode | None
    plan: Plan | None = None
    signature: Identifier | None = None
    event: Event | None = None


class ModelChange(Entry):
    type: Literal["model_change"]
    provider: Identifier
    model: Identifier
    max_tokens: int = Field(gt=0)


class Approval(Entry):
    type: Literal["approval"]
    event: Event
    max_tool_attempts: int = Field(ge=0)
    max_model_calls: int = Field(ge=0)
    max_retries: int = Field(ge=0, le=1)


class OperationStart(Entry):
    type: Literal["operation_start"]
    reserved_seconds: float = Field(default=0, ge=0)
    event: Event
    purpose: Literal["routing", "compaction", "skill"]
    position: int = Field(ge=0)
    signature: Identifier


class OperationEnd(Entry):
    type: Literal["operation_end"]
    event: Event
    position: int = Field(ge=0)
    result: JsonValue = None


class FileMutation(Entry):
    type: Literal["file_mutation"]
    position: int = Field(ge=1)
    intent: MutationIntent


class Blocked(Entry):
    type: Literal["blocked"]
    event: Event


class Compaction(Entry):
    type: Literal["compaction"]
    summary: Identifier
    firstKeptEntryId: Identifier
    source: Literal["model", "local"]


class RunEnd(Entry):
    type: Literal["run_end"]
    event: Event
    answer: Answer
    selected: Identifier | None
    ranked: list[Identifier]


ENTRY = TypeAdapter(Annotated[
    Message | ModelChange | Approval | OperationStart | OperationEnd | FileMutation | Blocked | Compaction | RunEnd,
    Field(discriminator="type"),
])
