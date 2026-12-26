"""One append-only message chain per session, with a single local writer."""

import hashlib
import json
import os
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from pydantic import JsonValue, ValidationError

from researchos.contracts import Answer, ConversationMessage, Event, Plan, Reply, Request, SessionTokens

from . import deadline
from .config import Settings
from .events import LiveEvent, Observer, Stop
from .history import history_tokens
from .session_entries import (
    ENTRY, Approval, Blocked, Compaction, Entry, FileMutation, Header, Message, ModelChange,
    OperationEnd, OperationStart, RunEnd,
)
from .tools.types import MutationIntent
from .storage import private_open, storage_lock
from .workspace import Workspace, digest


def fingerprint(data) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class SessionError(Exception):
    """The log could not be read or committed. Stop without appending an error to it."""


def require(condition: bool):
    if not condition:
        raise SessionError("Invalid session record.")


@dataclass
class Checkpoint:
    signature: str
    event: Event
    result: JsonValue = None
    intent: MutationIntent | None = None
    invalid_outputs: int = 0


@dataclass
class SessionState:
    """Fold entries into a visible transcript, model history and the latest task."""

    messages: list[ConversationMessage] = field(default_factory=list)
    dialogue: list[ConversationMessage] = field(default_factory=list)
    summary: str = ""
    model: tuple[str, str, int] | None = None
    selected: str | None = None
    ranked: list[str] = field(default_factory=list)
    plan_id: str | None = None
    run_id: str | None = None
    status: str = "empty"
    plan: Plan | None = None
    signature: str | None = None
    answer: Answer | None = None
    events: list[Event] = field(default_factory=list)
    checkpoints: list[Checkpoint] = field(default_factory=list)
    pending: OperationStart | None = None
    active_seconds: float = 0
    compaction_attempted: bool = False
    input_tokens: int = 0
    output_tokens: int = 0
    incomplete_usage: bool = False

    def selections(self, status: str, answer: Answer) -> tuple[str | None, list[str]]:
        if (status == "insufficient" and self.plan and self.plan.mode == "read"
                and answer.paper_ids == self.plan.paper_ids):
            require(len(self.plan.paper_ids) == 1)
            return self.plan.paper_ids[0], self.ranked
        if status == "done":
            require(self.status == "running" and self.plan is not None)
            if self.plan.mode == "read":
                require(len(self.plan.paper_ids) == 1)
                return self.plan.paper_ids[0], self.ranked
            if self.plan.mode == "discover":
                return self.selected, answer.paper_ids
        return self.selected, self.ranked

    def _begin(self, entry: Message):
        require(entry.planId == entry.id and entry.runId is None)
        require(entry.event is None and entry.plan is None and entry.signature is None)
        self.plan_id = entry.id
        self.run_id = None
        self.status = "planning"
        self.plan = None
        self.signature = None
        self.answer = None
        self.pending = None
        self.events.clear()
        self.checkpoints.clear()
        self.compaction_attempted = False
        message = ConversationMessage(id=entry.id, timestamp=entry.timestamp, role="user",
                                      content=entry.content, paper_ids=entry.paper_ids)
        self.messages.append(message)
        self.dialogue.append(message)

    def apply(self, entry: Entry):
        if isinstance(entry, Message) and entry.role == "user":
            self.active_seconds = entry.active_seconds
            self._begin(entry)
            return
        require(entry.active_seconds >= self.active_seconds)
        self.active_seconds = entry.active_seconds
        require(self.plan_id is not None and entry.planId == self.plan_id)
        if isinstance(entry, Approval):
            require(self.status in ("planned", "running") and entry.runId is not None)
            require(self.run_id in (None, entry.runId) and entry.event.kind == "running")
            require(self.pending is None)
            self.run_id = entry.runId
            self.status = "running"
            self.messages.append(ConversationMessage(
                id=entry.id, timestamp=entry.timestamp, role="user", content="/run"))
        require(entry.runId == self.run_id)
        if isinstance(entry, ModelChange):
            require(self.status == "planning")
            self.model = (entry.provider, entry.model, entry.max_tokens)
            return
        if isinstance(entry, Compaction):
            require(self.status == "running" and self.pending is None)
            boundary = next((i for i, msg in enumerate(self.dialogue)
                             if msg.id == entry.firstKeptEntryId and msg.role == "user"), None)
            require(boundary is not None and boundary > 0)
            self.summary = entry.summary
            self.dialogue = self.dialogue[boundary:]
            return
        if isinstance(entry, OperationEnd):
            self._finish(entry)
            return
        if isinstance(entry, FileMutation):
            require(self.pending is not None and self.pending.position == entry.position)
            require(self.pending.event.tool in ("write", "edit"))
            checkpoint = self.checkpoints[entry.position - 1]
            require(checkpoint.intent is None and entry.intent.result.path == self.pending.event.path)
            checkpoint.intent = entry.intent
            return

        event = entry.event
        require(event is not None and event.step == len(self.events) + 1)
        if isinstance(entry, Message):
            require(self.status == "planning" and event.kind == "planned")
            require(self.pending is None)
            require(entry.plan is not None and entry.signature is not None)
            require(entry.paper_ids == entry.plan.paper_ids and entry.mode == entry.plan.mode)
            self.status = "planned"
            self.plan, self.signature = entry.plan, entry.signature
            self.messages.append(ConversationMessage(
                id=entry.id, timestamp=entry.timestamp, role="assistant",
                content=entry.content, paper_ids=entry.paper_ids))
        elif isinstance(entry, OperationStart):
            self._start(entry)
        elif isinstance(entry, Blocked):
            require(self.status == "running" and event.kind == "blocked")
        elif isinstance(entry, RunEnd):
            require(self.status in ("planning", "planned", "running"))
            require(event.kind in ("done", "insufficient", "needs_input", "error"))
            require(self.pending is None)
            self.selected, self.ranked = self.selections(event.kind, entry.answer)
            require((entry.selected, entry.ranked) == (self.selected, self.ranked))
            self.status, self.answer = event.kind, entry.answer
            message = ConversationMessage(
                id=entry.id, timestamp=entry.timestamp, role="assistant",
                content=entry.answer.markdown, paper_ids=entry.answer.paper_ids, refs=entry.answer.refs)
            self.messages.append(message)
            self.dialogue.append(message)
        self.events.append(event)

    def _start(self, entry: OperationStart):
        event = entry.event
        require(self.pending is None and event.outcome == "started")
        require(event.kind == ("tool" if event.tool else "model"))
        require(self.status == ("planning" if entry.purpose == "routing" else "running"))
        if entry.purpose == "skill":
            require(1 <= entry.position <= len(self.checkpoints) + 1)
            checkpoint = Checkpoint(entry.signature, event)
            if entry.position == len(self.checkpoints) + 1:
                self.checkpoints.append(checkpoint)
            else:
                previous = self.checkpoints[entry.position - 1]
                require(previous.signature == entry.signature and previous.result is None)
                checkpoint.intent = previous.intent
                checkpoint.invalid_outputs = previous.invalid_outputs
                self.checkpoints[entry.position - 1] = checkpoint
        else:
            require(entry.position == 0 and event.kind == "model")
            if entry.purpose == "compaction":
                self.compaction_attempted = True
        self.pending = entry

    def _finish(self, entry: OperationEnd):
        require(self.pending is not None and self.pending.position == entry.position)
        start, end = self.pending.event, entry.event
        require((start.step, start.kind, start.tool, start.path) ==
                (end.step, end.kind, end.tool, end.path))
        require(end.outcome != "started")
        require((entry.result is not None) == (entry.position > 0 and end.outcome == "ok"))
        # Fold each committed model attempt once, even across plan changes and compaction.
        if end.kind == "model":
            if end.input_tokens is None or end.input_tokens < 0:
                self.incomplete_usage = True
            else:
                self.input_tokens += end.input_tokens
            if end.output_tokens is None or end.output_tokens < 0:
                self.incomplete_usage = True
            else:
                self.output_tokens += end.output_tokens
        if entry.position:
            checkpoint = self.checkpoints[entry.position - 1]
            if checkpoint.intent is not None and end.outcome == "ok":
                require(entry.result == checkpoint.intent.result.model_dump(mode="json"))
            checkpoint.event = end
            checkpoint.result = entry.result
            checkpoint.invalid_outputs += int(end.kind == "model" and end.outcome == "invalid_output")
        self.events[end.step - 1] = end
        self.pending = None


@dataclass(frozen=True)
class SessionInfo:
    id: str
    title: str
    updated: datetime
    status: str


def _directory(workspace: Workspace) -> Path:
    root = workspace.session_dir
    return root if workspace.is_default else root / workspace.id


def list_sessions(settings: Settings, workspace: Workspace) -> list[SessionInfo]:
    """Read this workspace's valid logs without taking a writer lock or repairing tails."""
    sessions = []
    for path in _directory(workspace).glob("*.jsonl"):
        try:
            if path.is_symlink() or not path.is_file():
                continue
            with private_open(path, "rb") as stream:
                header = Header.model_validate_json(stream.readline(), strict=True)
            manager = SessionManager(settings, header.id, workspace)
            if manager.path != path:
                continue
            manager.load()
            if manager.state.messages and manager.updated:
                title = " ".join(manager.state.messages[0].content.split())[:80]
                sessions.append(SessionInfo(header.id, title or header.id, manager.updated,
                                            manager.state.status))
        except (OSError, SessionError, ValidationError):
            continue
    return sorted(sessions, key=lambda item: item.updated, reverse=True)


class SessionManager:
    def __init__(self, settings: Settings, session_id: str, workspace: Workspace | None = None,
                 *, on_event: Observer | None = None):
        self.started = deadline.monotonic()
        self._prior = 0.0
        self.settings = settings
        self.id = session_id
        self.workspace = workspace or Workspace(settings)
        self.path = _directory(self.workspace) / f"{fingerprint(session_id)}.jsonl"
        self.on_event = on_event
        self.state = SessionState()
        self.updated: datetime | None = None
        self._last_id = None
        self._writing = False

    def notify(self, update: LiveEvent):
        if self.on_event:
            try:
                self.on_event(update)
            except Exception:
                # A broken terminal must never retry, cancel or change an approved operation.
                self.on_event = None

    @contextmanager
    def writer(self):
        """Serialize planning and execution. Readers can observe committed progress."""
        with storage_lock(self.workspace.storage_root), self._session_lock():
            self._writing = True
            try:
                self.load()
                self._prior = self.state.active_seconds
                if pending := self.state.pending:
                    # No wall-clock estimate can separate a crashed call from restart wait.
                    self._prior = max(self._prior, pending.active_seconds + pending.reserved_seconds)
                try:
                    yield
                except KeyboardInterrupt:
                    # An interrupted append may have left an incomplete final record.
                    try:
                        self.load()
                        if pending := self.state.pending:
                            elapsed_ms = round((self.active_seconds() - pending.active_seconds) * 1000, 3)
                            self.close_interrupted_attempt(recover_mutation=True, elapsed_ms=elapsed_ms)
                    except (OSError, SessionError, ValidationError):
                        # Leave unfinished operations for crash recovery when the log cannot be committed.
                        pass
                    raise
            finally:
                self._writing = False

    @contextmanager
    def _session_lock(self):
        self.workspace.session_dir.mkdir(mode=0o700, exist_ok=True)
        self.path.parent.mkdir(mode=0o700, exist_ok=True)
        with private_open(self.path.with_suffix(".lock"), "a+b") as lock:
            try:
                if os.name == "nt":
                    import msvcrt
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise Stop("Session busy. Inspect the trace or try again later.") from None
            yield

    def load(self):
        self.state = SessionState()
        self.updated = None
        self._last_id = None
        try:
            stream = private_open(self.path, "r+b" if self._writing else "rb")
        except FileNotFoundError:
            return
        seen = set()
        with stream:
            for index, line in enumerate(stream):
                unterminated = not line.endswith(b"\n")
                if unterminated:
                    # Preserve a complete result even if the last newline was lost.
                    try:
                        json.loads(line)
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        if self._writing:
                            stream.truncate(stream.tell() - len(line))
                            os.fsync(stream.fileno())
                        break
                if index == 0:
                    header = Header.model_validate_json(line, strict=True)
                    require(header.id == self.id)
                    require(header.workspace_id == self.workspace.id
                            or (header.workspace_id is None and self.workspace.is_default))
                    if self._writing and os.name == "posix":
                        os.fchmod(stream.fileno(), 0o600)
                else:
                    entry = ENTRY.validate_json(line, strict=True)
                    require(entry.parentId == self._last_id and entry.id not in seen)
                    self.state.apply(entry)
                    self.updated = entry.timestamp
                    seen.add(entry.id)
                    self._last_id = entry.id
                if unterminated and self._writing:
                    stream.seek(0, os.SEEK_END)
                    stream.write(b"\n")
                    stream.flush()
                    os.fsync(stream.fileno())

    def _write(self, record: Header | Entry):
        require(self._writing)
        try:
            data = (record.model_dump_json() + "\n").encode()
            with private_open(self.path, "ab") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        except OSError as exc:
            raise SessionError("Session write failed.") from exc

    def active_seconds(self) -> float:
        return self._prior + (deadline.monotonic() - self.started)

    def remaining(self) -> float:
        seconds = self.settings.total_timeout_seconds - self.active_seconds()
        if seconds <= 0:
            raise Stop("Total investigation time budget exhausted. Create a new plan.")
        return seconds

    def _append(self, kind, **fields):
        entry_id = uuid4().hex
        plan_id = entry_id if fields.get("role") == "user" else self.state.plan_id
        run_id = fields.pop("runId", self.state.run_id)
        try:
            entry = ENTRY.validate_python(dict(
                type=kind, id=entry_id, parentId=self._last_id, timestamp=datetime.now(UTC),
                planId=plan_id, runId=run_id, active_seconds=self.active_seconds(), **fields), strict=True)
        except ValidationError as exc:
            raise SessionError("Invalid session entry.") from exc
        # Validate the transition before committing. A failed write aborts this
        # request and the next writer rebuilds its state from disk.
        self.state.apply(entry)
        self._write(entry)
        self.updated = entry.timestamp
        self._last_id = entry.id

    def begin(self, request: Request):
        self._prior = 0.0
        if not self.path.exists() or self.path.stat().st_size == 0:
            self._write(Header(type="session", version=1, id=self.id, timestamp=datetime.now(UTC),
                               cwd=str(Path.cwd()), workspace_id=self.workspace.id))
        self._append("message", role="user", runId=None, content=request.question,
                     paper_ids=request.paper_ids, mode=request.mode)
        settings = self.settings
        model = settings.gemini_model if settings.provider == "gemini" else settings.ollama_model
        if self.state.model != (settings.provider, model, settings.max_tokens):
            self._append("model_change", provider=settings.provider, model=model,
                         max_tokens=settings.max_tokens)

    def _event(self, kind: str, message: str) -> Event:
        return Event(step=len(self.state.events) + 1, kind=kind, outcome=message,
                     elapsed_ms=round((deadline.monotonic() - self.started) * 1000, 3))

    def propose(self, plan: Plan, signature: str):
        event = self._event("planned", f"{plan.mode} awaits /run.")
        content = f"{plan.mode} · {plan.question}\nAllowed tools: {', '.join(plan.allowed_tools)}"
        self._append("message", role="assistant", content=content, plan=plan,
                     mode=plan.mode, paper_ids=plan.paper_ids, signature=signature, event=event)
        self.notify(LiveEvent("plan_ready", event, plan=plan.model_copy(deep=True)))

    def approve(self):
        message = "Resuming approved plan." if self.state.run_id else "Approved."
        self._append("approval", event=self._event("running", message),
                     runId=self.state.run_id or uuid4().hex,
                     max_tool_attempts=self.settings.max_tool_attempts,
                     max_model_calls=self.settings.max_model_calls, max_retries=self.settings.max_retries)

    def end(self, status: str, message: str, answer: Answer):
        selected, ranked = self.state.selections(status, answer)
        self._append("run_end", event=self._event(status, message), answer=answer,
                     selected=selected, ranked=ranked)
        self.notify(LiveEvent("run_end", self.state.events[-1]))

    def blocked(self, tool: str, message: str, path: str | None = None):
        self._append("blocked", event=Event(step=len(self.state.events) + 1, kind="blocked",
                                            tool=tool, outcome=message, path=path))
        self.notify(LiveEvent("blocked", self.state.events[-1]))

    def start(self, position: int, signature: str, kind: str, tool: str | None, purpose: str,
              path: str | None, reserved_seconds: float) -> Event:
        event = Event(step=len(self.state.events) + 1, kind=kind, tool=tool, outcome="started", path=path)
        self._append("operation_start", event=event, position=position, purpose=purpose,
                     signature=signature, reserved_seconds=reserved_seconds)
        self.notify(LiveEvent("tool_start" if tool else "model_start", event, purpose))
        return event

    def finish(self, event: Event, position: int, result: JsonValue):
        purpose = self.state.pending.purpose
        self._append("operation_end", event=event, position=position, result=result)
        count = len(result) if isinstance(result, list) else None
        self.notify(LiveEvent("tool_end" if event.tool else "model_end", event, purpose, count))

    def mutation_intent(self, intent: MutationIntent):
        self._append("file_mutation", position=self.state.pending.position, intent=intent)

    def close_interrupted_attempt(self, *, recover_mutation=False, elapsed_ms=0.0):
        # Only the session writer may finalize an unfinished attempt.
        pending = self.state.pending
        if pending:
            if recover_mutation and pending.position and pending.event.tool in ("write", "edit"):
                intent = self.state.checkpoints[pending.position - 1].intent
                if intent is not None:
                    try:
                        with self.workspace.lock(intent.result.path):
                            current = self.workspace.snapshot(intent.result.path, writing=True)
                            if digest(current) == intent.result.version:
                                self.finish(pending.event.model_copy(update={"outcome": "ok", "elapsed_ms": elapsed_ms}),
                                            pending.position, intent.result.model_dump(mode="json"))
                                return
                    except (Stop, OSError):
                        # The next authorized call will report the conflict or access error.
                        pass
            event = pending.event.model_copy(update={"outcome": "interrupted", "elapsed_ms": elapsed_ms})
            self.finish(event, pending.position, None)

    def compact(self, summary: str, first_kept: str, source: str):
        self._append("compaction", summary=summary, firstKeptEntryId=first_kept, source=source)

    def reply(self, *, transcript=False) -> Reply:
        state = self.state
        status, answer = state.status, state.answer
        if status == "empty":
            raise Stop("Create a plan first.", "needs_input")
        if status == "running":
            status = "planned"
            answer = Answer(markdown="Execution incomplete. Use /run to continue when idle.")
        elif status == "planning":
            status = "needs_input"
            answer = Answer(markdown="Planning incomplete. Submit the question again.")
        tokens = SessionTokens(input_tokens=state.input_tokens, output_tokens=state.output_tokens,
                               incomplete=state.incomplete_usage,
                               history_tokens=history_tokens(state.summary, state.dialogue))
        return Reply(session_id=self.id, status=status, plan=state.plan, answer=answer,
                     events=state.events, messages=state.messages if transcript else [], tokens=tokens)
