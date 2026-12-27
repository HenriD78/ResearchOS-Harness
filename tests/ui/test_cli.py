from datetime import UTC, datetime
from io import BytesIO, StringIO, TextIOWrapper
from unittest.mock import Mock

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.data_structures import Size
from prompt_toolkit.document import Document
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from prompt_toolkit.output.vt100 import Vt100_Output
from rich.cells import cell_len
from rich.console import Console

from researchos.bootstrap import build, build_cli
from researchos.contracts import Request
from researchos.core.config import Settings
from researchos.core.events import Stop
from researchos.core.sessions import SessionInfo
from researchos.ui import commands, render, sessions
from researchos.ui.cli import Terminal, main
from researchos.ui.prompt import CommandCompleter, Prompt, workspace_divider


def screen(width=80):
    return Console(width=width, file=StringIO(), force_terminal=False, color_system=None)


def test_commands_and_completion():
    for value, expected in [("/read", "read"), ("/compare", "compare"), ("/research", "discover")]:
        req = commands.request("test", *commands.parse(value + "   test"))
        assert req.mode == expected and req.action == "plan" and req.question == "test"
    assert commands.request("test", *commands.parse("What is it?")).mode is None
    with pytest.raises(ValueError):
        commands.parse("/run new question")
    with pytest.raises(ValueError):
        commands.parse("/shell")
    choices = CommandCompleter().get_completions(Document("/re"), None)
    assert {s.text for s in choices} == {"/read", "/research", "/resume", "/reset"}
    choices = CommandCompleter().get_completions(Document("/list p"), None)
    assert [s.text for s in choices] == ["/list papers"]
    choices = CommandCompleter().get_completions(Document("/workspace "), None)
    assert [s.text for s in choices] == ["/workspace new", "/workspace open"]
    choices = CommandCompleter().get_completions(Document("/"), None)
    assert {s.text for s in choices} == set(commands.COMMANDS)
    choices = CommandCompleter().get_completions(Document("/list "), None)
    assert [s.text for s in choices] == ["/list papers", "/list workspaces"]
    with pytest.raises(ValueError, match="/list papers"):
        commands.parse("/list papers ../other")


def test_session_token_counter_and_resume(tmp_path, monkeypatch):
    from researchos.core.providers.base import usage

    settings = Settings(session_dir=tmp_path)
    controller = build_cli(settings, demo=True)
    monkeypatch.setattr("researchos.demo.sleep", lambda _: None)
    stream = controller.provider.generate_stream

    def counted(*args):
        usage.set((1234, 56))
        return stream(*args)

    monkeypatch.setattr(controller.provider, "generate_stream", counted)
    cli = Terminal(controller, screen(140), demo=True)
    cli.dispatch("/new study")
    assert "0 tokens" in cli.status()
    for count in ("1,290", "2,580"):
        cli.dispatch("/read P01 accuracy")
        cli.dispatch("/run")
        assert f"{count} tokens" in cli.status()
        assert f"history ~{cli.latest.tokens.history_tokens:,}" in cli.status()
    with cli.console.capture() as capture:
        cli.dispatch("/status")
    output = capture.get()
    assert "2,468 input · 112 output" in output and "/ 1,000 tokens" in output
    cli.dispatch("/new empty")
    assert "0 tokens" in cli.status()
    restarted = Terminal(build_cli(settings, demo=True), screen(), demo=True)
    restarted.dispatch("/resume study")
    restarted.dispatch("/run")
    assert "2,580 tokens" in restarted.status()


def test_missing_provider_token_counts():
    from researchos.contracts import SessionTokens

    assert render.token_count(SessionTokens(incomplete=True)) == "tokens unknown"
    partial = SessionTokens(incomplete=True, input_tokens=27)
    assert render.token_count(partial) == "≥27 tokens"
    details = " ".join(render.token_details(partial, Settings()))
    assert "missing provider counts" in details and "0 output" not in details


def test_create_and_reopen_workspace_with_local_papers(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cli = Terminal(build_cli(), screen(180))
    cli.dispatch('/workspace new "Attention Study"')
    root = tmp_path / ".researchos" / "workspaces" / "Attention Study"
    assert cli.settings.workspace_dir == root
    assert {path.relative_to(root).as_posix() for path in root.rglob("*")} == {
        "papers", "notes", "notes/reading-notes.md", "comparisons",
        "comparisons/experiments.md", "reports", "reports/literature-review.md",
    }
    assert not cli.controller.list_sessions()
    note = root / "notes/reading-notes.md"
    note.write_text("My notes", encoding="utf-8")
    (root / "papers/attention.pdf").touch()
    cli.dispatch(r"/pdf papers\attention.pdf")
    cli.dispatch("/read What is attention?")
    assert cli.latest.status == "planned"
    old_sid, old_pdf = cli.sid, cli.pdf
    cli.dispatch("/workspace new Retrieval")
    assert cli.sid != old_sid and cli.pdf is None and cli.latest is None
    assert not cli.controller.list_sessions()
    with cli.console.capture() as capture:
        cli.dispatch("/list papers")
    assert "No PDFs found" in capture.get()
    assert cli.controller.registry.workspace.snapshot("notes/reading-notes.md") == b"# Reading notes\n"
    with pytest.raises(ValueError, match="already exists"):
        cli.dispatch("/workspace new Attention Study")
    assert cli.settings.workspace_dir.name == "Retrieval" and note.read_text(encoding="utf-8") == "My notes"

    restarted = Terminal(build_cli(), screen(180))
    restarted.dispatch("/list")
    assert "Attention Study" in restarted.console.file.getvalue()
    restarted.dispatch("/workspace open Attention Study")
    restarted.dispatch("/continue")
    assert (restarted.sid, restarted.pdf) == (old_sid, old_pdf)
    assert restarted.latest.status == "planned"
    restarted.dispatch("/list papers")
    assert "papers/attention.pdf  · selected" in restarted.console.file.getvalue()


def test_named_workspace_keeps_demo_mode_and_custom_session_store(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    settings = Settings(session_dir=tmp_path / "private", max_tool_attempts=7)
    cli = Terminal(build_cli(settings, demo=True), screen(), demo=True)
    cli.dispatch("/workspace new RAG")
    cli.dispatch("/research retrieval")
    cli.dispatch("/run")
    assert cli.latest.status == "done"
    cli.dispatch("/workspace new Other")
    cli.dispatch("/workspace open RAG")
    assert cli.settings.session_dir == settings.session_dir / "demo"
    assert cli.settings.max_tool_attempts == 7
    cli.dispatch("/continue")
    assert cli.latest.answer.paper_ids == ["P01", "P02"]
    assert not build_cli(settings, workspace=cli.settings.workspace_dir).list_sessions()


def test_invalid_workspaces_preserve_active_session(tmp_path, monkeypatch, symlink):
    monkeypatch.chdir(tmp_path)
    cli = Terminal(build_cli(), screen())
    cli.dispatch("/read P01 score")
    before = cli.controller, cli.sid, cli.latest
    for arg in ("new", 'new ""', "open Missing", "new ../escape", "new .hidden",
                "new nested/path", r"new C:\path", f"new {tmp_path}/other"):
        with pytest.raises(ValueError):
            cli.dispatch("/workspace " + arg)
    managed = tmp_path / ".researchos" / "workspaces"
    assert not managed.exists()
    other = tmp_path / "other"
    other.mkdir()
    symlink(managed, other)
    with pytest.raises(ValueError, match="linked"):
        cli.dispatch("/workspace new Linked")
    assert not list(other.iterdir())
    assert (cli.controller, cli.sid, cli.latest) == before


def test_list_workspaces_survives_restart_and_marks_active(tmp_path):
    settings = Settings(session_dir=tmp_path / "private")
    first, second = tmp_path / "First project", tmp_path / "Second project"
    first.mkdir()
    second.mkdir()
    Terminal(build_cli(settings, workspace=first), screen())
    Terminal(build_cli(settings, workspace=second), screen())
    cli = Terminal(build_cli(settings, workspace=first), screen(180))
    cli.dispatch("/list")
    output = cli.console.file.getvalue()
    assert output.count("First project") == 1
    assert "First project  · active" in output
    assert output.index("First project") < output.index("Second project")
    assert not cli.controller.list_sessions()
    second.rename(tmp_path / "moved")
    with cli.console.capture() as capture:
        cli.dispatch("/list workspaces")
    assert "Second project" not in capture.get()


def test_list_papers_only_selectable_files_and_preserves_pending_plan(tmp_path, symlink):
    folder = tmp_path / "project"
    for subdir in ("papers", ".hidden", "tests", "private"):
        (folder / subdir).mkdir(parents=True)
    for name in ("Z.pdf", "papers/a paper.PDF", "readme.md", ".secret.pdf",
                 ".hidden/h.pdf", "tests/t.pdf", "private/log.pdf"):
        (folder / name).touch()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "other.pdf").touch()
    symlink(folder / "link.pdf", outside / "other.pdf", optional=True)
    symlink(folder / "linked", outside, optional=True)
    (folder / "hard.pdf").hardlink_to(outside / "other.pdf")
    ctl = build_cli(Settings(session_dir=folder / "private"), workspace=folder)
    cli = Terminal(ctl, screen())
    cli.dispatch("/pdf papers/a paper.PDF")
    cli.dispatch("/read What is the method?")
    before = cli.sid, cli.pdf, cli.latest
    ctl.handle = Mock(side_effect=AssertionError("Listing should stay local"))
    with cli.console.capture() as capture:
        cli.dispatch("/list")
        cli.dispatch("/list papers")
    output = capture.get()
    assert "papers/a paper.PDF  · selected" in output
    assert output.index("papers/a paper.PDF") < output.index("Z.pdf")
    assert output.lower().count(".pdf") == 2 and "readme.md" not in output
    assert (cli.sid, cli.pdf, cli.latest) == before
    ctl.handle.assert_not_called()


def test_list_papers_empty_and_demo(tmp_path):
    folder = tmp_path / "project"
    folder.mkdir()
    settings = Settings(session_dir=tmp_path / "private")
    cli = Terminal(build_cli(settings, workspace=folder), screen())
    cli.dispatch("/list papers")
    assert "No PDFs found" in cli.console.file.getvalue()
    (folder / "local.pdf").touch()
    demo = Terminal(build_cli(settings, workspace=folder, demo=True), screen(), demo=True)
    demo.dispatch("/list papers")
    output = demo.console.file.getvalue()
    assert "P01" in output and "P02" in output and "local.pdf" not in output


@pytest.mark.parametrize("width", [32, 80, 135])
def test_scrollable_output_and_no_color(width, tmp_path):
    console = screen(width)
    ctl = build_cli(Settings(session_dir=tmp_path), demo=True)
    render.welcome(console, ctl.settings, True)
    cli = Terminal(ctl, console, demo=True)
    for line in ("/help", "/tools", "/compare P01 P02 accuracy", "/run", "/trace", "/status"):
        cli.dispatch(line)
    output = console.file.getvalue()
    assert "ResearchOS" in output and "▄▄▄▄" in output
    assert "Incompatible" in output and "84%" in output
    assert "\x1b" not in output and "operation_start" not in output
    assert cli.latest.answer.verdict == "incompatible"


def test_session_and_workspace_isolation(tmp_path):
    settings = Settings(session_dir=tmp_path / "private")
    a, b = tmp_path / "alpha", tmp_path / "beta"
    a.mkdir()
    b.mkdir()
    ctl = build_cli(settings, workspace=a, demo=True)
    cli = Terminal(ctl, screen(), demo=True)
    cli.dispatch("/new data")
    cli.dispatch("/research retrieval")
    assert cli.latest.status == "planned" and len(cli.latest.events) == 1
    assert not list(b.iterdir())
    cli.dispatch("/new compare")
    cli.dispatch("/compare P01 P02 accuracy")
    cli.dispatch("/run")
    assert cli.latest.status == "done"
    assert not build_cli(settings, workspace=b, demo=True).list_sessions()
    assert not build_cli(settings, workspace=a).list_sessions()
    before = {p: p.read_bytes() for p in settings.session_dir.rglob("*.jsonl")}
    assert len(before) == 2
    reopened = build_cli(settings, workspace=a, demo=True)
    items = reopened.list_sessions()
    assert [s.id for s in items] == ["compare", "data"]
    assert sessions.matches(items, "RETRIEVAL") == [items[1]]
    cli = Terminal(reopened, screen(), demo=True)
    cli.dispatch("/continue")
    assert cli.sid == "compare" and cli.latest.answer.verdict == "incompatible"
    cli.dispatch("/resume data")
    assert cli.latest.status == "planned"
    assert cli.latest.plan.mode == "discover" and len(cli.latest.messages) == 2
    assert all(p.read_bytes() == data for p, data in before.items())
    cli.dispatch("/run")
    assert cli.latest.status == "done" and cli.latest.answer.paper_ids == ["P01", "P02"]
    with pytest.raises(ValueError, match="exists"):
        cli.dispatch("/new data")
    with pytest.raises(ValueError, match="Cannot open"):
        cli.dispatch("/resume missing")
    assert cli.sid == "data"
    assert [s.id for s in reopened.list_sessions()] == ["data", "compare"]


def test_workspace_divider_tracks_active_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        cli = Terminal(build_cli(demo=True), screen(), demo=True)
        cli.interactive = True
        cli.dispatch("/new session")
        assert cli.prompt.workspace == "default"
        cli.dispatch("/workspace new Attention Study")
        assert cli.prompt.workspace == "Attention Study"
        cli.dispatch("/workspace new Retrieval")
        assert cli.prompt.workspace == "Retrieval"
        cli.dispatch("/workspace open Attention Study")
        cli.dispatch("/new other")
        assert cli.prompt.workspace == "Attention Study"
        rule = "".join(text for _, text in workspace_divider(cli.prompt.workspace, 60))
        assert rule.startswith("── workspace / Attention Study ─")


def test_pdf_completion_tracks_active_workspace(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TERM", "xterm-256color")
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        cli = Terminal(build_cli(), screen())
        cli.interactive = True
        cli.dispatch("/workspace new Attention")
        folder = cli.settings.workspace_dir
        for name in ("papers/a paper.PDF", "papers/b.pdf", "papers/ignore.txt", "outside.pdf"):
            (folder / name).touch()

        def choices(text):
            return list(cli.prompt.session.completer.get_completions(Document(text), None))

        for prefix in ("/pdf papers/", "/pdf papers\\"):
            assert [c.text for c in choices(prefix)] == ["papers/a paper.PDF", "papers/b.pdf"]
        match, = choices("/pdf PAPERS/A P")
        assert (match.text, match.start_position) == ("papers/a paper.PDF", -10)
        assert [c.text for c in choices("/pdf A P")] == ["papers/a paper.PDF"]
        assert [c.text for c in choices("/pdf ")] == ["outside.pdf", "papers/a paper.PDF", "papers/b.pdf"]
        assert not choices("/read papers/")

        def choose_pdf(app):
            state = app.current_buffer.complete_state
            if state and len(state.completions) == 2:
                app.after_render -= choose_pdf
                pipe.send_text("\x1b[B\r")

        cli.prompt.session.app.after_render += choose_pdf
        pipe.send_text("\t")
        selected = cli.prompt.session.prompt(default="/pdf papers/", pre_run=lambda:
                                             cli.prompt.session.app.loop.call_later(
                                                 3, cli.prompt.session.app.exit, "timed out"))
        assert selected == "/pdf papers/a paper.PDF"
        cli.dispatch(selected)
        assert "papers/a paper.PDF" in cli.pdf

        cli.dispatch("/workspace new Retrieval")
        assert not choices("/pdf papers/")
        (cli.settings.workspace_dir / "papers/new.pdf").touch()
        assert [c.text for c in choices("/pdf papers/")] == ["papers/new.pdf"]
        cli.dispatch("/workspace open Attention")
        for prefix in ("/pdf papers/", "/pdf papers\\"):
            assert [c.text for c in choices(prefix)] == ["papers/a paper.PDF", "papers/b.pdf"]


def test_contextual_command_arguments(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("researchos.demo.sleep", lambda _: None)
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        cli = Terminal(build_cli(demo=True), screen(), demo=True)
        cli.interactive = True
        cli.dispatch("/workspace new Attention Study")
        cli.dispatch("/new experiment notes")
        cli.dispatch("/compare P01 P02 retrieval accuracy")

        def choices(text):
            return list(cli.prompt.session.completer.get_completions(Document(text), None))

        def values(text):
            return [c.text for c in choices(text)]

        assert "/revise" in values("/re")
        cli.dispatch("/run")
        assert "/revise" not in values("/re")
        assert values("/read P0") == ["P01 ", "P02 "]
        assert values("/compare p0") == ["P01 ", "P02 "]
        assert values("/compare P01 ") == ["P02 "]
        assert values("/compare P01 P02 ") == list(commands.QUESTION_STARTERS["/compare"])
        assert values("/read P01 ") == list(commands.QUESTION_STARTERS["/read"])
        assert values("/research ") == list(commands.QUESTION_STARTERS["/research"])
        assert values("/plan ") == list(commands.QUESTION_STARTERS["/plan"])
        assert not values("/new ") and not values("/run ") and not values("/pdf ")
        assert values("/resume retrieval") == ["experiment notes"]
        refs = choices("/sources ")
        assert [c.text for c in refs] == ["1", "2"]
        assert "P01" in refs[0].display_meta_text and "PDF page 1" in refs[0].display_meta_text

        with monkeypatch.context() as local:
            handle = Mock(side_effect=AssertionError("Completion must stay local"))
            local.setattr(cli.controller, "handle", handle)
            assert values("/resume exper") == ["experiment notes"]
            assert values("/sources 2") == ["2"]
            handle.assert_not_called()

        cli.dispatch("/workspace new Retrieval")
        assert not values("/resume ") and not values("/sources ")
        assert values("/workspace open ") == ["Attention Study", "Retrieval"]
        assert values('/workspace open "ATT') == ['"Attention Study"']
        cli.dispatch("/workspace open Attention Study")
        cli.dispatch("/resume experiment notes")
        assert values("/sources ") == ["1", "2"]


def test_paper_id_suggestions_from_restored_conversation(tmp_path, monkeypatch):
    from researchos.demo import OfflineModel, plugins

    monkeypatch.chdir(tmp_path)
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        controller = build(plugins=plugins(), model=OfflineModel())
        cli = Terminal(controller, screen())
        cli.interactive = True
        cli.dispatch("/new study")

        def ids():
            return [c.text for c in cli.prompt.session.completer.get_completions(Document("/read P"), None)]

        assert not ids()
        cli.dispatch("/research retrieval")
        cli.dispatch("/run")
        assert ids() == ["P01 ", "P02 "]
        cli.dispatch("/new other")
        assert not ids()
        cli.dispatch("/resume study")
        assert ids() == ["P01 ", "P02 "]


def test_argument_suggestions_open_while_typing(monkeypatch):
    monkeypatch.setenv("TERM", "xterm-256color")
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        prompt = Prompt(argument_choices=lambda command: [("Attention Study", "Workspace")]
                        if command == "/workspace open" else [])
        typed = "/workspace open Att"

        def choose(app):
            state = app.current_buffer.complete_state
            if state and state.original_document.text == typed and state.completions:
                app.after_render -= choose
                pipe.send_text("\x1b[B\r")

        prompt.session.app.after_render += choose
        pipe.send_text(typed)
        selected = prompt.session.prompt(pre_run=lambda: prompt.session.app.loop.call_later(
            3, prompt.session.app.exit, "timed out"))
        assert selected == "/workspace open Attention Study"


@pytest.mark.parametrize("width", [5, 8, 20, 32, 54, 100])
def test_workspace_divider_fits_one_line(width):
    rule = "".join(text for _, text in workspace_divider("研究\n\x1b " + "分析" * 25, width))
    assert rule.endswith("\n") and rule.count("\n") == 1 and "\x1b" not in rule
    assert cell_len(rule.rstrip("\n")) == width - 1
    if 8 <= width <= 54:
        assert "…" in rule


def test_picker_and_shortcuts():
    items = [SessionInfo(sid, title, datetime.now(UTC), "done")
             for sid, title in [("s1", "First"), ("s2", "Second"), ("s3", "Last")]]
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        pipe.send_text("sec\r")
        assert sessions.pick(items, "s1") == "s2"
        pipe.send_text("\x1b[B\r")
        assert sessions.pick(items, "s1") == "s2"
        pipe.send_text("\x03")
        assert sessions.pick(items, "s1") is None
        pipe.send_text("\x0f")
        prompt = Prompt()
        assert prompt.read("test") == "/resume"
        pipe.send_text("\x0e")
        assert prompt.read("test") == "/new"


def test_redirected_cli_output_uses_utf8(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("sys.stdin", StringIO("/exit\n"))
    data = BytesIO()
    output = TextIOWrapper(data, encoding="cp1252")
    monkeypatch.setattr("sys.stdout", output)
    main(["--demo"])
    output.flush()
    assert "▄▄▄▄" in data.getvalue().decode("utf-8")


def test_offline_entry_point(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("researchos.demo.sleep", lambda _: None)
    monkeypatch.setattr("sys.stdin", StringIO("/read P01 accuracy\n\n/exit\n"))
    main(["--demo", "--session", "a"])
    output = capsys.readouterr().out
    assert "Offline demo" in output and "84%" in output and "Sources checked" in output
    assert "2 citations" in output and "“Retrieval accuracy" not in output
    monkeypatch.setattr("sys.stdin", StringIO("/run\n/sessions\n"))
    main(["--demo", "--continue"])
    output = capsys.readouterr().out
    assert "Conversation · a" in output and "Restored saved answer" in output
    assert "Traceback" not in output


def test_plan_approval_and_revision(tmp_path, monkeypatch):
    monkeypatch.setattr("researchos.demo.sleep", lambda _: None)
    cli = Terminal(build_cli(Settings(session_dir=tmp_path), demo=True), screen(), demo=True)
    cli.dispatch("/compare P01 P02 accuracy")
    original = cli.latest.plan
    cli.dispatch("n")
    cli.dispatch("")
    assert cli.latest.plan == original and cli.latest.status == "planned"
    with pytest.raises(ValueError, match="revision"):
        cli.dispatch("/run")
    cli.dispatch("Focus on the evaluation split")
    assert cli.latest.status == "planned"
    assert cli.latest.plan.mode == original.mode and cli.latest.plan.paper_ids == original.paper_ids
    assert original.question in cli.latest.plan.question
    assert "Focus on the evaluation split" in cli.latest.plan.question
    assert not any(e.kind in ("tool", "model") for e in cli.latest.events)
    cli.dispatch("")
    assert cli.latest.status == "done"
    completed = cli.latest
    cli.dispatch("")
    assert cli.latest == completed


@pytest.mark.parametrize("label, result", [("Approve", "/run"), ("No · Revise", "/revise")])
def test_plan_approval_buttons(label, result, monkeypatch):
    monkeypatch.setenv("TERM", "xterm-256color")
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        prompt = Prompt()

        def click_button(app):
            if app.is_done:
                return
            app.loop.call_later(3, lambda: app.exit(exception=AssertionError("Button click did not complete"))
                                if not app.is_done else None)
            screen = app.renderer.last_rendered_screen
            for y in range(screen.height):
                line = "".join(screen.data_buffer[y][x].char for x in range(app.output.get_size().columns))
                if label in line:
                    x = line.index(label) + 1
                    y += app.renderer.rows_above_layout + 1
                    pipe.send_text(f"\x1b[<0;{x};{y}M\x1b[<0;{x};{y}m")
                    return
            app.exit(exception=AssertionError(f"Missing {label} button"))

        def after_render(app):
            try:
                click_button(app)
            except Exception as exc:
                app.exit(exception=exc)

        prompt.session.app.after_render += after_render
        assert prompt.read("test", approval=True) == result


def test_pdf_selection_and_approval(tmp_path, symlink):
    folder = tmp_path / "papers"
    folder.mkdir()
    settings = Settings(session_dir=tmp_path / "sessions")
    ctl = build_cli(settings, workspace=folder)
    ctl.provider = Mock()
    cli = Terminal(ctl, screen())
    (folder / "test.pdf").touch()
    (folder / "other.pdf").touch()
    symlink(folder / "link.pdf", folder / "test.pdf", optional=True)
    for path in ("../outside.pdf", str(folder / "test.pdf"), "link.pdf", ".hidden.pdf", "test.md"):
        with pytest.raises(Stop):
            cli.dispatch("/pdf " + path)
    cli.dispatch("/pdf test.pdf")
    assert not ctl.list_sessions()
    cli.dispatch("/read What was the score?")
    assert cli.latest.status == "planned"
    assert not any(e.kind in ("model", "tool") for e in cli.latest.events)
    cli.dispatch("/pdf other.pdf")
    with pytest.raises(ValueError, match="selection changed"):
        cli.dispatch("/run")
    cli.dispatch("/pdf test.pdf")
    (folder / "test.pdf").write_bytes(b"a different file")
    cli.dispatch("/run")
    assert cli.latest.status == "needs_input" and "PDF changed" in cli.latest.answer.markdown
    ctl.provider.generate.assert_not_called()


def test_live_pdf_and_resume_with_scripted_model(tmp_path):
    pytest.importorskip("pymupdf")
    from examples.reading.demo import PAGES, write_pdf

    settings = Settings(session_dir=tmp_path / "sessions")
    folder = tmp_path / "papers"
    folder.mkdir()
    write_pdf(folder / "my test.pdf", PAGES)
    ctl = build_cli(settings, workspace=folder)
    cli = Terminal(ctl, screen())
    cli.dispatch("/new study")
    cli.dispatch("/pdf my test.pdf")
    cli.dispatch("/read What accuracy does the method reach?")
    selected = cli.pdf
    assert selected in cli.latest.plan.paper_ids
    mock = Mock()
    mock.generate.side_effect = lambda text, schema: schema.model_validate({
        "answered": True, "claims": [
            {"statement": "Accuracy reaches 84%.", "passage_id": "p2-1",
             "quote": "The method reaches 84% accuracy"},
        ],
    })
    restored = build_cli(settings, workspace=folder)
    restored.provider = mock
    cli = Terminal(restored, screen())
    cli.dispatch("/resume study")
    assert cli.pdf == selected
    cli.dispatch("/run")
    assert cli.latest.status == "done"
    assert cli.latest.answer.refs[0].page == 2
    assert "my test.pdf · PDF page 2" not in cli.console.file.getvalue()
    assert "1 citation" in cli.console.file.getvalue()
    with cli.console.capture() as capture:
        cli.dispatch("/sources 1")
    assert "my test.pdf · PDF page 2" in capture.get()
    assert "The method reaches 84% accuracy" in capture.get()
    cli.dispatch("/run")
    mock.generate.assert_called_once()
    cli.dispatch("/new fresh")
    assert not cli.pdf
    cli.dispatch("/resume study")
    cli.dispatch("How was it evaluated?")
    assert cli.latest.plan.paper_ids == [selected]


def test_listing_ignores_invalid_logs_and_preserves_partial_tails(tmp_path, symlink):
    controller = build_cli(Settings(session_dir=tmp_path))
    controller.handle(Request(session_id="test", action="plan", question="/read paper"))
    path, = tmp_path.glob("*.jsonl")
    before = path.read_bytes() + b'{"'
    path.write_bytes(before)
    (tmp_path / "bad.jsonl").write_text("bad", encoding="utf-8")
    symlink(tmp_path / "other.jsonl", path, optional=True)
    assert [s.id for s in controller.list_sessions()] == ["test"]
    assert path.read_bytes() == before


def test_terminal_progress_during_generation_and_final_cleanup(tmp_path, monkeypatch):
    from researchos.ui.live import Activity

    monkeypatch.setattr("researchos.demo.sleep", lambda _: None)
    controller = build_cli(Settings(session_dir=tmp_path), demo=True)
    controller.handle(Request(session_id="test", action="plan", question="/read P01 score"))
    console = screen()
    frames = []
    with Activity(console, controller.settings, False, []) as view:
        def update(item):
            view(item)
            with console.capture() as capture:
                console.print(view.frame())
            frames.append((item.kind, capture.get()))

        reply = controller.handle(Request(session_id="test", action="run"), on_event=update)
    assert reply.status == "done"
    first, second = [frame for kind, frame in frames if kind == "claim_verified"]
    assert "84%." in first and "[1]" in first and "test split" not in first
    assert "test split. [2]" in second and "P01 · p. 1" not in second
    assert any("Drafting answer" in frame and "▏" in frame for kind, frame in frames
               if kind == "model_progress")
    assert "84%" not in frames[-1][1] and "84%" not in console.file.getvalue()
    assert not any("passage_id" in frame or "answered" in frame for _, frame in frames)


def test_sources_are_local_numbered_and_survive_resume(tmp_path, monkeypatch):
    monkeypatch.setattr("researchos.demo.sleep", lambda _: None)
    controller = build_cli(Settings(session_dir=tmp_path), demo=True)
    cli = Terminal(controller, screen(), demo=True)
    with pytest.raises(ValueError, match="No citations"):
        cli.dispatch("/sources")
    for line in ("/new demo", "/read P01 score", "/run", "/new other", "/resume demo"):
        cli.dispatch(line)
    saved = cli.latest
    logs = {p: p.read_bytes() for p in tmp_path.rglob("*.jsonl")}
    with cli.console.capture() as capture:
        cli.dispatch("/sources 2")
    assert "[2] P01 · PDF page 1" in capture.get()
    assert "We evaluated on the test split" in capture.get() and "[1]" not in capture.get()
    with cli.console.capture() as capture:
        cli.dispatch("/sources")
    assert "[1]" in capture.get() and "[2]" in capture.get()
    for arg in ("0", "3", "invalid"):
        with pytest.raises(ValueError, match="Choose a citation"):
            cli.dispatch("/sources " + arg)
    assert cli.latest is saved
    assert logs == {p: p.read_bytes() for p in tmp_path.rglob("*.jsonl")}


def test_independent_citation_toggles(tmp_path, monkeypatch):
    from researchos.ui import sources

    monkeypatch.setattr("researchos.demo.sleep", lambda _: None)
    cli = Terminal(build_cli(Settings(session_dir=tmp_path), demo=True), screen(), demo=True)
    for line in ("/read P01 score", "/run", "/read P02 score", "/run"):
        cli.dispatch(line)
    refs = cli.latest.answer.refs
    for expanded in (set(), {0}, {0, 1}, {1}):
        body = "".join(text for _, text in sources.rows(refs, 0, expanded))
        assert all((ref.quote in body) == (i in expanded) for i, ref in enumerate(refs))
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        cli.interactive = True
        pipe.send_text("\r\x1b[B \x1b[A\r\x1b[D\x1b[Cq")
        cli.dispatch("/sources")


def test_mouse_reporting_only_during_approval_or_expanded_citations(tmp_path, monkeypatch):
    monkeypatch.setenv("TERM", "xterm-256color")
    console = screen()
    size = Size(rows=8, columns=80)
    output = Vt100_Output(console.file, lambda: size, enable_cpr=False)
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=output):
        cli = Terminal(build_cli(Settings(session_dir=tmp_path), demo=True), console, demo=True)
        cli.interactive = True
        cli.dispatch("/new demo")

        def read(*keys):
            pending = iter(keys)
            states = []
            app = cli.prompt.session.app

            def after_render(app):
                if app.is_done:
                    return
                if not states:
                    app.loop.call_later(3, app.exit)
                data = console.file.getvalue()
                states.append(data.rfind("\x1b[?1000h") > data.rfind("\x1b[?1000l"))
                pipe.send_text(next(pending, "\r"))

            app.after_render += after_render
            assert cli.prompt.read(cli.status(), approval=cli.awaiting_approval) == ""
            app.after_render -= after_render
            return states

        assert read() == [False]
        cli.dispatch("/compare P01 P02 accuracy")
        assert read() == [True]
        cli.dispatch("")
        assert console.file.getvalue().partition("● Incompatible")[2].count("\n") > size.rows
        assert cli.prompt.citations.answers
        assert read() == [False]
        cli.dispatch("/resume demo")
        f2 = "\x1bOQ"
        assert read(f2, f2, f2, "\x1b") == [False, True, False, True, False]
        assert read(f2) == [False, True]
        assert read() == [False]


def test_click_citations_in_prompt_across_modes_and_resume(tmp_path, monkeypatch):
    monkeypatch.setattr("researchos.demo.sleep", lambda _: None)
    monkeypatch.setenv("TERM", "xterm-256color")
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        cli = Terminal(build_cli(Settings(session_dir=tmp_path), demo=True), screen(), demo=True)
        cli.interactive = True
        for line in ("/new demo", "/read P01 score", "/run", "/compare P01 P02 accuracy", "/run",
                     "/research retrieval", "/run", "/resume demo"):
            cli.dispatch(line)
        panel = cli.prompt.citations
        assert len(panel.answers) == 2
        assert panel.current == 1
        before = {p: p.read_bytes() for p in tmp_path.rglob("*.jsonl")}
        assert "2 citations · /sources" not in cli.console.file.getvalue()
        # Feed actual SGR mouse packets to the live PromptSession, using the
        # rendered positions rather than invoking the callbacks directly.
        steps = iter([
            ("F2 to expand", "F2"),
            ("▸ [1]", "▸ [1]"),
            ("“84% test”", "▸ [2]"),
            ("“81% validation”", "▾ [1]"),
            ("▸ [1]", "‹"),
            ("answer 1/2", "▸ [1]"),
            ("“Retrieval accuracy was 84%”", "▾ 2 citations"),
            ("▸ 2 citations", None),
        ])
        failures = []

        def check_frame(app):
            if app.is_done:
                return
            expected, target = next(steps, (None, None))
            if expected is None:
                return
            if target == "F2":
                def timeout():
                    if not app.is_done:
                        app.exit(exception=AssertionError("Citation mouse events did not complete"))
                app.loop.call_later(3, timeout)
            screen = app.renderer.last_rendered_screen
            lines = ["".join(screen.data_buffer[y][x].char for x in range(app.output.get_size().columns))
                     for y in range(screen.height)]
            if not any(expected in line for line in lines):
                failures.append((expected, lines))
                pipe.send_text("\r")
                return
            if target is None:
                pipe.send_text("next question\r")
                return
            if target == "F2":
                pipe.send_text("\x1bOQ")
                return
            y, line = next((y, line) for y, line in enumerate(lines) if target in line)
            x = line.index(target) + 1
            y += app.renderer.rows_above_layout + 1
            pipe.send_text(f"\x1b[<0;{x};{y}M\x1b[<0;{x};{y}m")

        def after_render(app):
            try:
                check_frame(app)
            except Exception as exc:
                app.exit(exception=exc)

        cli.prompt.session.app.after_render += after_render
        run = cli.prompt.session.app.run
        def run_checked(**kw):
            kw["set_exception_handler"] = False
            return run(**kw)

        monkeypatch.setattr(cli.prompt.session.app, "run", run_checked)
        result = cli.prompt.read(cli.status())
        assert not failures
        assert result == "next question"
        assert not panel.open and panel.current == 0
        assert before == {p: p.read_bytes() for p in tmp_path.rglob("*.jsonl")}
        cli.dispatch("/new another")
        assert not cli.prompt.citations.answers


def test_cli_installed_skills_plan_without_running_offline_fixtures(tmp_path):
    cli = Terminal(build_cli(Settings(session_dir=tmp_path)), screen())
    for command, mode in (("/research retrieval", "discover"), ("/compare P01 P02 accuracy", "compare")):
        cli.dispatch(command)
        assert cli.latest.status == "planned" and cli.latest.plan.mode == mode
        assert not any(e.kind in ("model", "tool") for e in cli.latest.events)


def test_cli_comparison_of_unknown_papers_stops_at_lookup(tmp_path):
    cli = Terminal(build_cli(Settings(session_dir=tmp_path)), screen())
    cli.dispatch("/compare P98 P99 accuracy")
    assert cli.latest.status == "planned" and cli.latest.plan.paper_ids == ["P98", "P99"]
    cli.dispatch("/run")
    assert cli.latest.status == "needs_input" and "NOT_FOUND" in cli.latest.answer.markdown
    assert [(e.kind, e.tool) for e in cli.latest.events if e.kind in ("model", "tool")] == [("tool", "paper")]
