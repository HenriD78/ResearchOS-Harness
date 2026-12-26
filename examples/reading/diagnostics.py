"""Run a local PDF through the configured provider and inspect the pipeline."""

import argparse
import json
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import BaseModel

from researchos.bootstrap import build
from researchos.contracts import Request
from researchos.core.catalog import pdf_id
from researchos.core.config import Settings
from researchos.core.diagnostics import capture


def encode(value):
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    raise TypeError(type(value).__name__)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("question")
    parser.add_argument("--provider", choices=["ollama", "gemini"])
    parser.add_argument("--max-tokens", type=int)
    parser.add_argument("--stream", action="store_true", help="Use the same streaming provider path as the CLI")
    parser.add_argument("--inspect", action="store_true", help="Display private prompts, excerpts and responses locally")
    args = parser.parse_args()
    pdf = args.pdf.resolve(strict=True)
    settings = Settings.load()
    if args.provider:
        settings = settings.model_copy(update={"provider": args.provider})
    if args.max_tokens:
        settings = Settings.model_validate(settings.model_dump() | {"max_tokens": args.max_tokens})
    with TemporaryDirectory() as temporary, (capture() if args.inspect else nullcontext([])) as entries:
        settings = settings.model_copy(update={"session_dir": Path(temporary)})
        controller = build(settings, workspace=pdf.parent)
        selected = pdf_id(controller.registry.workspace, pdf.name)
        plan = controller.handle(Request(session_id="diagnostics", action="plan", mode="read",
                                         paper_ids=[selected], question=args.question))
        observer = (lambda event: None) if args.stream else None
        reply = controller.handle(Request(session_id="diagnostics", action="run"),
                                  on_event=observer) if plan.status == "planned" else plan
        model = settings.gemini_model if settings.provider == "gemini" else settings.ollama_model
        print(f"Provider: {settings.provider} · model: {model} · status: {reply.status}\n")
        if reply.answer:
            print(reply.answer.markdown)
        print("\nExecution trace:")
        for event in reply.events:
            print(event.model_dump_json(exclude_none=True))
        if args.inspect:
            print("\nPrivate diagnostics:")
            print(json.dumps(entries, default=encode, ensure_ascii=False, indent=2))
        return int(reply.status == "error")


if __name__ == "__main__":
    raise SystemExit(main())
