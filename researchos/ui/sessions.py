"""Searchable inline session picker. All data comes from the controller."""

from datetime import UTC, datetime

from prompt_toolkit.application import Application, get_app
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import HSplit, Layout, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.widgets import TextArea

from researchos.core.sessions import SessionInfo

from .prompt import STYLE
from .render import clean


def age(session: SessionInfo):
    seconds = (datetime.now(UTC) - session.updated).total_seconds()
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{int(seconds / 60)}m ago"
    if seconds < 86400:
        return f"{int(seconds / 3600)}h ago"
    return f"{int(seconds / 86400)}d ago"


def matches(items: list[SessionInfo], query: str):
    return [s for s in items if query.casefold() in f"{s.id} {s.title}".casefold()]


def pick(items: list[SessionInfo], current: str) -> str | None:
    search = TextArea(prompt="  Search  › ", multiline=False)
    keys = KeyBindings()
    cursor = 0

    def reset(_):
        nonlocal cursor
        cursor = 0

    search.buffer.on_text_changed += reset

    @keys.add("up")
    @keys.add("down")
    def move(event):
        nonlocal cursor
        size = len(matches(items, search.text))
        if size:
            cursor = (cursor + (1 if event.key_sequence[0].key == "down" else -1)) % size

    @keys.add("enter", eager=True)
    def open_session(event):
        found = matches(items, search.text)
        if found:
            event.app.exit(result=found[cursor].id)

    @keys.add("escape")
    @keys.add("c-c")
    @keys.add("c-d")
    def close(event):
        event.app.exit(result=None)

    def choices():
        found = matches(items, search.text)
        if not found:
            return [("class:muted", "  No matching conversations")]
        rows = []
        start = max(0, cursor - 5)
        for i, session in enumerate(found[start:start + 6], start):
            marker = " •" if session.id == current else ""
            details = f"  ·  {session.id}{marker}  ·  {session.status}  ·  {age(session)}"
            width = max(15, get_app().output.get_size().columns - len(details) - 4)
            title = session.title
            if len(title) > width:
                title = title[:width - 1] + "…"
            rows.append(("class:accent" if i == cursor else "",
                         (" ❯ " if i == cursor else "   ") + clean(title).ljust(width)))
            rows.append(("class:muted", clean(details) + "\n"))
        return rows

    layout = HSplit([
        Window(FormattedTextControl("  Conversations"), height=1, style="class:accent"),
        search,
        Window(FormattedTextControl(choices), height=min(6, len(items)), wrap_lines=False),
        Window(FormattedTextControl("  ↑↓ move   Enter open   Esc cancel"), height=1, style="class:muted"),
    ])
    return Application(layout=Layout(layout, focused_element=search), key_bindings=keys,
                       style=STYLE, erase_when_done=True).run()
