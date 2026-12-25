"""One transient Rich display per request. The final Reply replaces the entire display."""

from time import monotonic

from rich.console import Console, Group
from rich.live import Live
from rich.spinner import Spinner
from rich.text import Text

from researchos.contracts import Event
from researchos.core.config import Settings
from researchos.core.events import LiveEvent
from researchos.core.history import CHARS_PER_TOKEN

from .render import ACCENT, clean, duration, retrieval_label, usage

ACTIVITY = {
    "paper": "Loading paper", "search": "Searching papers", "passages": "Finding relevant passages",
    "compare": "Comparing experiments", "check_refs": "Checking citations",
    "read": "Reading", "write": "Writing", "edit": "Editing",
    "routing": "Understanding your request", "compaction": "Summarizing earlier turns",
    "skill": "Analyzing evidence",
}


class Activity:
    def __init__(self, console: Console, settings: Settings, planning: bool, prior: list[Event]):
        self.console = console
        self.settings = settings
        self.events = {} if planning else {e.step: e for e in prior}
        self.label = "Preparing plan" if planning else "Opening plan"
        self.started = monotonic()
        self.spinner = Spinner("dots", style=ACCENT)
        self.rows = []
        self.previous = None
        self.repeat = 0
        self.elapsed = 0.0
        self.claims = []
        self.refs = []
        self.draft = ""
        self.compact = False
        self.received = 0
        self.live = Live(console=console, get_renderable=self.frame, refresh_per_second=10,
                         transient=True, redirect_stdout=False, redirect_stderr=False)

    def __enter__(self):
        if self.console.is_interactive:
            self.live.start(refresh=True)
        return self

    def __exit__(self, *exc):
        self.claims.clear()
        self.draft = ""
        if self.live.is_started:
            self.live.stop()
        if self.compact and self.rows:
            elapsed = sum(e.elapsed_ms for e in self.events.values() if e.kind in ("model", "tool"))
            self.console.print(Text(f"  ✓ Sources checked · {duration(elapsed)} · /trace for details", "dim"))
            return
        for row in self.rows:
            self.console.print(row)

    def frame(self):
        elapsed = monotonic() - self.started
        estimated = (self.received + CHARS_PER_TOKEN - 1) // CHARS_PER_TOKEN
        detail = f" · ~{estimated:,} output tokens" if self.received else ""
        self.spinner.update(text=Text.assemble(self.label + "…", (f"  {elapsed:.1f} s{detail}", "dim")))
        footer = Text("  " + usage(list(self.events.values()), self.settings) + "  ·  Ctrl+C cancel", "dim")
        if self.claims or self.draft:
            draft = [Text.assemble("  " + self.draft, ("▏", ACCENT))] if self.draft else []
            return Group(self.spinner, *self.claims, *draft, footer)
        return Group(*self.rows[-5:], self.spinner, footer)

    def __call__(self, update: LiveEvent):
        event = update.event
        if update.kind == "model_progress":
            self.received = update.count
            self.draft = clean(update.draft)
            if self.draft:
                self.label = "Drafting answer"
            return
        if update.kind == "claim_verified":
            ref = update.ref
            if ref not in self.refs:
                self.refs.append(ref)
            self.draft = ""
            self.claims.append(Text.assemble("  " + clean(update.statement),
                                             (f" [{self.refs.index(ref) + 1}]", "dim")))
        elif update.kind in ("model_start", "tool_start"):
            if update.kind == "model_start":
                self.claims.clear()
                self.refs.clear()
                self.draft = ""
            self.events[event.step] = event
            self.label = ACTIVITY.get(event.tool or update.purpose, "Working")
            if event.path:
                self.label += " " + clean(event.path)
            self.started = monotonic()
            self.received = 0
        elif update.kind in ("model_end", "tool_end", "blocked"):
            self.draft = ""
            self.events[event.step] = event
            ok = event.outcome == "ok"
            label = event.tool or ACTIVITY[update.purpose]
            if event.path:
                label += " · " + clean(event.path)
            label += clean(retrieval_label(event))
            if update.count is not None:
                label += f" · {update.count} result" + ("" if update.count == 1 else "s")
            if not ok:
                label += " · " + clean(event.outcome)
            # Collapse adjacent successes in the display only. /trace keeps every attempt.
            if ok and label == self.previous:
                self.repeat += 1
                self.elapsed += event.elapsed_ms
                self.rows.pop()
            else:
                self.repeat, self.elapsed = 1, event.elapsed_ms
            self.previous = label if ok else None
            mark = ("  ✓ ", "green") if ok else ("  ! ", "yellow")
            suffix = f" ×{self.repeat}" if self.repeat > 1 else ""
            self.rows.append(Text.assemble(mark, label + suffix, ("  " + duration(self.elapsed), "dim")))
            self.label, self.received = "Validating", 0
        elif update.kind == "retry":
            self.rows.append(Text(f"  ↻ Retrying {event.tool} after {event.outcome}", "yellow"))
        elif update.kind == "checkpoint_reused":
            self.previous = None
            self.rows.append(Text(f"  ↳ Restored {event.tool or 'model'} checkpoint"
                                  + clean(retrieval_label(event)), "dim"))
        elif update.kind in ("plan_ready", "run_end"):
            self.claims.clear()
            self.draft = ""
            return
        if self.live.is_started:
            self.live.refresh()
