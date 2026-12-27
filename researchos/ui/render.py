"""Terminal rendering. Never interpret client or model text as Rich markup."""

import re
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from rich import box
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from rich.tree import Tree

from researchos.contracts import Event, Plan, Ref, Reply, SessionTokens
from researchos.core.catalog import pdf_name
from researchos.core.config import Settings
from researchos.core.registry import PERMISSIONS, SIGNATURES, Registry
from researchos.core.workspace import STARTER_FILES

from .commands import COMMANDS

ACCENT = "bold #0d9488"
# Half-block terminal rendering of the slab R in docs/assets/researchos.svg.
LOGO = """  ▄▄▄▄▄▄▄▄▄▄▄▄▄▄
 █▀▀▀▀▀▀▀▀▀▀█████
 █▄▄   ▄▄▄▄   ███
 ███  ██ ███  ███
 ███   ▀██▀   ███
 ███   ▄▄▄    ▀██
 █▀▀   ▀███     █
 █▄▄▄▄▄▄█████▄▄▄█
  ▀▀▀▀▀▀▀▀▀▀▀▀▀▀"""
NAMES = {"read": "Paper reading", "discover": "Discovery", "compare": "Scientific comparison"}
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def clean(text: str) -> str:
    return CONTROL.sub("", text)


def display_id(paper_id: str) -> str:
    return clean(pdf_name(paper_id) or paper_id)


def short_path(path: Path) -> str:
    return clean(str(path).replace(str(Path.home()) + "/", "~/", 1))


def model_name(settings: Settings, demo: bool) -> str:
    if demo:
        return "Offline demo · synthetic papers"
    if settings.provider == "gemini":
        return f"Gemini · {settings.gemini_model}"
    return f"Ollama · {settings.ollama_model}"


def welcome(console: Console, settings: Settings, demo: bool):
    try:
        release = " v" + version("researchos-harness")
    except PackageNotFoundError:
        release = ""
    title = Text.assemble(("Research", "bold"), ("OS", ACCENT), (release, "dim"))
    info = Text("\n") if console.width >= 56 else Text()
    info.append_text(title)
    info.append("\n\n" + clean(model_name(settings, demo)), "yellow" if demo else "")
    path = short_path(settings.workspace_dir)
    available = console.width - (21 if console.width >= 56 else 1)
    if len(path) > available:
        path = "…" + path[-max(1, available - 1):]
    info.append("\n" + path + "\n\n", "dim")
    info.append("/help", ACCENT).append(" commands    ", "dim")
    info.append("/resume", ACCENT).append(" sessions", "dim")
    console.print()
    if console.width >= 56:
        header = Table.grid(padding=(0, 3))
        header.add_column(no_wrap=True)
        header.add_column()
        header.add_row(Text(LOGO, "bold"), info)
        console.print(header)
    else:
        console.print(Text(LOGO, "bold"))
        console.print(info)
    console.print()
    if demo:
        hint = "Try /read P01 accuracy or /compare P01 P02 accuracy, then press Enter."
    else:
        hint = "Select a PDF with /pdf paper.pdf. Discovery and comparison need their plugins."
    console.print(Text("  " + hint, "dim"))
    console.print()


def workspace_layout(console: Console, folder: Path):
    tree = Tree(Text(folder.as_posix() + "/", "dim"), guide_style="dim")
    tree.add(Text.assemble(("papers/", ACCENT), ("  Add PDFs here", "dim")))
    for path in STARTER_FILES:
        tree.add(Text(path))
    console.print(tree)


def usage(events: list[Event], settings: Settings) -> str:
    tools = sum(e.kind == "tool" for e in events)
    calls = sum(e.kind == "model" for e in events)
    return f"{tools}/{settings.max_tool_attempts} tools · {calls}/{settings.max_model_calls} model"


def token_count(tokens: SessionTokens) -> str:
    total = tokens.input_tokens + tokens.output_tokens
    if tokens.incomplete:
        return f"≥{total:,} tokens" if total else "tokens unknown"
    return f"{total:,} tokens"


def history_usage(tokens: SessionTokens, settings: Settings) -> str:
    size = tokens.history_tokens
    return f"history ~{size:,} ({size / settings.history_budget:.0%})"


def token_details(tokens: SessionTokens, settings: Settings) -> list[str]:
    lines = [f"Session total · {token_count(tokens)}"]
    if tokens.incomplete:
        known = []
        if tokens.input_tokens:
            known.append(f"{tokens.input_tokens:,} input")
        if tokens.output_tokens:
            known.append(f"{tokens.output_tokens:,} output")
        if known:
            lines.append("Reported tokens · " + " · ".join(known) + " (missing provider counts)")
        else:
            lines.append("The provider supplied no token counts.")
    else:
        lines.append(f"Usage · {tokens.input_tokens:,} input · {tokens.output_tokens:,} output")
    lines.append(f"Retained history · ~{tokens.history_tokens:,} / {settings.history_budget:,} tokens"
                 f" ({tokens.history_tokens / settings.history_budget:.0%} of compaction threshold)")
    return lines


def plan(console: Console, item: Plan, settings: Settings, *, interactive=False):
    grid = Table.grid(padding=(0, 2))
    grid.add_column(style="dim")
    grid.add_column()
    grid.add_row("Question", Text(clean(item.question)))
    if item.paper_ids:
        grid.add_row("Papers", Text(", ".join(map(display_id, item.paper_ids))))
    grid.add_row("Allowed", Text(", ".join(item.allowed_tools)))
    grid.add_row("Limits", f"{settings.max_tool_attempts} tool attempts · {settings.max_model_calls} model calls")
    console.print(Panel(grid, title=f"Plan · {NAMES[item.mode]}", title_align="left",
                        border_style="#0d9488", width=min(85, console.width)))
    if not interactive:
        console.print(Text.assemble(("  Enter", ACCENT), " to approve · ", ("N + Enter", ACCENT), " to revise."))


def duration(ms: float) -> str:
    if 0 < ms < 1:
        return "<1 ms"
    return f"{ms:.0f} ms" if ms < 1000 else f"{ms / 1000:.1f} s"


def retrieval_label(event: Event) -> str:
    info = event.retrieval
    if info is None:
        return ""
    label = (info.model or "EmbeddingGemma") if info.method == "embeddinggemma" else "BM25"
    if info.fallback_reason:
        label += f" (fallback: {info.fallback_reason.replace('_', ' ')})"
    if info.embedding_requests:
        label += f" · {info.embedding_requests} embedding request(s)"
    if info.query_count and info.query_count > 1:
        label += f" · {info.query_count} queries · {info.selected_count} excerpts"
        if info.section_count:
            label += f" · {info.section_count} sections"
        if info.estimated_evidence_tokens is not None:
            label += f" · ~{info.estimated_evidence_tokens} evidence tokens"
    return " · " + label


def trace(console: Console, reply: Reply):
    if not reply.events:
        console.print(Text(reply.answer.markdown if reply.answer else "No events.", "yellow"))
        return
    table = Table("Step", "Operation", "Outcome", "Elapsed", box=box.SIMPLE, header_style=ACCENT)
    for event in reply.events:
        label = event.tool or event.kind
        if event.path:
            label += " · " + event.path
        label += retrieval_label(event)
        if event.finish_reason:
            label += f" · {event.finish_reason}"
        table.add_row(str(event.step), Text(clean(label)), Text(clean(event.outcome)),
                      duration(event.elapsed_ms))
    console.print(table)


def citation(console: Console, index: int, ref: Ref):
    console.print(Text.assemble((f"  [{index}] ", ACCENT), display_id(ref.paper_id),
                                (f" · PDF page {ref.page}", "dim")))
    console.print(Text(f"      “{clean(ref.quote)}”"))


def answer(console: Console, content: str, refs: list[Ref], *, interactive_sources=False):
    body, separator, evidence = clean(content).rpartition("\n\n**Evidence**\n\n")
    if separator and refs:
        console.print(Markdown(body, hyperlinks=False))
        if tail := evidence.partition("\n\n")[2]:
            console.print(Text("  " + tail.strip("*"), "dim"))
        if not interactive_sources:
            noun = "citation" if len(refs) == 1 else "citations"
            console.print(Text(f"  {len(refs)} {noun} · /sources", "dim"))
        return
    console.print(Markdown(clean(content), hyperlinks=False))
    if refs and not interactive_sources:
        console.print(Text("\n  Evidence", "bold"))
        for index, ref in enumerate(refs, 1):
            citation(console, index, ref)


def result(console: Console, reply: Reply, settings: Settings, *, interactive_sources=False):
    if reply.status == "planned" and reply.plan:
        plan(console, reply.plan, settings, interactive=interactive_sources)
    if reply.answer:
        if reply.status == "done" or (reply.status == "insufficient" and reply.answer.paper_ids):
            label = "Insufficient paper evidence" if reply.status == "insufficient" else reply.answer.verdict or "Answer"
            console.print(Text(f"\n● {label.capitalize()}", "yellow" if reply.status == "insufficient" else ACCENT))
            if reply.plan and reply.plan.mode == "discover":
                console.print(Text("  " + " · ".join(map(display_id, reply.answer.paper_ids)), "dim"))
            answer(console, reply.answer.markdown, reply.answer.refs, interactive_sources=interactive_sources)
        else:
            style = "red" if reply.status == "error" else "yellow"
            console.print(Text("  " + clean(reply.answer.markdown), style))
            if reply.answer.markdown == "Select one paper ID to read.":
                console.print(Text("  Select a paper with /pdf paper.pdf or specify a paper ID.", "dim"))
    console.print()


def transcript(console: Console, reply: Reply, settings: Settings, *, interactive_sources=False):
    console.print(Text(f"\n  Conversation · {clean(reply.session_id)}", ACCENT))
    for index, message in enumerate(reply.messages):
        if message.role == "user":
            console.print(Text.assemble(("\n❯ ", ACCENT), clean(message.content)))
        elif message.content.startswith(("read · ", "compare · ", "discover · ")):
            if reply.status == "planned" and index == len(reply.messages) - 1:
                continue  # Show the actionable plan below, only once.
            ids = ", ".join(map(display_id, message.paper_ids))
            console.print(Text(clean(message.content) + (f"\nPapers: {ids}" if ids else ""), "dim"))
        elif index == len(reply.messages) - 1 and reply.answer:
            result(console, reply, settings, interactive_sources=interactive_sources)
        else:
            answer(console, message.content, message.refs, interactive_sources=interactive_sources)
    if reply.status == "planned" or not reply.messages:
        result(console, reply, settings, interactive_sources=interactive_sources)
    elif reply.answer and reply.messages[-1].role == "user":
        console.print(Text(clean(reply.answer.markdown), "yellow"))
    else:
        console.print(Text(f"  {reply.status} · {usage(reply.events, settings)}\n", "dim"))


def help_commands(console: Console):
    table = Table.grid(padding=(0, 3))
    table.add_column(style=ACCENT)
    table.add_column()
    for name, tip in COMMANDS.items():
        table.add_row(name, tip)
    console.print(table)
    console.print(Text("\n  Type / for suggestions · Tab complete · ↑↓ select or recall · Ctrl+O sessions · Ctrl+N new"
                       "\n  F2 toggle citations · Esc close · Ctrl+L clear · Ctrl+C cancel · Ctrl+D exit\n", "dim"))


def tools(console: Console, registry: Registry):
    table = Table("Tool", "Available to", box=box.SIMPLE, header_style=ACCENT)
    ready = {mode for mode, names in PERMISSIONS.items()
             if mode in registry.skills and set(names) <= registry.tools.keys()}
    for name in SIGNATURES:
        modes = [mode for mode, names in PERMISSIONS.items() if mode in ready and name in names]
        available = " · ".join(modes) if name in registry.tools else "Unavailable"
        table.add_row(name, Text(available, "dim" if name not in registry.tools else ""))
    console.print(table)
    console.print(Text("  Skills call tools only after approval.\n", "dim"))
