"""Compare raw generation, legacy reading, and three enhanced retrieval variants."""

import argparse
import json
import os
import subprocess
import sys
from contextlib import nullcontext
from datetime import datetime
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from time import perf_counter

from researchos import read
from researchos.bootstrap import build
from researchos.contracts import Plugin, Request
from researchos.core import deadline
from researchos.core.catalog import pdf_id
from researchos.core.config import Settings
from researchos.core.diagnostics import capture
from researchos.core.providers.gemini import Gemini
from researchos.core.providers.ollama import Ollama
from researchos.evidence import check_refs
from researchos.evidence.pdf import load
from researchos.evidence.semantic import Retriever
from researchos.read.skill import _source_id
from .diagnostics import encode


def raw(settings, prompt):
    with deadline.until(deadline.monotonic() + settings.timeout):
        if settings.provider == "gemini":
            config = {"max_output_tokens": settings.max_tokens}
            if settings.gemini_thinking_level:
                config["thinking_config"] = {"thinking_level": settings.gemini_thinking_level,
                                             "include_thoughts": False}
            with Gemini(settings)._client() as client:
                response = client.models.generate_content(model=settings.gemini_model, contents=prompt, config=config)
            usage = response.usage_metadata
            reason = response.candidates[0].finish_reason if response.candidates else None
            return {"answer": response.text, "input_tokens": usage.prompt_token_count if usage else None,
                    "output_tokens": usage.candidates_token_count if usage else None,
                    "finish_reason": getattr(reason, "value", reason)}
        client = Ollama(settings)
        client._check()
        body = client._request("/api/chat", {"model": settings.ollama_model, "stream": False, "think": False,
            "messages": [{"role": "user", "content": prompt}], "options": {
                "temperature": settings.ollama_temperature, "num_predict": settings.max_tokens,
                "num_ctx": settings.ollama_num_ctx}})
        return {"answer": body["message"]["content"], "input_tokens": body.get("prompt_eval_count"),
                "output_tokens": body.get("eval_count"), "finish_reason": body.get("done_reason")}


def legacy(revision, folder):
    for name in ("SKILL.md", "skill.py"):
        data = subprocess.check_output(["git", "show", f"{revision}:researchos/read/{name}"])
        (folder / name).write_bytes(data)
    spec = spec_from_file_location("legacy_reading", folder / "skill.py")
    module = module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module, folder / "SKILL.md"


def run_read(settings, pdf, question, plugin, inspect=False):
    controller = build(settings, plugins=[plugin], workspace=pdf.parent, workspace_pdfs=True)
    selected = pdf_id(controller.registry.workspace, pdf.name)
    plan = controller.handle(Request(session_id="ablation", action="plan", mode="read", question=question,
                                     paper_ids=[selected]))
    with (capture() if inspect else nullcontext([])) as entries:
        reply = controller.handle(Request(session_id="ablation", action="run")) if plan.status == "planned" else plan
    result = {"status": reply.status, "answer": reply.answer.markdown if reply.answer else None,
            "refs": [r.model_dump(mode="json") for r in reply.answer.refs] if reply.answer else [],
            "events": [event.model_dump(mode="json", exclude_none=True) for event in reply.events]}
    if inspect:
        result["diagnostics"] = entries
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("question")
    parser.add_argument("--legacy-revision", required=True, help="Git revision before the tutor redesign")
    parser.add_argument("--manual", nargs="+", required=True, help="Up to six manually selected short passage IDs")
    parser.add_argument("--variants", nargs="+", choices=list("ABCDEF"), default=list("ABCDEF"))
    parser.add_argument("--inspect", action="store_true", help="Save private prompts and model responses in the experiment output")
    args = parser.parse_args()
    if len(args.manual) > 6 or len(set(args.manual)) != len(args.manual):
        parser.error("Select one to six distinct passage IDs.")
    pdf = args.pdf.resolve(strict=True)
    settings = Settings.load()
    results = {}
    folder = Path(".researchos/experiments")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"reading-ablation-{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}.json"
    report = {"settings": settings.model_dump(mode="json"), "question": args.question,
              "legacy_revision": args.legacy_revision, "manual_passages": args.manual, "results": results}
    with TemporaryDirectory() as temporary:
        root = Path(temporary)
        old, instructions = legacy(args.legacy_revision, root)
        for variant in args.variants:
            config = settings.model_copy(update={"session_dir": root / variant})
            retriever = Retriever(config)

            def single(paper, query, k=4, queries=None):
                return retriever(paper, query, k=4)

            def manual(paper, query, k=4, queries=None):
                found = {_source_id(p): p for p in load(paper)}
                return [found[key] for key in args.manual]

            start = perf_counter()
            try:
                if variant in "AB":
                    prompt = args.question if variant == "A" else instructions.read_text(encoding="utf-8") + "\nQuestion: " + args.question
                    result = raw(config, prompt)
                else:
                    if variant == "C":
                        plugin = Plugin("read", instructions, {"passages": single, "check_refs": check_refs}, old.execute)
                    else:
                        plugin = read.plugin(retriever={"D": single, "E": manual, "F": retriever}[variant])
                    result = run_read(config, pdf, args.question, plugin, inspect=args.inspect)
            except Exception as exc:
                result = {"status": "error", "error": type(exc).__name__}
            result["elapsed_seconds"] = round(perf_counter() - start, 3)
            results[variant] = result
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder, delete=False) as stream:
                json.dump(report, stream, default=encode, ensure_ascii=False, indent=2)
                temporary_output = stream.name
            os.replace(temporary_output, path)
            print(f"{variant} · {result.get('status', result.get('finish_reason'))} · {result['elapsed_seconds']} s", flush=True)
    print(f"Private experimental outputs: {path}")


if __name__ == "__main__":
    main()
