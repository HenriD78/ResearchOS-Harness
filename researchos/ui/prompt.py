"""Line editing and local history, scoped to the current conversation."""

import os
import re
from shutil import get_terminal_size

from prompt_toolkit import PromptSession
from prompt_toolkit.application import get_app
from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.filters import Condition, has_completions, is_done
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.history import InMemoryHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import ConditionalContainer, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.styles import Style
from rich.cells import cell_len, set_cell_size

from researchos.core.events import Stop

from .commands import COMMANDS, QUESTION_STARTERS
from .render import clean
from .sources import CitationPanel, click

STYLE = Style.from_dict({
    "bottom-toolbar": "noreverse",
    "accent": "bold" if "NO_COLOR" in os.environ else "#0d9488 bold",
    "muted": "dim",
    "completion-menu.completion.current": "reverse",
})


class CommandCompleter(Completer):
    def __init__(self, argument_choices=None):
        self.argument_choices = argument_choices or (lambda command: [])

    def question_completions(self, command, prefix, choices):
        if command in ("/read", "/compare"):
            # Keep identifier suggestions before the question text.
            leading = re.match(r"(?:P[0-9]+\s+)*", prefix, re.I).group()
            selected = leading.upper().split()
            prefix = prefix[len(leading):]
            limit = 1 if command == "/read" else 2
            if len(selected) < limit:
                for paper_id, tip in choices:
                    if paper_id not in selected and paper_id.casefold().startswith(prefix.casefold()):
                        yield Completion(paper_id + " ", start_position=-len(prefix),
                                         display=paper_id, display_meta=tip)
                if command == "/compare" and choices:
                    return
        for question in QUESTION_STARTERS[command]:
            if question.casefold().startswith(prefix.casefold()):
                yield Completion(question, start_position=-len(prefix), display_meta="Question starter")

    def get_completions(self, document, complete_event):
        value = document.text_before_cursor.lstrip()
        if not value.startswith("/") or document.text_after_cursor:
            return
        argument = re.match(r"(/workspace\s+open|/\w+)\s+(.*)", value, re.I)
        try:
            if argument:
                command = " ".join(argument[1].lower().split())
                prefix = argument[2]
                if command in QUESTION_STARTERS:
                    yield from self.question_completions(command, prefix, self.argument_choices(command))
                    return
                if command in ("/pdf", "/workspace open", "/resume", "/sources"):
                    quote = ""
                    if command in ("/pdf", "/workspace open") and prefix.startswith(("'", '"')):
                        quote = prefix[0]
                    query = (prefix[1:].removesuffix(quote) if quote else prefix).casefold()
                    if command == "/pdf":
                        query = query.replace("\\", "/")
                    for text, tip in self.argument_choices(command):
                        match = text.casefold().startswith(query)
                        if command == "/resume":
                            match = query in f"{text} {tip}".casefold()
                        elif command == "/pdf" and "/" not in query:
                            match = match or text.rsplit("/", 1)[-1].casefold().startswith(query)
                        if text.isprintable() and match:
                            delimiter = quote
                            if (not delimiter and command in ("/pdf", "/workspace open")
                                    and (text != text.strip() or text.startswith("'") and text.endswith("'"))):
                                delimiter = '"'
                            yield Completion(f"{delimiter}{text}{delimiter}", start_position=-len(prefix),
                                             display=text, display_meta=" ".join(clean(tip).split()))
                    return
            normalized = re.sub(r"\s+", " ", value).lower()
            for command, tip in (*COMMANDS.items(), *self.argument_choices("/")):
                if command.startswith(normalized):
                    yield Completion(command, start_position=-len(value), display_meta=tip)
        except (Stop, OSError):
            return


def bindings(citations: CitationPanel):
    keys = KeyBindings()

    @keys.add("c-o")
    def sessions(event):
        event.app.exit(result="/resume")

    @keys.add("c-n")
    def new(event):
        event.app.exit(result="/new")

    @keys.add("escape", filter=has_completions)
    def cancel(event):
        event.current_buffer.cancel_completion()

    @keys.add("f2", filter=Condition(lambda: bool(citations.answers)))
    @keys.add("escape", filter=Condition(lambda: citations.open) & ~has_completions)
    def toggle_citations(event):
        citations.toggle()

    return keys


def divider():
    return "─" * max(1, get_terminal_size().columns - 1) + "\n"


def workspace_divider(name: str, width: int):
    """Keep the active folder on the existing rule, even after a resize."""
    width = max(1, width - 1)
    name = " ".join(clean(name).split())
    if not name or width < 7:
        return [("class:muted", "─" * width + "\n")]
    prefix = "── workspace / " if width >= 32 else "── "
    available = width - len(prefix) - 2
    if cell_len(name) > available:
        name = set_cell_size(name, available - 1).rstrip() + "…"
    suffix = " " + "─" * (width - len(prefix) - cell_len(name) - 1)
    return [("class:muted", prefix), ("class:accent", name), ("class:muted", suffix + "\n")]


def completing_command():
    return get_app().current_buffer.document.text_before_cursor.lstrip().startswith("/")


class Prompt:
    def __init__(self, history=(), *, workspace="", messages=(), argument_choices=None):
        self.workspace = workspace
        self.approval = False
        self.citations = CitationPanel(messages)
        self.session = PromptSession(
            history=InMemoryHistory(history), key_bindings=bindings(self.citations), style=STYLE,
            mouse_support=Condition(lambda: self.approval or self.citations.open),
            completer=CommandCompleter(argument_choices), reserve_space_for_menu=6,
            complete_while_typing=Condition(completing_command),
            placeholder=FormattedText([("class:muted", "Ask a research question or type /help")]),
        )
        self.session.app.layout.container.children.insert(0, self.citations.container)
        self.session.app.layout.container.children.insert(1, ConditionalContainer(
            Window(FormattedTextControl([
                ("class:accent reverse", " Approve · Enter ", click(lambda: get_app().exit(result="/run"))),
                ("", "  "),
                ("reverse", " No · Revise (N + Enter) ", click(lambda: get_app().exit(result="/revise"))),
            ]), dont_extend_height=True),
            filter=Condition(lambda: self.approval) & ~is_done,
        ))

    def read(self, status: str, *, approval=False, revising=False) -> str:
        self.approval = approval

        def message():
            lines = []
            # prompt_toolkit hides bottom toolbars when the terminal cannot
            # report its cursor position. Keep the session visible there too.
            if not get_app().renderer.height_is_known and not get_app().is_done:
                lines.append(("class:muted", "  " + status + "\n"))
            if get_app().is_done:
                lines.append(("class:muted", divider()))
            else:
                lines.extend(workspace_divider(self.workspace, get_app().output.get_size().columns))
            return FormattedText([*lines, ("class:accent", " ❯ ")])

        try:
            return self.session.prompt(
                message,
                placeholder=FormattedText([("class:muted", "Describe your changes" if revising else
                                            "Press Enter to approve or type N to revise" if approval else
                                            "Ask a research question or type /help")]),
                bottom_toolbar=lambda: FormattedText([("class:muted", divider() + "  " + status)]),
            )
        finally:
            self.citations.open = False
            self.approval = False
