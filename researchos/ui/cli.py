"""Run with python -m researchos.ui.cli or the researchos console script."""

import argparse
import re
import sys
from pathlib import Path
from uuid import uuid4

from rich.console import Console
from rich.cells import cell_len
from rich.text import Text

from researchos.bootstrap import build_cli
from researchos.contracts import Reply, Request, SessionTokens
from researchos.core.catalog import pdf_id, pdf_name
from researchos.core.config import DEFAULT_WORKSPACE, NAMED_WORKSPACES
from researchos.core.controller import Controller
from researchos.core.events import Stop
from researchos.core.storage import reset_storage

from . import commands, render, sessions, sources
from .live import Activity
from .prompt import Prompt


class Terminal:
    def __init__(self, controller: Controller, console: Console, *, demo: bool = False):
        self.console = console
        self.demo = demo
        self.interactive = sys.stdin.isatty() and console.is_interactive
        self.use_controller(controller)

    def use_controller(self, controller: Controller):
        self.controller = controller
        self.settings = controller.settings
        self.model = render.model_name(self.settings, self.demo)
        self.activate()
        try:
            controller.registry.workspace.remember()
        except (OSError, Stop):
            self.info("Could not save this workspace for future visits.", "yellow")

    def activate(self, sid: str = "", saved: Reply | None = None):
        self.sid = sid or uuid4().hex[:12]
        self.latest = saved
        self.revising = False
        self.tokens = saved.tokens if saved and saved.tokens else SessionTokens()
        messages = saved.messages if saved else []
        self.pdf = next((key for m in reversed(messages) if m.role == "user"
                         for key in m.paper_ids if pdf_name(key)), None)
        self.paper_ids = {key for m in messages if m.role == "assistant" for key in m.paper_ids}
        history = [m.content for m in messages if m.role == "user"]
        folder = self.settings.workspace_dir
        name = "default" if folder == DEFAULT_WORKSPACE.resolve() else folder.name or folder.anchor
        self.prompt = Prompt(history, workspace=name, messages=messages,
                             argument_choices=self.completion_choices) if self.interactive else None

    def completion_choices(self, command: str):
        """Suggest only local, currently selectable command arguments."""
        workspace = self.controller.registry.workspace
        if command == "/":
            return [("/revise", "Revise the pending plan")] if self.awaiting_approval and not self.revising else []
        if command == "/pdf":
            return [] if self.demo else [(path, "PDF") for path in workspace.list_papers()]
        if command == "/workspace open":
            parent = NAMED_WORKSPACES.absolute()
            if not parent.is_dir() or parent.resolve() != parent:
                return []
            choices = []
            for folder in sorted(parent.iterdir(), key=lambda path: path.name.casefold()):
                if folder.name != folder.name.strip():
                    continue
                try:
                    workspace.named_folder(folder.name, create=False)
                except (OSError, ValueError):
                    continue
                choices.append((folder.name, "Active workspace" if folder == workspace.root else "Workspace"))
            return choices
        if command == "/resume":
            return [(s.id, f"{s.title} · {s.status}") for s in self.controller.list_sessions()]
        if command == "/sources" and self.prompt and self.prompt.citations.answers:
            refs = self.prompt.citations.answers[-1].refs
            return [(str(index), f"{render.display_id(ref.paper_id)} · PDF page {ref.page}")
                    for index, ref in enumerate(refs, 1)]
        if command in ("/read", "/compare"):
            if command == "/read" and self.pdf:
                return []
            if self.demo:
                from researchos.demo.fixtures import PAPERS

                return [(paper.id, paper.title) for paper in PAPERS.values()]
            return [(key, "Conversation paper ID") for key in sorted(self.paper_ids)
                    if re.fullmatch(r"P[0-9]+", key)]
        return []

    def info(self, text: str, style="dim"):
        self.console.print(Text("  " + render.clean(text), style))

    def status(self):
        events = self.latest.events if self.latest else []
        line = f"{render.token_count(self.tokens)} · {render.history_usage(self.tokens, self.settings)}"
        # Keep whole labels on the prompt's single status line.
        for item in (render.usage(events, self.settings), self.sid, self.model):
            candidate = line + " · " + render.clean(item)
            if cell_len(candidate) + 2 <= self.console.width:
                line = candidate
        return line

    def switch(self, command: str, arg: str):
        choices = self.controller.list_sessions() if not arg or command == "/new" else []
        if command == "/new":
            if arg and any(s.id == arg for s in choices):
                raise ValueError("This conversation exists. Use /resume to reopen it.")
            self.activate(arg)
            self.info(f"New conversation · {self.sid}", render.ACCENT)
            return
        if not arg:
            if not choices:
                self.info("No saved conversations in this workspace.")
                return
            if command == "/continue":
                arg = choices[0].id
            elif self.interactive:
                arg = sessions.pick(choices, self.sid)
                if not arg:
                    return
            else:
                for s in choices:
                    self.info(f"{s.id} · {s.title} · {s.status} · {sessions.age(s)}")
                return
        saved = self.controller.handle(Request(session_id=arg, action="resume"))
        if not saved.messages:
            raise ValueError("Cannot open this conversation. Use /sessions to list saved conversations.")
        self.activate(arg, saved)
        render.transcript(self.console, saved, self.settings, interactive_sources=self.prompt is not None)

    def switch_workspace(self, name: str, *, create: bool):
        current = self.controller.registry.workspace
        folder = current.named_folder(name, create=create)
        if folder == current.root:
            self.info("This workspace is already active. Use /new for another conversation.")
            return
        # build_cli adds the demo subdirectory itself. Rebuild all folder-bound tools.
        settings = self.settings.model_copy(update={"session_dir": current.storage_root})
        self.use_controller(build_cli(settings, workspace=folder, demo=self.demo))
        self.info(f"{'Created' if create else 'Opened'} workspace · {name}", render.ACCENT)
        if create:
            render.workspace_layout(self.console, NAMED_WORKSPACES / name)
        else:
            self.info(render.short_path(folder))
            self.info("Use /sessions to resume a saved conversation.")

    def list_items(self, arg: str):
        workspace = self.controller.registry.workspace
        if arg != "papers":
            self.info("Workspaces", render.ACCENT)
            for root in workspace.known_workspaces():
                active = root == workspace.root
                label = "  · active" if active else ""
                path = render.short_path(root)
                style = "bold" if active else ""
                if len(path + label) + 2 > self.console.width:
                    self.info(root.name + label, style)
                    self.console.print(Text("    " + path, "dim"), soft_wrap=True)
                else:
                    self.info(path + label, style)
            self.info("Use /list papers here, /workspace open <name> or start with --workspace <folder>.")
            return
        if self.demo:
            from researchos.demo.fixtures import PAPERS

            self.info("Synthetic papers", render.ACCENT)
            for paper in PAPERS.values():
                self.info(f"{paper.id}  ·  {paper.title}", "")
            self.info("Try /read P01 accuracy.")
            return
        papers = workspace.list_papers()
        self.info(f"Papers · {workspace.root.name or workspace.root.anchor}", render.ACCENT)
        if not papers:
            self.info("No PDFs found. Add a PDF to this folder or a subfolder.")
            return
        selected = pdf_name(self.pdf) if self.pdf else None
        for path in papers:
            active = path == selected
            row = Text("  " + render.clean(path), "bold" if active else "")
            if active:
                row.append("  · selected", render.ACCENT)
            self.console.print(row, soft_wrap=True)
        self.info("Select a paper with /pdf <path>.")

    def select_pdf(self, arg: str):
        if self.demo:
            raise ValueError("The offline demo uses P01 and P02. Restart without --demo for workspace PDFs.")
        if not arg:
            raise ValueError("Use /pdf <workspace-relative path>, for example /pdf papers/my paper.pdf")
        relative = arg[1:-1] if len(arg) > 1 and arg[0] in ("'", '"') and arg[-1] == arg[0] else arg
        relative = relative.replace("\\", "/")
        self.pdf = pdf_id(self.controller.registry.workspace, relative)
        self.info(f"Selected {relative} · Ask a question with /read.", render.ACCENT)

    def submit(self, req: Request):
        if req.action == "trace":
            render.trace(self.console, self.controller.handle(req))
            return
        planning = req.action == "plan"
        if planning:
            self.revising = False
        elif self.revising:
            raise ValueError("Submit your revision before approving the plan.")
        if (not planning and self.pdf and self.latest and self.latest.status == "planned"
                and self.latest.plan.mode == "read" and self.pdf not in self.latest.plan.paper_ids):
            raise ValueError("PDF selection changed. Submit a new question before approving.")
        prior = self.latest.events if self.latest else []
        with Activity(self.console, self.settings, planning, prior) as activity:
            reply = self.controller.handle(req, on_event=activity)
            activity.compact = bool(reply.status == "done" and reply.plan and reply.plan.mode == "read"
                                    and all(e.outcome == "ok" for e in reply.events
                                            if e.kind in ("tool", "model")))
        if not planning and not activity.rows and reply.status == "done":
            self.info("Restored saved answer.")
        self.latest = reply
        if reply.answer:
            self.paper_ids.update(reply.answer.paper_ids)
        if reply.tokens is not None:
            self.tokens = reply.tokens
        if self.prompt and reply.answer and reply.answer.refs:
            saved = self.controller.handle(Request(session_id=self.sid, action="resume"))
            self.prompt.citations.update(saved.messages)
        render.result(self.console, reply, self.settings, interactive_sources=self.prompt is not None)

    def reset(self) -> bool:
        root = self.controller.registry.workspace.storage_root
        self.info("Reset ResearchOS and exit", "bold red")
        self.info("This permanently deletes the following data", "yellow")
        self.info(f"All live and demo sessions and workspace records in {root}", "")
        self.info(f"All files, including PDFs, in {DEFAULT_WORKSPACE.absolute()}", "")
        self.info(f"All named workspaces, including PDFs, in {NAMED_WORKSPACES.absolute()}", "")
        self.info("Other project folders, configuration and credentials are preserved.")
        try:
            confirmation = self.console.input("  Type RESET to erase this data or press Enter to cancel › ")
        except (EOFError, KeyboardInterrupt):
            confirmation = ""
        if confirmation != "RESET":
            self.info("Reset cancelled.")
            return True
        try:
            reset_storage(root)
        except (OSError, KeyboardInterrupt):
            self.activate()
            self.info("Reset incomplete. Some files may have been removed. Retry /reset.", "red")
            return True
        self.activate()
        if self.interactive:
            self.console.clear()
        self.info("Reset complete. Start ResearchOS again for a fresh conversation.", render.ACCENT)
        return False

    @property
    def awaiting_approval(self):
        return bool(self.latest and self.latest.status == "planned" and self.latest.plan)

    def dispatch(self, line: str) -> bool:
        if not line.strip():
            if self.awaiting_approval and not self.revising:
                self.submit(Request(session_id=self.sid, action="run"))
            return True
        if self.awaiting_approval and not self.revising and line.strip().lower() in ("n", "no", "/revise"):
            self.revising = True
            self.info("What would you like to change about the question?", render.ACCENT)
            return True
        if self.revising and not line.lstrip().startswith("/"):
            plan = self.latest.plan
            ids = [self.pdf] if self.pdf and plan.mode == "read" else plan.paper_ids
            self.submit(Request(session_id=self.sid, action="plan", mode=plan.mode, paper_ids=ids,
                                question=f"{plan.question}\n\nRevision: {line.strip()}"))
            return True
        command, arg = commands.parse(line)
        if command == "/exit":
            return False
        if command == "/reset":
            return self.reset()
        if command in ("/new", "/resume", "/sessions", "/continue"):
            self.switch(command, arg)
        elif command in ("/workspace new", "/workspace open"):
            self.switch_workspace(arg, create=command == "/workspace new")
        elif command == "/list":
            self.list_items(arg)
        elif command == "/pdf":
            self.select_pdf(arg)
        elif command == "/sources":
            saved = self.controller.handle(Request(session_id=self.sid, action="resume"))
            sources.show(self.console, saved.messages, arg, interactive=self.interactive)
        elif command == "/help":
            render.help_commands(self.console)
        elif command == "/clear":
            if self.interactive:
                self.console.clear()
        elif command == "/tools":
            render.tools(self.console, self.controller.registry)
        elif command == "/status":
            self.info(f"{self.sid} · {self.model}", render.ACCENT)
            for line in render.token_details(self.tokens, self.settings):
                self.info(line)
            events = self.latest.events if self.latest else []
            self.info(f"Current plan · {render.usage(events, self.settings)}")
            self.info(f"Workspace · {render.short_path(self.settings.workspace_dir)}")
            self.info(f"Status · {self.latest.status if self.latest else 'new'}")
            if self.pdf:
                self.info(f"PDF · {pdf_name(self.pdf)}")
        else:
            self.submit(commands.request(self.sid, command, arg, self.pdf))
        return True

    def run(self, args):
        render.welcome(self.console, self.settings, self.demo)
        if args.session:
            sid = args.session.strip()
            if not sid:
                raise ValueError("Provide a conversation ID.")
            if any(s.id == sid for s in self.controller.list_sessions()):
                self.switch("/resume", sid)
            else:
                self.activate(sid)
                self.info(f"New conversation · {self.sid}")
        elif args.resume or args.latest:
            self.switch("/continue" if args.latest else "/resume", "")
        while True:
            try:
                line = self.prompt.read(self.status(), approval=self.awaiting_approval and not self.revising,
                                        revising=self.revising) if self.prompt else input()
            except EOFError:
                break
            except KeyboardInterrupt:
                continue
            try:
                if not self.dispatch(line):
                    break
            except KeyboardInterrupt:
                self.latest = self.controller.handle(Request(session_id=self.sid, action="resume"))
                if self.latest.tokens is not None:
                    self.tokens = self.latest.tokens
                self.info("Interrupted. Inspect /trace or use /resume to review the conversation.", "yellow")
                if self.latest.status == "planned":
                    render.result(self.console, self.latest, self.settings, interactive_sources=self.prompt is not None)
            except (Stop, ValueError) as error:
                self.info(str(error), "yellow")
            except OSError:
                self.info("Cannot access the selected workspace or session.", "red")


def main(argv=None):
    # Windows pipes can default to a code page that cannot encode the terminal UI.
    if not sys.stdout.isatty() and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="researchos", description="ResearchOS · local research terminal")
    parser.add_argument("--workspace", type=Path, help="existing research folder")
    parser.add_argument("--demo", action="store_true", help="use isolated offline synthetic examples")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--resume", action="store_true", help="open the conversation picker")
    group.add_argument("--continue", dest="latest", action="store_true", help="resume the latest conversation")
    group.add_argument("--session", metavar="ID", help="open or create a named conversation")
    args = parser.parse_args(argv)
    try:
        controller = build_cli(workspace=args.workspace, demo=args.demo)
    except (OSError, ValueError):
        parser.error("Check config.toml and select an existing workspace outside private session storage.")
    try:
        Terminal(controller, Console(), demo=args.demo).run(args)
    except (KeyboardInterrupt, EOFError):
        return
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
