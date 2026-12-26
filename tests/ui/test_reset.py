import hashlib
import json
from io import StringIO
from pathlib import Path

import pytest
from rich.console import Console

from researchos.bootstrap import build_cli
from researchos.core.config import Settings
from researchos.core.events import Stop
from researchos.core.sessions import SessionManager
from researchos.ui.cli import Terminal, main


@pytest.fixture(autouse=True)
def isolated_project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert Path.cwd() == tmp_path.resolve()


def terminal(*, demo=False, workspace=None, settings=None):
    controller = build_cli(settings, demo=demo, workspace=workspace)
    return Terminal(controller, Console(file=StringIO(), width=120), demo=demo)


@pytest.mark.parametrize("demo", [False, True])
def test_reset_wipes_all_sessions_and_only_the_managed_workspace(tmp_path, monkeypatch, demo, symlink):
    external = tmp_path / "my library"
    external.mkdir()
    paper = external / "source.pdf"
    paper.write_bytes(b"original")
    managed = tmp_path / ".researchos" / "workspace"
    (managed / "nested").mkdir(parents=True)
    (managed / "nested" / "paper.pdf").write_bytes(b"copy")
    (managed / "notes.md").write_text("notes", encoding="utf-8")
    symlink(managed / "linked", external, optional=True)
    for path in (".env", "config.toml", "study.db"):
        Path(path).write_text("# keep", encoding="utf-8")

    cli = terminal()
    cli.dispatch("/pdf nested/paper.pdf")
    cli.dispatch("/read Explain the results")
    terminal(workspace=external).dispatch("/read P01 score")
    example = terminal(demo=True, workspace=external)
    example.dispatch("/compare P01 P02 accuracy")
    example.dispatch("/run")
    active = example if demo else cli
    store = tmp_path / ".researchos" / "sessions"
    assert len(list(store.rglob("*.jsonl"))) == 3
    assert len(list(store.rglob("*.workspace"))) == 3
    before = active.sid
    monkeypatch.setattr("sys.stdin", StringIO("RESET\n"))
    assert active.dispatch("/reset") is False
    assert active.sid != before and active.latest is None and active.pdf is None
    assert not managed.exists()
    assert not list(store.rglob("*.jsonl"))
    assert not list(store.rglob("*.workspace"))
    assert not [p for p in store.rglob("*.lock") if p != store / ".researchos.lock"]
    assert paper.read_bytes() == b"original"
    assert all(Path(path).read_text(encoding="utf-8") == "# keep" for path in (".env", "config.toml", "study.db"))
    for mode in (False, True):
        for folder in (external, None):
            assert build_cli(workspace=folder, demo=mode).list_sessions() == []
    assert terminal().controller.registry.workspace.known_workspaces() == [managed]


@pytest.mark.parametrize("response", ["", "\n", "yes\n", "reset\n", "RESET now\n"])
def test_cancel_reset_preserves_approval_and_files(tmp_path, monkeypatch, response):
    cli = terminal(demo=True)
    cli.dispatch("/research retrieval")
    before = cli.sid, cli.latest
    files = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    monkeypatch.setattr("sys.stdin", StringIO(response))
    with pytest.raises(ValueError):
        cli.dispatch("/reset RESET")
    assert cli.dispatch("/reset")
    assert (cli.sid, cli.latest) == before
    assert files == {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    cli.dispatch("/run")
    assert cli.latest.status == "done"


def test_reset_refuses_active_writer_then_allows_retry(tmp_path, monkeypatch):
    live = terminal()
    live.dispatch("/read P01 accuracy")
    demo = terminal(demo=True)
    demo.dispatch("/research retrieval")
    manager = SessionManager(demo.settings, demo.sid, demo.controller.registry.workspace)
    monkeypatch.setattr("sys.stdin", StringIO("RESET\nRESET\n"))
    with manager.writer(), pytest.raises(Stop, match="busy"):
        live.dispatch("/reset")
    assert len(list(tmp_path.rglob("*.jsonl"))) == 2
    assert live.dispatch("/reset") is False
    assert not list(tmp_path.rglob("*.jsonl"))


def test_reset_names_managed_projects_and_only_removes_them_on_confirmation(tmp_path, monkeypatch):
    cli = terminal()
    cli.dispatch("/workspace new Retrieval")
    paper = cli.settings.workspace_dir / "papers/rag.pdf"
    paper.touch()
    cli.dispatch("/workspace new Attention")
    monkeypatch.setattr("sys.stdin", StringIO("\nRESET\n"))
    assert cli.dispatch("/reset")
    assert "All named workspaces" in cli.console.file.getvalue()
    assert paper.exists()
    assert cli.dispatch("/reset") is False
    assert not (tmp_path / ".researchos/workspaces").exists()


def test_custom_storage_preserves_unrelated_files_and_skips_linked_dirs(tmp_path, monkeypatch, symlink):
    settings = Settings(session_dir=tmp_path / "shared")
    cli = terminal(settings=settings)
    cli.dispatch("/read P01 score")
    unrelated = settings.session_dir / "records.jsonl"
    unrelated.write_text("keep", encoding="utf-8")
    empty = settings.session_dir / "demo"
    empty.mkdir()
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    other_log = outside / ("a" * 64 + ".jsonl")
    other_log.write_text("keep", encoding="utf-8")
    symlink(settings.session_dir / ("b" * 64), outside, optional=True)
    monkeypatch.setattr("sys.stdin", StringIO("RESET\n"))
    assert cli.dispatch("/reset") is False
    assert unrelated.read_text(encoding="utf-8") == other_log.read_text(encoding="utf-8") == "keep"
    assert empty.is_dir()
    assert not cli.controller.list_sessions()


def test_reset_requires_ownership_of_hash_named_records(tmp_path, monkeypatch):
    store = tmp_path / "shared"
    settings = Settings(session_dir=store)
    cli = terminal(settings=settings)
    cli.dispatch("/new café")
    cli.dispatch("/read P01 score")
    log, = store.glob("*.jsonl")
    header = json.loads(log.read_text(encoding="utf-8").splitlines()[0])
    header.pop("workspace_id")
    # A legacy header still establishes ownership with an interrupted final write.
    log.write_text(json.dumps(header) + '\n{"type":', encoding="utf-8")
    lock = log.with_suffix(".lock")
    workspace = tmp_path / "external"
    workspace.mkdir()
    scoped = terminal(settings=settings, workspace=workspace, demo=True)
    scoped.dispatch("/research retrieval")
    scoped_log, = (store / "demo").rglob("*.jsonl")
    workspace.rmdir()

    relative = b"relative/path"
    other_scope = store / ("b" * 64)
    other_scope.mkdir()
    files = {
        store / ("a" * 64 + ".jsonl"): b'{"dataset":"keep"}\n',
        store / ("a" * 64 + ".lock"): b"",
        store / ("a" * 64 + ".workspace"): str(tmp_path).encode(),
        store / (hashlib.sha256(relative).hexdigest() + ".workspace"): relative,
        store / "demo" / ("c" * 64 + ".jsonl"): log.read_bytes(),
        other_scope / scoped_log.name: scoped_log.read_bytes(),
    }
    for path, content in files.items():
        path.write_bytes(content)
    monkeypatch.setattr("sys.stdin", StringIO("RESET\n"))
    assert cli.dispatch("/reset") is False
    assert not log.exists() and not lock.exists() and not scoped_log.exists()
    assert not scoped_log.with_suffix(".lock").exists()
    assert {path: path.read_bytes() for path in store.rglob("*")
            if path.is_file() and path.name != ".researchos.lock"} == files


def test_partial_reset_drops_pending_plan_and_can_be_retried(monkeypatch):
    cli = terminal(demo=True)
    cli.dispatch("/research retrieval")
    before = cli.sid
    workspace = Path(".researchos/workspace")
    workspace.mkdir()
    monkeypatch.setattr("sys.stdin", StringIO("RESET\nRESET\n"))

    def interrupt(path):
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr("researchos.core.storage.shutil.rmtree", interrupt)
        assert cli.dispatch("/reset")
    assert "Reset incomplete" in cli.console.file.getvalue()
    assert cli.sid != before and cli.latest is None
    assert workspace.exists() and not cli.controller.list_sessions()
    assert cli.dispatch("/reset") is False
    assert not workspace.exists()


@pytest.mark.parametrize("folder", ["workspace", "workspaces"])
def test_reset_rejects_redirected_managed_folders(tmp_path, monkeypatch, folder, symlink):
    cli = terminal()
    cli.dispatch("/read P01 test")
    outside = tmp_path / "external"
    outside.mkdir()
    (outside / "paper.pdf").touch()
    symlink(Path(".researchos") / folder, outside)
    monkeypatch.setattr("sys.stdin", StringIO("RESET\n"))
    with pytest.raises(Stop, match="linked"):
        cli.dispatch("/reset")
    assert (outside / "paper.pdf").exists() and cli.controller.list_sessions()


def test_cli_confirms_then_exits_before_next_input(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", StringIO("/research retrieval\n/reset\nRESET\n/research other\n"))
    main(["--demo"])
    output = capsys.readouterr().out
    assert "including PDFs" in output and "Reset complete" in output
    assert not build_cli(demo=True).list_sessions()
