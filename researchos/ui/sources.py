"""Browse saved citations without changing the conversation or running a skill."""

from prompt_toolkit.application import Application
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import HSplit, Layout, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from rich.console import Console

from researchos.contracts import ConversationMessage, Ref

from .prompt import STYLE
from .render import citation, clean, display_id


def show(console: Console, messages: list[ConversationMessage], arg: str, *, interactive: bool):
    answers = [m for m in messages if m.role == "assistant" and m.refs]
    if not answers:
        raise ValueError("No citations in this conversation yet.")
    refs = answers[-1].refs
    if arg:
        if not arg.isdecimal() or len(arg) > 6 or not 1 <= int(arg) <= len(refs):
            raise ValueError(f"Choose a citation from 1 to {len(refs)}, e.g. /sources 1.")
        citation(console, int(arg), refs[int(arg) - 1])
    elif interactive:
        browse(answers)
    else:
        for index, ref in enumerate(refs, 1):
            citation(console, index, ref)


def rows(refs: list[Ref], selected: int, expanded: set[int]):
    fragments = []
    for index, ref in enumerate(refs):
        if index:
            fragments.append(("", "\n"))
        if index == selected:
            fragments.append(("[SetCursorPosition]", ""))
        marker = "▾" if index in expanded else "▸"
        label = f"  {marker} [{index + 1}] {display_id(ref.paper_id)} · PDF page {ref.page}"
        fragments.append(("class:accent" if index == selected else "class:muted", label))
        if index in expanded:
            fragments.append(("", f"\n      “{clean(ref.quote)}”"))
    return fragments


def browse(answers: list[ConversationMessage]):
    keys = KeyBindings()
    current = len(answers) - 1
    selected = 0
    expanded = set()

    @keys.add("up")
    @keys.add("down")
    def move(event):
        nonlocal selected
        delta = 1 if event.key_sequence[0].key == "down" else -1
        selected = (selected + delta) % len(answers[current].refs)

    @keys.add("left")
    @keys.add("right")
    def change_answer(event):
        nonlocal current, selected
        delta = 1 if event.key_sequence[0].key == "right" else -1
        current = (current + delta) % len(answers)
        selected = 0
        expanded.clear()

    @keys.add("enter")
    @keys.add(" ")
    def toggle(event):
        expanded.symmetric_difference_update({selected})

    @keys.add("escape")
    @keys.add("q")
    @keys.add("c-c")
    @keys.add("c-d")
    def close(event):
        event.app.exit()

    def heading():
        body = answers[current].content.split("\n\n**Evidence**", 1)[0]
        excerpt = " ".join(clean(body).split())
        return f"  Sources · answer {current + 1}/{len(answers)} · {excerpt}"

    choices = FormattedTextControl(
        lambda: rows(answers[current].refs, selected, expanded), focusable=True, show_cursor=False
    )
    help_text = "  ↑↓ select   Enter toggle   Esc close"
    if len(answers) > 1:
        help_text += "   ←→ change answer"
    layout = HSplit([
        Window(FormattedTextControl(heading), height=1, style="class:accent"),
        Window(choices, wrap_lines=True, dont_extend_height=True),
        Window(FormattedTextControl(help_text), height=1, style="class:muted"),
    ])
    Application(layout=Layout(layout, focused_element=choices), key_bindings=keys,
                style=STYLE, erase_when_done=True).run()
