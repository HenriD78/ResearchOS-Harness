"""Run the reading skill through the real controller.

Offline, with a synthetic PDF and scripted model replies:
    python -m examples.reading.demo

Live, with a local PDF and the provider in config.toml:
    python -m examples.reading.demo --pdf paper.pdf --question "How was it evaluated?"
"""

import argparse
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from researchos import read
from researchos.bootstrap import build
from researchos.contracts import MissingDependencyError, Paper, Plugin, Request, ToolError
from researchos.core.config import Settings
from researchos.evidence.pdf import require_pymupdf

PAGES = [
    ["Abstract", "We study a synthetic retriever for demonstration purposes only."],
    ["3 Evaluation", "We measure retrieval accuracy on the test split of DemoQA. "
                     "The method reaches 84% accuracy."],
]


class ScriptedModel:
    """Two fixed replies: a correct quotation, then an invented one."""

    def generate(self, prompt, schema):
        invented = "statistically significant" in prompt.rsplit("Question:", 1)[1]
        quote = "significant at p < 0.01" if invented else "The method reaches 84% accuracy"
        return schema.model_validate({"answered": True, "claims": [{
            "statement": "The method reaches 84% accuracy on the DemoQA test split.",
            "passage_id": "P01-p2-1", "quote": quote}]})


def write_pdf(path: Path, pages: list[list[str]]) -> Path:
    pymupdf = require_pymupdf()

    with pymupdf.open() as document:
        for paragraphs in pages:
            page = document.new_page()
            for i, text in enumerate(paragraphs):
                page.insert_textbox((72, 72 + 90 * i, 520, 150 + 90 * i), text)
        document.save(path)
    return path


def catalog(paper: Paper) -> Plugin:
    """Stand in for Student 2's plugin: a collection with one paper."""
    def lookup(paper_id):
        if paper_id != paper.id:
            raise ToolError("NOT_FOUND")
        return paper

    def unused(plan, ctx):
        raise NotImplementedError

    return Plugin("discover", Path(read.__file__).with_name("SKILL.md"), {"paper": lookup}, unused)


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pdf", type=Path, help="local text PDF, read with the configured model")
    parser.add_argument("--question", action="append", help="repeat to ask follow-up questions")
    args = parser.parse_args()
    if bool(args.pdf) != bool(args.question):
        parser.error("use --pdf and --question together")
    try:
        require_pymupdf()
    except MissingDependencyError as exc:
        parser.error(str(exc))
    sys.stdout.reconfigure(encoding="utf-8")

    with TemporaryDirectory(ignore_cleanup_errors=True) as root:
        settings = Settings.load() if args.pdf else Settings()
        settings = settings.model_copy(update={"session_dir": Path(root) / "sessions"})
        pdf = args.pdf or write_pdf(Path(root) / "synthetic.pdf", PAGES)
        paper = Paper(id="P01", title=pdf.stem, year=2025, abstract="", source_url="", pdf_path=pdf)
        from researchos.evidence.semantic import Retriever

        reader = read.plugin(retriever=Retriever(settings)) if args.pdf else read.plugin()
        harness = build(settings, plugins=[catalog(paper), reader],
                        model=None if args.pdf else ScriptedModel())
        questions = args.question or ["What accuracy does the method reach on the test split?",
                                      "Is the accuracy gain statistically significant?"]
        for i, question in enumerate(questions):
            # Only the first request names the paper. The session remembers it after success.
            harness.handle(Request(session_id="demo", action="plan", mode="read", question=question,
                                   paper_ids=[] if i and not failed else ["P01"]))
            reply = harness.handle(Request(session_id="demo", action="run"))
            failed = reply.status != "done"
            print(f"\n## {question}\n\nstatus: {reply.status}\n\n{reply.answer.markdown}\n")
            for event in reply.events:
                print(json.dumps(event.model_dump(exclude_none=True)))


if __name__ == "__main__":
    main()
