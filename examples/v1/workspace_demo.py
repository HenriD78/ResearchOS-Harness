"""Offline demo of shared research files and independent workspace histories."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from researchos.bootstrap import build
from researchos.contracts import Request
from researchos.core.config import Settings

from .fixtures import plugins


def run(settings, folder, sid, mode, ids, question, update):
    items = plugins()
    for index, plugin in enumerate(items):
        if plugin.name == mode:
            original = plugin.execute

            def execute(plan, ctx):
                answer = original(plan, ctx)
                update(ctx, answer)
                return answer

            items[index] = replace(plugin, execute=execute)
            break

    controller = build(settings, workspace=folder, plugins=items, model=Mock())
    plan = controller.handle(Request(session_id=sid, action="plan", mode=mode,
                                     paper_ids=ids, question=question))
    assert plan.status == "planned"
    reply = controller.handle(Request(session_id=sid, action="run"))
    assert reply.status == "done", reply.answer
    return controller, reply


def main():
    with TemporaryDirectory() as root:
        root = Path(root)
        settings = Settings(session_dir=root / "sessions")
        first, second = root / "retrieval", root / "other-project"
        first.mkdir()
        second.mkdir()

        def save(ctx, answer):
            ctx.call("write", path="notes/discovery.md",
                     content=answer.markdown + "\nStatus: Pending\n")

        def review(ctx, answer):
            notes = ctx.call("read", path="notes/discovery.md")
            ctx.call("edit", path=notes.path, old_text="Status: Pending",
                     new_text="Status: Reviewed")

        def compare(ctx, answer):
            ctx.call("write", path="reports/comparison.md", content=answer.markdown)

        discovery, saved = run(settings, first, "discovery", "discover", [], "Find papers", save)
        reading, _ = run(settings, first, "reading", "read", ["P01"], "Explain evaluation", review)
        run(settings, first, "compare", "compare", ["P01", "P02"], "Compare accuracy", compare)
        other, _ = run(settings, second, "discovery", "discover", [], "Find papers in other project", save)

        assert discovery.handle(Request(session_id="discovery", action="run")) == saved
        assert (first / "notes/discovery.md").read_text(encoding="utf-8").endswith("Status: Reviewed\n")
        assert (second / "notes/discovery.md").read_text(encoding="utf-8").endswith("Status: Pending\n")
        assert (first / "reports/comparison.md").is_file()
        assert len(reading.handle(Request(session_id="reading", action="resume")).messages) == 4
        assert discovery.handle(Request(session_id="discovery", action="resume")).messages != (
            other.handle(Request(session_id="discovery", action="resume")).messages)
        print("Shared discovery notes reviewed by a second conversation.")
        print("Comparison report created in the same workspace.")
        print("Second workspace has independent files and conversation history.")
        print("Completed discovery replay left the reviewed notes intact.")


if __name__ == "__main__":
    main()
