import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event
from unittest.mock import Mock

import pytest

from examples.v1.fixtures import plugins
from researchos.bootstrap import build
from researchos.contracts import Answer, Request
from researchos.core.config import Settings
from researchos.core.registry import PERMISSIONS, SHARED_TOOLS
from researchos.core.sessions import SessionManager
from researchos.core.workspace import Workspace


def request(sid, action="plan", question="/research files"):
    return Request(session_id=sid, action=action, question=question if action == "plan" else "")


def app(settings, folder, execute, **kwargs):
    items = plugins()
    items[0] = replace(items[0], execute=execute)
    return build(settings, workspace=folder, plugins=items, model=Mock(), **kwargs)


def run(controller, sid="s1"):
    assert controller.handle(request(sid)).status == "planned"
    return controller.handle(request(sid, "run"))


@pytest.fixture
def folders(tmp_path):
    left, right = tmp_path / "left", tmp_path / "right"
    left.mkdir()
    right.mkdir()
    return Settings(session_dir=tmp_path / "sessions"), left, right


def test_registration_plans_and_shared_conversations(folders):
    settings, left, right = folders
    assert set(build(settings, workspace=left, plugins=[]).registry.tools) == set(SHARED_TOOLS)

    def save(plan, ctx):
        result = ctx.call("write", path="notes/review.md", content="Status: Pending")
        assert result.operation == "created"
        return Answer(markdown=result.path)

    ctl = app(settings, left, save)
    for mode, ids in [("discover", []), ("read", ["P01"]), ("compare", ["P01", "P02"])]:
        plan = ctl.handle(Request(session_id=mode, action="plan", mode=mode,
                                  question="Research", paper_ids=ids))
        assert plan.status == "planned"
        assert plan.plan.allowed_tools == list(PERMISSIONS[mode])
    assert not list(left.iterdir())
    first = run(ctl)
    assert first.status == "done"
    assert (left / "notes/review.md").read_text(encoding="utf-8") == "Status: Pending"

    def update(plan, ctx):
        note = ctx.call("read", path="notes/review.md")
        assert note.content == "Status: Pending"
        result = ctx.call("edit", path=note.path, old_text="Pending", new_text="Reviewed")
        return Answer(markdown=result.path)

    ctl = app(settings, left, update)
    second = run(ctl, "s2")
    assert second.status == "done"
    assert (left / "notes/review.md").read_text(encoding="utf-8") == "Status: Reviewed"
    assert ctl.handle(request("s1", "run")) == first
    assert len(ctl.handle(request("s2", "resume")).messages) == 4
    other = app(settings, right, save)
    assert other.handle(request("s1", "resume")).status == "needs_input"
    assert run(other).status == "done"
    assert (right / "notes/review.md").read_text(encoding="utf-8") == "Status: Pending"
    assert (left / "notes/review.md").read_text(encoding="utf-8") == "Status: Reviewed"
    assert all(e.path == "notes/review.md" for e in second.events if e.kind == "tool")
    assert "Status: Pending" not in second.model_dump_json()
    assert len(list(settings.session_dir.glob("*/*.jsonl"))) == 6


@pytest.mark.parametrize("name,args", [
    ("read", {"path": "../right/secret.md"}),
    ("write", {"path": "/tmp/researchos.txt", "content": "x"}),
    ("write", {"path": "C:\\Users\\notes.txt", "content": "x"}),
    ("read", {"path": ".env"}),
    ("edit", {"path": "SKILL.md", "old_text": "x", "new_text": "y"}),
    ("write", {"path": "source.py", "content": "x"}),
    ("write", {"path": "paper.pdf", "content": "x"}),
    ("read", {"path": "escape/secret.md"}),
    ("read", {"path": "linked.md"}),
])
def test_file_boundary(folders, name, args, symlink):
    settings, left, right = folders
    (right / "secret.md").write_text("private", encoding="utf-8")
    if args["path"] == "escape/secret.md":
        symlink(left / "escape", right)
    elif args["path"] == "linked.md":
        symlink(left / "linked.md", right / "secret.md")
    ctl = app(settings, left, lambda p, c: c.call(name, **args))
    reply = run(ctl)
    assert reply.status == "error"
    assert any(e.kind == "blocked" for e in reply.events)
    assert not any(e.kind == "tool" for e in reply.events)
    assert (right / "secret.md").read_text(encoding="utf-8") == "private"


def test_read_ranges_and_overwrite(folders):
    settings, left, _ = folders
    (left / "notes.csv").write_bytes(b"a,b\r\n1,2\r\n3,4\r\n")
    (left / "large.md").write_text("é" * 40000, encoding="utf-8")
    (left / "data.json").write_text('{"value":3}', encoding="utf-8")

    def execute(plan, ctx):
        assert ctx.call("read", path="notes.csv", start_line=2, end_line=2).content == "1,2\r\n"
        assert ctx.call("read", path="data.json").content == '{"value":3}'
        first = ctx.call("read", path="large.md")
        assert first.truncated and len(first.content.encode()) == 65536
        last = ctx.call("read", path="large.md", offset=first.next_offset)
        assert not last.truncated and first.content + last.content == "é" * 40000
        ctx.call("edit", path="notes.csv", old_text="1,2", new_text="5,6")
        assert ctx.call("write", path="data.json", content="{}", overwrite=True).operation == "overwritten"
        return Answer(markdown="Updated")

    assert run(app(settings, left, execute)).status == "done"
    assert (left / "notes.csv").read_bytes() == b"a,b\r\n5,6\r\n3,4\r\n"
    assert (left / "data.json").read_text(encoding="utf-8") == "{}"


@pytest.mark.parametrize("name,args", [
    ("write", {"content": "new"}),
    ("edit", {"old_text": "absent", "new_text": "new"}),
    ("edit", {"old_text": "repeat", "new_text": "new"}),
])
def test_rejected_mutation_preserves_file(folders, name, args):
    settings, left, _ = folders
    path = left / "note.md"
    path.write_text("repeat repeat", encoding="utf-8")
    ctl = app(settings, left, lambda p, c: c.call(name, path=path.name, **args))
    assert run(ctl).status == "needs_input"
    assert path.read_text(encoding="utf-8") == "repeat repeat"


@pytest.mark.parametrize("committed,conflict", [(True, False), (False, False), (False, True)])
def test_interrupted_edit(folders, monkeypatch, committed, conflict):
    settings, left, _ = folders
    if committed:
        # A committed effect can be recovered even when no attempts remain.
        settings = settings.model_copy(update={"max_tool_attempts": 1})
    path = left / "note.md"
    path.write_text("old", encoding="utf-8")
    # The replacement still contains the original passage, so a duplicate edit is observable.
    def execute(plan, ctx):
        ctx.call("edit", path="note.md", old_text="old", new_text="old extra")
        return Answer(markdown="Updated")

    ctl = app(settings, left, execute)
    assert ctl.handle(request("s1")).status == "planned"
    original = Workspace.commit

    def interrupt(workspace, *args):
        if committed:
            original(workspace, *args)
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(Workspace, "commit", interrupt)
        with pytest.raises(KeyboardInterrupt):
            ctl.handle(request("s1", "run"))
    if conflict:
        path.write_text("someone else's change", encoding="utf-8")
    ctl = app(settings, left, execute)
    result = ctl.handle(request("s1", "run"))
    assert result.status == ("error" if conflict else "done")
    assert path.read_text(encoding="utf-8") == ("someone else's change" if conflict else "old extra")
    assert ctl.handle(request("s1", "run")) == result
    log, = settings.session_dir.glob("*/*.jsonl")
    records = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert len([e for e in records if e["type"] == "file_mutation"]) == 1
    assert [e.outcome for e in result.events if e.kind == "tool"] == (
        ["ok"] if committed else ["interrupted", "failed" if conflict else "ok"])


def test_version_conflict_between_conversations(folders):
    settings, left, _ = folders
    path = left / "note.md"
    path.write_text("old", encoding="utf-8")
    read, proceed = Event(), Event()

    def delayed(plan, ctx):
        ctx.call("read", path="note.md")
        read.set()
        assert proceed.wait(5)
        ctx.call("edit", path="note.md", old_text="old", new_text="late")
        return Answer(markdown="Updated")

    def immediate(plan, ctx):
        ctx.call("edit", path="note.md", old_text="old", new_text="old first")
        return Answer(markdown="Updated")

    with ThreadPoolExecutor() as pool:
        future = pool.submit(run, app(settings, left, delayed), "s1")
        try:
            assert read.wait(5)
            assert run(app(settings, left, immediate), "s2").status == "done"
        finally:
            proceed.set()
        reply = future.result()
    assert reply.status == "error" and "changed since" in reply.answer.markdown
    assert path.read_text(encoding="utf-8") == "old first"


def test_pdf_page(folders):
    pytest.importorskip("pymupdf")
    from examples.reading.demo import write_pdf
    settings, left, _ = folders
    write_pdf(left / "paper.pdf", [["First page"], ["Second page"]])

    def execute(plan, ctx):
        first = ctx.call("read", path="paper.pdf", page=1)
        second = ctx.call("read", path="paper.pdf", page=first.next_page)
        assert "Second page" in second.content and second.page == 2
        assert first.version == second.version
        return Answer(markdown="Read both pages")

    assert run(app(settings, left, execute)).status == "done"


def test_config_precedence_and_stable_workspace(folders):
    settings, left, right = folders
    configured = settings.model_copy(update={"workspace_dir": left})
    assert build(configured, plugins=[]).registry.workspace.root == left.resolve()
    assert build(configured, plugins=[], workspace=right).registry.workspace.root == right.resolve()
    with pytest.raises(ValueError):
        build(settings, workspace=left / "missing", plugins=[])


def test_budget_blocks_file_mutation(folders):
    settings, left, _ = folders
    settings = settings.model_copy(update={"max_tool_attempts": 0})
    ctl = app(settings, left, lambda p, c: c.call("write", path="note.md", content="new"))
    result = run(ctl)
    assert result.status == "error" and "budget" in result.answer.markdown
    assert not list(left.iterdir())


def test_old_default_conversation_and_pending_permission_change(tmp_path):
    settings = Settings(session_dir=tmp_path)
    ctl = build(settings, plugins=plugins(), model=Mock())
    completed = run(ctl, "done")
    assert ctl.handle(request("pending")).status == "planned"
    # A previous release wrote root-level session files without workspace identity.
    for path in tmp_path.glob("*.jsonl"):
        entries = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        entries[0].pop("workspace_id")
        for entry in entries:
            if entry.get("plan"):
                entry["plan"]["allowed_tools"] = [
                    tool for tool in entry["plan"]["allowed_tools"] if tool not in SHARED_TOOLS]
        path.write_text("".join(json.dumps(entry) + "\n" for entry in entries), encoding="utf-8")
    restored = build(settings, plugins=plugins(), model=Mock())
    old = restored.handle(request("done", "run"))
    assert old.status == "done" and old.answer == completed.answer and old.events == completed.events
    assert restored.handle(request("done", "resume")).messages
    pending = restored.handle(request("pending", "run"))
    assert pending.status == "error" and "new plan" in pending.answer.markdown


def test_both_modes_protect_the_entire_session_tree(folders, symlink):
    from researchos.bootstrap import build_cli
    from researchos.core.events import Stop

    _, left, right = folders
    private = left / "private"
    private.mkdir()
    alias = right / "sessions"
    symlink(alias, private)
    settings = Settings(session_dir=alias, workspace_dir=left)
    controllers = [build_cli(settings, demo=demo) for demo in (False, True)]
    for controller in controllers:
        assert controller.handle(request("s", question="/read P01 score")).status == "planned"
        (controller.registry.workspace.session_dir / "hidden.pdf").touch()
    logs = list(private.rglob("*.jsonl"))
    assert len(logs) == 2
    (left / "public.pdf").touch()
    for controller in controllers:
        workspace = controller.registry.workspace
        assert workspace.list_papers() == ["public.pdf"]
        for log in logs:
            for writing in (False, True):
                with pytest.raises(Stop, match="private|Private"):
                    workspace.path(log.relative_to(left).as_posix(), writing=writing)


def test_private_permissions_and_writer_reopen(folders):
    import os
    from researchos.bootstrap import build_cli

    if os.name != "posix":
        pytest.skip("POSIX modes")
    settings, left, _ = folders
    shared = settings.session_dir
    shared.mkdir()
    shared.chmod(0o755)
    unrelated = shared / "other.jsonl"
    unrelated.touch()
    unrelated.chmod(0o644)
    ctl = build_cli(settings, workspace=left, demo=True)
    assert ctl.handle(request("s")).status == "planned"
    log, = (shared / "demo").rglob("*.jsonl")
    assert all(path.stat().st_mode & 0o777 == 0o700 for path in (log.parent, log.parent.parent))
    assert all(path.stat().st_mode & 0o777 == 0o600 for path in (log, log.with_suffix(".lock")))
    log.chmod(0o644)
    assert ctl.handle(request("s", "resume")).status == "planned"
    assert log.stat().st_mode & 0o777 == 0o644
    assert ctl.handle(request("s", "run")).status == "done"
    assert log.stat().st_mode & 0o777 == 0o600
    assert shared.stat().st_mode & 0o777 == 0o755
    assert unrelated.stat().st_mode & 0o777 == 0o644


@pytest.mark.parametrize("kind", ["symlink", "hardlink", "fifo", "lock"])
def test_unsafe_session_files_are_rejected(tmp_path, kind, symlink):
    import os

    settings = Settings(session_dir=tmp_path)
    ctl = build(settings, plugins=plugins())
    assert ctl.handle(request("s")).status == "planned"
    log, = tmp_path.glob("*.jsonl")
    path = log.with_suffix(".lock") if kind == "lock" else log
    target = path.rename(tmp_path / "other")
    original = target.read_bytes()
    if kind == "fifo":
        if not hasattr(os, "mkfifo"):
            pytest.skip("No FIFO support")
        os.mkfifo(path)
    elif kind == "hardlink":
        path.hardlink_to(target)
    else:
        symlink(path, target)
    if kind != "lock":
        assert ctl.handle(request("s", "resume")).status == "error"
        assert not ctl.list_sessions()
    assert ctl.handle(request("s", "run")).status == "error"
    assert target.read_bytes() == original
