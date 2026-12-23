"""Charge physical attempts once and replay successful logical operations in order."""

from time import perf_counter

from pydantic import TypeAdapter, ValidationError

from researchos.contracts import MissingDependencyError, ToolError

from .config import Settings
from .events import Stop
from .providers.base import ProviderError, usage
from .sessions import Session, fingerprint


class Execution:
    def __init__(self, session: Session, settings: Settings):
        self.session = session
        self.settings = settings
        self.saved = session.checkpoints()
        self.position = 0
        self.failure = None

    def complete(self):
        if self.failure:
            raise self.failure
        if self.position < len(self.saved):
            raise Stop("Execution sequence changed. Create a new plan.")

    def invoke(self, name: str | None, inputs: dict, result: TypeAdapter, operation, *, routing=False):
        if self.failure:
            raise self.failure
        try:
            return self._invoke(name, inputs, result, operation, routing)
        except Stop as exc:
            self.failure = exc
            raise

    def _invoke(self, name, inputs, result, operation, routing):
        kind = "tool" if name else "model"
        if not routing:
            self.position += 1
        signature = fingerprint([name, inputs, result.json_schema()])
        if self.position and self.position <= len(self.saved):
            saved = self.saved[self.position - 1]
            if saved["signature"] != signature:
                raise Stop("Execution sequence changed. Create a new plan.")
            if saved["result"] is not None:
                return result.validate_json(saved["result"], strict=True)
            # A crash can also occur after a failed attempt was committed but
            # before the terminal reply was saved. Never repeat a permanent fault.
            previous = next(e for e in reversed(self.session.events) if e.kind == kind)
            if previous.outcome != "started" and not (
                name and previous.outcome in ("timeout", "transient")
            ):
                raise Stop(f"Previous {name or 'model'} attempt failed. Create a new plan.")

        while True:
            attempts = [e for e in self.session.events if e.kind == kind]
            if name:
                retries = sum(e.outcome in ("timeout", "transient", "started") for e in attempts)
                if retries > self.settings.max_retries:
                    raise Stop("Tool retry limit reached.")
                if len(attempts) >= self.settings.max_tool_attempts:
                    raise Stop(f"Tool attempt budget exhausted before {name}.")
            elif len(attempts) >= self.settings.max_model_calls:
                raise Stop("Model call budget exhausted.")

            event = self.session.start(self.position, signature, kind, name)
            start = perf_counter()
            usage.set((None, None))
            retry = False
            failure = None
            encoded = None
            try:
                value = result.validate_python(operation(), strict=True)
                encoded = result.dump_json(value).decode()
                outcome = "ok"
            except (TimeoutError, ToolError) as exc:
                code = "TIMEOUT" if isinstance(exc, TimeoutError) else exc.code
                if code not in {"TIMEOUT", "TRANSIENT", "NOT_FOUND", "NO_TEXT", "INSUFFICIENT"}:
                    code = "FAILED"
                outcome = code.lower()
                retry = bool(name and code in ("TIMEOUT", "TRANSIENT")
                             and retries < self.settings.max_retries)
                status = {"NOT_FOUND": "needs_input", "NO_TEXT": "insufficient",
                          "INSUFFICIENT": "insufficient"}.get(code, "error")
                failure = Stop(f"{name or 'Model'} failed ({code}).", status)
            except MissingDependencyError as exc:
                outcome, failure = "missing_dependency", Stop(str(exc))
            except ProviderError as exc:
                outcome, failure = "provider_error", Stop(str(exc))
            except ValidationError:
                outcome, failure = "invalid_output", Stop(f"Invalid {name or 'model'} response.")
            except Exception:
                outcome, failure = "failed", Stop(f"{name or 'Model'} failed.")
            tokens_in, tokens_out = usage.get()
            event = event.model_copy(update={
                "outcome": outcome, "elapsed_ms": round((perf_counter() - start) * 1000, 3),
                "input_tokens": tokens_in if type(tokens_in) is int else None,
                "output_tokens": tokens_out if type(tokens_out) is int else None,
            })
            self.session.finish(event, self.position, encoded)
            if retry:
                continue
            if failure:
                raise failure
            return value
