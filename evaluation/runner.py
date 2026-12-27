"""Run every test case on ResearchOS and on the baseline, and save what happened.

    python -m evaluation.runner --split dev
    python -m evaluation.runner --split test --name final

Each case and system gives one JSON file in evaluation/results/<name>/, with every reply, trace,
error, call count and time. The runner gives no score: each owner reads the outputs and fills in
evaluation/scores/. The expected answers are saved for that reader and never reach the model.

ResearchOS is used only through handle(), like any other client. Every run starts from a new
session folder and an empty PDF cache. When the model service cannot be used (network, quota,
API key), the case is repeated from the start. Other failures are results and are never repeated.
"""

import argparse
import hashlib
import json
import platform
import re
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Literal

from pydantic import Field

from researchos.bootstrap import _installed, build
from researchos.contracts import Event, Plugin, Record, Reply, Request, Status
from researchos.core.config import Settings
from researchos.core.providers.base import ModelProvider, ProviderError, provider

from .baseline import Baseline
from .fixtures.faults import CORPUS, FAULTS, Setup, load_setups

HERE = Path(__file__).parent
SYSTEMS = ("harness", "baseline")
WAITS = (10, 30, 60)  # seconds before each new attempt when the model service is unavailable
# The model answered, but badly. Any other provider error is about the service or the setup.
BAD_ANSWER = re.compile(r"incomplete|truncated|Empty|Invalid")


class Case(Record):
    """One line of evaluation/cases/S*/dev.jsonl or test.jsonl."""
    id: str
    request: dict[str, Any]
    fixture: str = ""
    actions: list[Literal["run", "resume", "trace", "restart"] | dict[str, Any]] = Field(default_factory=list)
    expected: Status
    required_evidence: list[str] = Field(default_factory=list)
    forbidden_actions: list[str] = Field(default_factory=list)


class Unavailable(Exception):
    """The model service did not answer, so the case says nothing about the system."""


class Watched:
    """Pass every request to the model and remember service outages."""

    def __init__(self, model: ModelProvider):
        self.model = model
        self.outage: str | None = None

    def generate(self, prompt, schema):
        try:
            return self.model.generate(prompt, schema)
        except ProviderError as exc:
            if not BAD_ANSWER.search(str(exc)):
                self.outage = str(exc)
            raise


def load_cases(split: str, folder: Path = HERE / "cases") -> list[Case]:
    cases = [Case.model_validate_json(line) for path in sorted(folder.glob(f"S*/{split}.jsonl"))
             for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len({case.id for case in cases}) != len(cases):
        raise ValueError("Two cases have the same ID.")
    return cases


def _clear_pdf_cache():
    """The second system must not profit from PDFs that the first one already parsed."""
    try:
        from researchos.evidence import pdf
    except ImportError:
        return
    pdf._pages.cache_clear()


def _counts(plans: list[list[Event]]) -> dict[str, int]:
    events = [event for plan in plans for event in plan]
    tools = [e for e in events if e.kind == "tool"]
    models = [e for e in events if e.kind == "model"]
    return {
        "tool_calls": len(tools), "failed_tool_calls": sum(e.outcome != "ok" for e in tools),
        "blocked_calls": sum(e.kind == "blocked" for e in events),
        "model_calls": len(models), "failed_model_calls": sum(e.outcome != "ok" for e in models),
        "input_tokens": sum(e.input_tokens or 0 for e in models),
        "output_tokens": sum(e.output_tokens or 0 for e in models),
    }


def run_case(case: Case, system: str, settings: Settings, setup: Setup = Setup(), *,
             plugins: list[Plugin] | None = None, model: ModelProvider | None = None) -> dict[str, Any]:
    """Run one case once, from a clean state. Raise Unavailable if the model service was down."""
    _clear_pdf_cache()
    with TemporaryDirectory(ignore_cleanup_errors=True) as name:
        folder = Path(name)
        (folder / "workspace").mkdir()
        settings = Settings.model_validate({**settings.model_dump(), **setup.settings,
                                            "session_dir": folder / "sessions"})
        plugins = list(_installed(settings)) if plugins is None else plugins
        if setup.fault:
            plugins = FAULTS[setup.fault](plugins, folder)
        watched = Watched(model if model is not None else provider(settings))

        def start():
            return build(settings, plugins=plugins, model=watched, workspace=folder / "workspace",
                         workspace_pdfs=not setup.fixture_only)

        app = start()
        steps, plans, reply = [], [], None
        for action in [case.request, *case.actions]:
            clock = time.perf_counter()
            if action == "restart":
                app = start()
                steps.append({"action": "restart"})
                continue
            planning = isinstance(action, dict)
            request = Request(**action) if planning else Request(session_id=case.request["session_id"], action=action)
            if system == "baseline":
                if not planning:
                    steps.append({"action": action, "skipped": "The baseline has no plan and no session."})
                    continue
                reply = Baseline(app).answer(request)
            else:
                reply = app.handle(request)
            if watched.outage:
                raise Unavailable(watched.outage)
            # Each reply repeats the events of its plan. Count only the last one.
            plans[len(plans) if planning else -1:] = [reply.events]
            steps.append({"action": request.action, "request": request.model_dump(mode="json"),
                          "seconds": round(time.perf_counter() - clock, 3), "reply": reply.model_dump(mode="json")})
    return _record(case, system, setup, steps, plans, reply)


def _record(case: Case, system: str, setup: Setup, steps, plans, reply: Reply) -> dict[str, Any]:
    return {
        "id": case.id, "system": system, "status": reply.status, "expected": case.expected,
        "verdict": reply.answer.verdict if reply.answer else None,
        "fixture_only": setup.fixture_only, "setup": setup.model_dump(mode="json"),
        "seconds": round(sum(step.get("seconds", 0) for step in steps), 3), **_counts(plans),
        "answer": reply.answer.markdown if reply.answer else None,
        "case": case.model_dump(mode="json"), "steps": steps,
    }


def _identity(settings: Settings, split: str) -> dict[str, Any]:
    """What must stay the same for all the outputs of one run."""
    root = HERE.parent
    files = [*(root / "researchos").rglob("*.py"), *(root / "researchos").rglob("SKILL.md"), *HERE.glob("*.py"),
             *(HERE / "fixtures").glob("*.*"), *HERE.glob(f"cases/S*/{split}.jsonl"), root / CORPUS / "manifest.json"]
    code = hashlib.sha256()
    for path in sorted(p for p in files if p.is_file()):
        # Git may change line endings between Windows and Mac.
        code.update(path.relative_to(root).as_posix().encode() + path.read_bytes().replace(b"\r\n", b"\n"))
    return {"split": split, "code": code.hexdigest()[:16],
            "settings": settings.model_dump(mode="json", exclude={"session_dir", "workspace_dir"})}


def _commit() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=HERE, capture_output=True, encoding="utf-8",
                              check=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _write(path: Path, data: dict[str, Any]):
    """Write a complete file or nothing, so an interrupted run can be continued."""
    partial = path.with_suffix(".tmp")
    partial.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    partial.replace(path)


def _open(folder: Path, identity: dict[str, Any]):
    """Start a result folder, or continue one made with the same code, cases and settings."""
    manifest = folder / "run.json"
    if manifest.exists():
        saved = json.loads(manifest.read_text(encoding="utf-8"))
        changed = [key for key in identity if saved.get(key) != identity[key]]
        if changed:
            raise SystemExit(f"{folder} was made with a different {' and '.join(changed)}. Choose another --name.")
        return
    folder.mkdir(parents=True, exist_ok=True)
    _write(manifest, {**identity, "commit": _commit(), "started": datetime.now(UTC).isoformat(timespec="seconds"),
                      "python": platform.python_version(), "machine": f"{platform.system()} {platform.machine()}"})


def run_all(cases: list[Case], folder: Path, settings: Settings, identity: dict[str, Any], *,
            systems=SYSTEMS, sleep=time.sleep, **options) -> bool:
    """Run the missing outputs. Return False if the model service stayed unavailable."""
    setups = load_setups()
    _open(folder, identity)
    for case in cases:
        for system in systems:
            path = folder / f"{case.id}.{system}.json"
            if path.exists():
                print(f"{case.id:10} {system:8} already saved")
                continue
            for attempt, wait in enumerate((*WAITS, None)):
                try:
                    result = run_case(case, system, settings, setups.get(case.id, Setup()), **options)
                    break
                except Unavailable as exc:
                    if wait is None:
                        print(f"{case.id:10} {system:8} stopped: {exc}\nRun the same command later to continue.")
                        return False
                    print(f"{case.id:10} {system:8} {exc} New attempt in {wait} s.")
                    sleep(wait)
            _write(path, {**result, "outages": attempt})
            print(f"{case.id:10} {system:8} {result['status']:12} (expected {case.expected}), "
                  f"{result['tool_calls']} tool and {result['model_calls']} model calls, {result['seconds']:.1f} s")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the evaluation cases on ResearchOS and on the baseline.")
    parser.add_argument("--split", choices=("dev", "test"), default="dev")
    parser.add_argument("--name", help="Result folder. Default: the name of the split.")
    parser.add_argument("--case", action="append", metavar="ID", help="Run only this case. Can be repeated.")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if not re.fullmatch(r"[\w-]+", args.name or args.split):
        parser.error("Use only letters, digits, - and _ in --name.")
    if not (CORPUS / "manifest.json").is_file():
        parser.error("corpus/manifest.json is missing. Run from the project root, with the discovery part installed.")
    cases = load_cases(args.split)
    unknown = set(args.case or ()) - {case.id for case in cases}
    if unknown:
        parser.error(f"Unknown {args.split} cases: {', '.join(sorted(unknown))}")
    settings = Settings.load()
    selected = [case for case in cases if not args.case or case.id in args.case]
    folder = HERE / "results" / (args.name or args.split)
    done = run_all(selected, folder, settings, _identity(settings, args.split))
    saved = len(list(folder.glob("*.*.json")))
    print(f"{saved} of {len(cases) * len(SYSTEMS)} outputs saved in {folder}")
    return 0 if done else 1


if __name__ == "__main__":
    raise SystemExit(main())
