"""Browse saved citations without changing the conversation or running a skill."""

from prompt_toolkit.application import Application, get_app
from prompt_toolkit.filters import Condition, is_done
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import ConditionalContainer, Dimension, HSplit, Layout, ScrollablePane, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.mouse_events import MouseButton, MouseEventType
from rich.console import Console

from researchos.contracts import ConversationMessage, Ref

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


def click(action):
    def handle(event):
        if event.event_type == MouseEventType.MOUSE_UP and event.button in (MouseButton.LEFT, MouseButton.UNKNOWN):
            action()
            return None
        return NotImplemented
    return handle


def rows(refs: list[Ref], selected: int, expanded: set[int], toggle=None):
    fragments = []
    for index, ref in enumerate(refs):
        if index:
            fragments.append(("", "\n"))
        if index == selected:
            fragments.append(("[SetCursorPosition]", ""))
        marker = "▾" if index in expanded else "▸"
        label = f"  {marker} [{index + 1}] {display_id(ref.paper_id)} · PDF page {ref.page}"
        style = "class:accent" if index == selected else "class:muted"
        fragments.append((style, label, click(lambda i=index: toggle(i))) if toggle else (style, label))
        if index in expanded:
            fragments.append(("", f"\n      “{clean(ref.quote)}”"))
    return fragments


class CitationPanel:
    """Keep clickable sources in the active prompt, which owns mouse events."""

    def __init__(self, messages: list[ConversationMessage]):
        self.answers = [m for m in messages if m.role == "assistant" and m.refs]
        self.current = len(self.answers) - 1
        self.open = False
        self.expanded = set()
        self.body = Window(CitationRows(self), wrap_lines=True, dont_extend_height=True)
        self.pane = ScrollablePane(self.body, height=self.height, show_scrollbar=False)
        self.container = ConditionalContainer(HSplit([
            Window(FormattedTextControl(self.heading), wrap_lines=True, dont_extend_height=True),
            ConditionalContainer(self.pane, filter=Condition(lambda: self.open)),
        ]), filter=Condition(lambda: bool(self.answers)) & ~is_done)

    def update(self, messages):
        answers = [m for m in messages if m.role == "assistant" and m.refs]
        if self.answers != answers:
            self.answers = answers
            self.current = len(answers) - 1
            self.open = False
            self.expanded.clear()
            self.pane.vertical_scroll = 0

    def height(self):
        size = get_app().output.get_size()
        content = self.body.preferred_height(size.columns, self.pane.max_available_height).preferred
        height = min(content, max(1, size.rows // 3))
        self.pane.vertical_scroll = min(self.pane.vertical_scroll, max(0, content - height))
        return Dimension.exact(height)

    def toggle(self):
        self.open = not self.open

    def move(self, delta):
        self.current = (self.current + delta) % len(self.answers)
        self.expanded.clear()
        self.pane.vertical_scroll = 0

    def heading(self):
        if not self.answers:
            return []
        count = len(self.answers[self.current].refs)
        noun = "citation" if count == 1 else "citations"
        if not self.open:
            return [("class:muted", f"  ▸ {count} {noun} · F2 to expand")]
        fragments = [
            ("class:muted underline", f"  ▾ {count} {noun}", click(self.toggle)),
            ("class:muted", " · Esc to close"),
        ]
        if len(self.answers) > 1:
            fragments.extend([
                ("class:muted", f"  · answer {self.current + 1}/{len(self.answers)} "),
                ("class:accent", " ‹ ", click(lambda: self.move(-1))),
                ("class:accent", " › ", click(lambda: self.move(1))),
            ])
        return fragments

    def details(self):
        if not self.answers:
            return []

        def toggle(index):
            self.expanded.symmetric_difference_update({index})

        return rows(self.answers[self.current].refs, -1, self.expanded, toggle)


class CitationRows(FormattedTextControl):
    def __init__(self, panel):
        super().__init__(panel.details, show_cursor=False)
        self.panel = panel

    def mouse_handler(self, event):
        if event.event_type in (MouseEventType.SCROLL_UP, MouseEventType.SCROLL_DOWN):
            delta = 3 if event.event_type == MouseEventType.SCROLL_DOWN else -3
            pane = self.panel.pane
            pane.vertical_scroll = max(0, pane.vertical_scroll + delta)
            self.panel.height()  # Clamp to the available content.
            return None
        return super().mouse_handler(event)


def browse(answers: list[ConversationMessage]):
    from .prompt import STYLE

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

    def click_row(index):
        nonlocal selected
        selected = index
        expanded.symmetric_difference_update({index})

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
        lambda: rows(answers[current].refs, selected, expanded, click_row), focusable=True, show_cursor=False
    )
    help_text = "  Click or Enter toggle   ↑↓ select   Esc close"
    if len(answers) > 1:
        help_text += "   ←→ change answer"
    layout = HSplit([
        Window(FormattedTextControl(heading), height=1, style="class:accent"),
        Window(choices, wrap_lines=True, dont_extend_height=True),
        Window(FormattedTextControl(help_text), height=1, style="class:muted"),
    ])
    Application(layout=Layout(layout, focused_element=choices), key_bindings=keys,
                style=STYLE, erase_when_done=True, mouse_support=True).run()
