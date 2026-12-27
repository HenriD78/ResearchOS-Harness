"""Charge physical attempts once and replay successful logical operations in order."""

import json

from pydantic import TypeAdapter, ValidationError

from researchos.contracts import MissingDependencyError, ToolError

from . import deadline
from .config import Settings
from .events import LiveEvent, Stop, retrieval_info
from .history import CHARS_PER_TOKEN
from .providers.base import ProviderError, finish_reason, usage
from .diagnostics import record
from .sessions import SessionError, SessionManager, fingerprint

CORRECTION = "\nThe previous response failed schema validation. Return valid JSON matching the supplied schema."


class Execution:
    def __init__(self, session: SessionManager, settings: Settings):
        self.session = session
        self.settings = settings
        self.saved = list(session.state.checkpoints)
        self.position = 0
        self.failure = None

    def complete(self):
        self.session.remaining()
        if self.failure:
            raise self.failure
        if self.position < len(self.saved):
            raise Stop("Execution sequence changed. Create a new plan.")

    def invoke(self, name: str | None, inputs: dict, result: TypeAdapter, operation, *, routing=False,
               path: str | None = None, optional=False, check=None):
        if self.failure:
            raise self.failure
        if optional:
            if self.position < len(self.saved):
                # A skipped optional generation leaves no checkpoint before the next tool.
                if self.saved[self.position].event.kind != "model":
                    return None
            else:
                used = sum(event.kind == "model" for event in self.session.state.events)
                if used >= self.settings.max_model_calls or self.session.remaining() <= self.settings.tool_timeout_seconds:
                    return None
        try:
            return self._invoke(name, inputs, result, operation, "routing" if routing else "skill", path,
                                optional=optional, check=check)
        except Stop as exc:
            self.failure = exc
            raise

    def summarize(self, prompt, schema, operation):
        """A failed optional summary consumes budget but permits local fallback."""
        state = self.session.state
        used = sum(event.kind == "model" for event in state.events)
        # Reading can request one correction after its initial draft.
        reserve = 2 if state.plan.mode == "read" else 1
        if state.compaction_attempted or self.settings.max_model_calls - used <= reserve:
            return None
        try:
            return self._invoke(None, {"prompt": prompt}, TypeAdapter(schema), operation, "compaction")
        except Stop:
            self.session.remaining()
            return None

    def _invoke(self, name, inputs, result, operation, purpose, path=None, *, optional=False, check=None):
        self.session.remaining()
        kind = "tool" if name else "model"
        position = 0
        if purpose == "skill":
            self.position += 1
            position = self.position
        signature = fingerprint([name, inputs, result.json_schema()])
        prompt = inputs.get("prompt") if name is None else None
        can_correct = (name is None and purpose != "compaction"
                       and len(prompt) + len(CORRECTION) <= self.settings.context_budget * CHARS_PER_TOKEN)
        correcting = False
        if position and position <= len(self.saved):
            saved = self.saved[position - 1]
            if saved.signature != signature:
                raise Stop("Execution sequence changed. Create a new plan.")
            if saved.result is not None:
                restored = result.validate_json(json.dumps(saved.result), strict=True)
                if check is not None:
                    check(restored)
                self.session.notify(LiveEvent("checkpoint_reused", saved.event))
                return restored
            # A crash can also occur after a failed attempt was committed but
            # before the terminal reply was saved. Never repeat a permanent fault.
            previous = saved.event
            if can_correct and previous.outcome == "invalid_output" and saved.invalid_outputs == 1:
                correcting = True
            elif not (previous.outcome == "interrupted" and not saved.invalid_outputs) and not (
                name and name not in ("write", "edit") and previous.outcome in ("timeout", "transient")
            ):
                if optional:
                    return None
                raise Stop(f"Previous {name or 'model'} attempt failed. Create a new plan.")

        if name and name not in ("write", "edit"):
            for previous in reversed(self.session.state.checkpoints[:position - 1]):
                if name == "read" and previous.event.tool in ("write", "edit") and previous.result is not None:
                    break
                if previous.signature == signature and previous.result is not None:
                    reason = f"Repeated {name} call without progress."
                    self.session.blocked(name, reason, path)
                    raise Stop(reason)

        while True:
            attempts = [e for e in self.session.state.events if e.kind == kind]
            if name:
                retries = sum(e.outcome in ("timeout", "transient", "interrupted") for e in attempts)
                if retries > self.settings.max_retries:
                    raise Stop("Tool retry limit reached.")
                if len(attempts) >= self.settings.max_tool_attempts:
                    raise Stop(f"Tool attempt budget exhausted before {name}.")
            elif len(attempts) >= self.settings.max_model_calls:
                if optional:
                    return None
                raise Stop("Model call budget exhausted.")

            start = deadline.monotonic()
            limit = self.settings.tool_timeout_seconds if name else self.settings.timeout
            reserved = min(limit, self.session.remaining())
            if optional:
                # Leave time for the mandatory citation check after an optional supplement.
                reserved = min(reserved, self.settings.tool_timeout_seconds,
                               self.session.remaining() - self.settings.tool_timeout_seconds)
                if reserved <= 0:
                    if position > len(self.session.state.checkpoints):
                        self.position -= 1
                    return None
            event = self.session.start(position, signature, kind, name, purpose, path, reserved)
            usage.set((None, None))
            finish_reason.set(None)
            retrieval_token = retrieval_info.set(None)
            failure = None
            encoded = None
            try:
                with deadline.until(start + reserved):
                    generated = operation() if name else operation(prompt + CORRECTION if correcting else prompt)
                    value = result.validate_python(generated, strict=True)
                    if check is not None:
                        check(value)
                    if name in (None, "passages"):
                        record("parsed_response" if name is None else "retrieved_passages", value=value)
                    if position:
                        encoded = result.dump_python(value, mode="json")
                    outcome = "ok"
            except (TimeoutError, ToolError) as exc:
                code = "TIMEOUT" if isinstance(exc, TimeoutError) else exc.code
                if code not in {"TIMEOUT", "TRANSIENT", "NOT_FOUND", "NO_TEXT", "INSUFFICIENT"}:
                    code = "FAILED"
                outcome = code.lower()
                status = {"NOT_FOUND": "needs_input", "NO_TEXT": "insufficient",
                          "INSUFFICIENT": "insufficient"}.get(code, "error")
                failure = Stop(f"{name or 'Model'} failed ({code}).", status)
            except MissingDependencyError as exc:
                outcome, failure = "missing_dependency", Stop(str(exc))
            except ProviderError as exc:
                outcome, failure = "provider_error", Stop(str(exc))
            except ValidationError:
                outcome, failure = "invalid_output", Stop(f"Invalid {name or 'model'} response.")
            except SessionError:
                raise
            except Stop as exc:
                outcome, failure = "failed", exc
            except Exception:
                outcome, failure = "failed", Stop(f"{name or 'Model'} failed.")
            finally:
                retrieval = retrieval_info.get()
                retrieval_info.reset(retrieval_token)
            elapsed = deadline.monotonic() - start
            if elapsed >= reserved:
                # A completed replacement must retain its durable receipt, even if fsync ran late.
                failure = Stop(f"{name or 'Model'} failed (TIMEOUT).")
                if name not in ("write", "edit") or outcome != "ok":
                    outcome, encoded = "timeout", None
            tokens_in, tokens_out = usage.get()
            event = event.model_copy(update={
                "outcome": outcome, "elapsed_ms": round(elapsed * 1000, 3),
                "input_tokens": tokens_in if type(tokens_in) is int else None,
                "output_tokens": tokens_out if type(tokens_out) is int else None,
                "finish_reason": finish_reason.get() if not name else None,
                "retrieval": retrieval if name == "passages" else None,
            })
            self.session.finish(event, position, encoded)
            self.session.remaining()
            if (name and name not in ("write", "edit") and outcome in ("timeout", "transient")
                    and retries < self.settings.max_retries):
                self.session.notify(LiveEvent("retry", event))
                continue
            if (outcome == "invalid_output" and can_correct and not correcting
                    and len(attempts) + 1 < self.settings.max_model_calls):
                correcting = True
                continue
            if failure:
                if optional:
                    return None
                raise failure
            return value
