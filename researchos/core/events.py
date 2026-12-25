from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Literal

from researchos.contracts import Event, Plan, Ref, RetrievalInfo

# Like provider usage, metadata belongs to the current synchronous tool attempt.
retrieval_info: ContextVar[RetrievalInfo | None] = ContextVar("retrieval_info", default=None)


@dataclass(frozen=True)
class LiveEvent:
    """Request-local updates. No prompts, raw model chunks or tool payloads."""
    kind: Literal["plan_ready", "tool_start", "tool_end", "model_start", "model_progress",
                  "model_end", "claim_verified", "retry", "checkpoint_reused", "blocked", "run_end"]
    event: Event | None = None
    purpose: str = "skill"
    count: int | None = None
    statement: str = ""
    ref: Ref | None = None
    plan: Plan | None = None
    draft: str = ""


Observer = Callable[[LiveEvent], None]


class Stop(Exception):
    """A controlled stop with a client-safe message."""

    def __init__(self, message: str, status: Literal["needs_input", "insufficient", "error"] = "error"):
        super().__init__(message)
        self.status = status
