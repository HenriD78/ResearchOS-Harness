"""One synchronous state machine shared by clients and the evaluation runner."""

from pydantic import TypeAdapter, ValidationError

from researchos.contracts import Answer, Identifier, Plan, Reply, Request, Route

from .catalog import checked_pdf_name
from .config import Settings
from .context import SkillContext
from .events import Observer, Stop
from .execution import Execution
from .history import CHARS_PER_TOKEN
from .providers.base import ModelProvider
from .registry import PERMISSIONS, Registry
from .router import route
from .sessions import SessionError, SessionInfo, SessionManager, fingerprint, list_sessions


class Controller:
    def __init__(self, settings: Settings, registry: Registry, provider: ModelProvider):
        self.settings = settings
        self.registry = registry
        self.provider = provider

    def list_sessions(self) -> list[SessionInfo]:
        return list_sessions(self.settings, self.registry.workspace)

    def handle(self, request: Request, *, on_event: Observer | None = None) -> Reply:
        try:
            request = Request.model_validate(request, strict=True)
        except ValidationError:
            sid = TypeAdapter(Identifier).validate_python(getattr(request, "session_id", None), strict=True)
            return Reply(session_id=sid, status="error", answer=Answer(markdown="Invalid request."))
        sid = request.session_id
        try:
            session = SessionManager(self.settings, sid, self.registry.workspace, on_event=on_event)
            if request.action in ("trace", "resume"):
                session.load()
                return session.reply(transcript=request.action == "resume")
            with session.writer():
                if request.action == "plan":
                    session.close_interrupted_attempt()
                    session.begin(request)
                    return self._dispatch(session, request)
                if request.question or request.mode or request.paper_ids:
                    raise Stop("Use /plan to change the request.", "needs_input")
                if request.action == "run" and session.state.status in ("planned", "running"):
                    return self._dispatch(session, request)
                return session.reply()
        except Stop as exc:
            return Reply(session_id=sid, status=exc.status, answer=Answer(markdown=str(exc)))
        except (SessionError, OSError, ValidationError):
            return Reply(session_id=sid, status="error",
                         answer=Answer(markdown="Cannot access saved session data."))

    def _signature(self, plan: Plan) -> str:
        if plan.allowed_tools != list(PERMISSIONS[plan.mode]):
            raise Stop("Tool permissions changed. Create a new plan.")
        missing = [t for t in plan.allowed_tools if t not in self.registry.tools]
        if plan.mode not in self.registry.skills or missing:
            raise Stop(f"Missing {plan.mode} integration. Required tools: {', '.join(missing)}.")
        try:
            instructions = self.registry.instructions(plan.mode)
        except (OSError, ValueError):
            raise Stop("Missing or unreadable skill instructions.") from None
        return fingerprint({
            "settings": self.settings.model_dump(mode="json", exclude={"session_dir"}),
            "workspace": self.registry.workspace.id,
            "versions": {k: v.version for k, v in self.registry.skills.items()},
            "instructions": instructions, "plan": plan.model_dump(mode="json"),
        })

    def _dispatch(self, session: SessionManager, request: Request) -> Reply:
        state = session.state
        try:
            if request.action == "plan":
                execution = Execution(session, self.settings)
                def classify(prompt: str):
                    if len(prompt) > self.settings.context_budget * CHARS_PER_TOKEN:
                        raise Stop("Please shorten the question to fit the context budget.", "needs_input")
                    return execution.invoke(None, {"prompt": prompt}, TypeAdapter(Route),
                                            lambda text: self.provider.generate(text, Route), routing=True)

                plan = route(request, state.selected, classify, ranked=state.ranked)
                signature = self._signature(plan)
                session.remaining()
                session.propose(plan, signature)
            else:
                plan = state.plan
                if state.signature != self._signature(plan):
                    raise Stop("Configuration or skill changed. Create a new plan.")
                session.close_interrupted_attempt(recover_mutation=True)
                for paper_id in plan.paper_ids:
                    checked_pdf_name(self.registry.workspace, paper_id)
                execution = Execution(session, self.settings)
                session.remaining()
                session.approve()
                session.remaining()
                ctx = SkillContext(plan, self.registry, execution, self.provider)
                skill = self.registry.skills[plan.mode]
                answer = ctx.validate(skill.execute(plan.model_copy(deep=True), ctx))
                for paper_id in plan.paper_ids:
                    checked_pdf_name(self.registry.workspace, paper_id)
                session.remaining()
                if answer.verdict == "insufficient":
                    session.end("insufficient", "Insufficient paper evidence.", answer)
                else:
                    session.end("done", "Completed.", answer)
        except Stop as exc:
            session.close_interrupted_attempt()
            session.end(exc.status, str(exc), Answer(markdown=str(exc)))
        except SessionError:
            raise
        except Exception:
            # Do not expose plugin exceptions, raw model output or filesystem details.
            session.end("error", "Skill execution failed.",
                        Answer(markdown="Skill failed or returned an invalid answer."))
        return session.reply()
