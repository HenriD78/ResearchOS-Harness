"""One synchronous state machine shared by clients and the evaluation runner."""

import sqlite3
from contextlib import closing

from pydantic import TypeAdapter, ValidationError

from researchos.contracts import Answer, Plan, Reply, Request, Route

from .config import Settings
from .context import SkillContext
from .events import Stop
from .execution import Execution
from .providers.base import ModelProvider
from .registry import Registry
from .router import route
from .sessions import Session, fingerprint, initialize, ownership


class Controller:
    def __init__(self, settings: Settings, registry: Registry, provider: ModelProvider):
        self.settings = settings
        self.registry = registry
        self.provider = provider
        self.database = settings.database.resolve()
        initialize(self.database)

    def handle(self, request: Request) -> Reply:
        sid = request.session_id
        try:
            with closing(sqlite3.connect(self.database)) as db:
                session = Session(db, sid)
                if request.action in ("trace", "resume"):
                    session.load()
                    return session.reply()
                with ownership(self.database, sid):
                    if request.action == "plan":
                        selected = session.begin()
                        return self._dispatch(session, request, selected)
                    if request.question or request.mode or request.paper_ids:
                        raise Stop("Use /plan to change the request.", "needs_input")
                    session.load()
                    if session.state in ("planned", "running"):
                        return self._dispatch(session, request, None)
                    return session.reply()
        except Stop as exc:
            return Reply(session_id=sid, status=exc.status, answer=Answer(markdown=str(exc)))
        except (sqlite3.Error, OSError, ValidationError):
            return Reply(session_id=sid, status="error",
                         answer=Answer(markdown="Cannot access saved session data."))

    def _signature(self, plan: Plan) -> str:
        missing = [t for t in plan.allowed_tools if t not in self.registry.tools]
        if plan.mode not in self.registry.skills or missing:
            raise Stop(f"Missing {plan.mode} integration. Required tools: {', '.join(missing)}.")
        try:
            instructions = self.registry.instructions(plan.mode)
        except (OSError, ValueError):
            raise Stop("Missing or unreadable skill instructions.") from None
        return fingerprint({
            "settings": self.settings.model_dump(mode="json", exclude={"database"}),
            "versions": {k: v.version for k, v in self.registry.skills.items()},
            "instructions": instructions, "plan": plan.model_dump(mode="json"),
        })

    def _dispatch(self, session: Session, request: Request, selected: str | None) -> Reply:
        execution = Execution(session, self.settings)
        try:
            if request.action == "plan":
                def classify(prompt: str):
                    return execution.invoke(None, {"prompt": prompt}, TypeAdapter(Route),
                                            lambda: self.provider.generate(prompt, Route), routing=True)

                session.plan = route(request, selected, classify)
                session.signature = self._signature(session.plan)
                session.transition("planned", f"{session.plan.mode} awaits /run.")
            else:
                plan = session.plan
                if session.signature != self._signature(plan):
                    raise Stop("Configuration or skill changed. Create a new plan.")
                resuming = session.state == "running"
                session.transition("running", "Resuming approved plan." if resuming else "Approved.")
                ctx = SkillContext(plan, self.registry, execution, self.provider)
                skill = self.registry.skills[plan.mode]
                answer = ctx.validate(skill.execute(plan.model_copy(deep=True), ctx))
                session.transition("done", "Completed.", answer)
        except Stop as exc:
            session.transition(exc.status, str(exc), Answer(markdown=str(exc)))
        except sqlite3.Error:
            raise
        except Exception:
            # Do not expose plugin exceptions, raw model output or filesystem details.
            session.transition("error", "Skill execution failed.",
                               Answer(markdown="Skill failed or returned an invalid answer."))
        return session.reply()
