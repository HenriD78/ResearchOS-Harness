"""Translate terminal input to the four public request actions."""

from researchos.contracts import Request
from researchos.core.router import SHORTCUTS

COMMANDS = {
    "/research": "Find papers by topic",
    "/read": "Ask about a paper",
    "/compare": "Compare two papers, e.g. P01 P02 accuracy",
    "/workspace new": "Create a workspace and start a conversation, e.g. /workspace new Transformers",
    "/workspace open": "Open a named workspace, e.g. /workspace open Transformers",
    "/list": "Show known workspaces",
    "/list papers": "List papers in the active workspace",
    "/list workspaces": "List known workspaces",
    "/pdf": "Select a workspace PDF for your next question",
    "/plan": "Plan a research question",
    "/run": "Approve the displayed plan or continue an interrupted run",
    "/trace": "Inspect the latest plan's events",
    "/sources": "Browse citations or show one excerpt with /sources 2",
    "/new": "Start a conversation, optionally named, e.g. /new Reading notes",
    "/resume": "Switch conversations by picker or ID",
    "/sessions": "Browse conversations",
    "/continue": "Resume the most recently active conversation",
    "/tools": "List registered tools and missing integrations",
    "/status": "Show session tokens, retained history, workspace and model",
    "/clear": "Clear the terminal, keeping the conversation",
    "/reset": "Erase sessions, workspace records and all managed workspace files",
    "/help": "Show commands and shortcuts",
    "/exit": "Quit ResearchOS",
}

QUESTION_STARTERS = {
    "/read": ("What is the main contribution?", "How was the experiment designed?",
              "What are the limitations?"),
    "/compare": ("Compare the evaluation protocols", "Compare the reported results",
                 "Can the results be compared directly?"),
    "/research": ("Find papers on ", "Find papers comparing ", "Find papers that evaluate "),
    "/plan": ("Summarize the main findings", "Find papers about ", "Compare the experimental methods"),
}


def parse(line: str) -> tuple[str, str]:
    line = line.strip()
    if not line.startswith("/"):
        return "/plan", line
    parts = line.split(maxsplit=1)
    command = parts[0].lower()
    if command == "/workspace":
        parts = line.split(maxsplit=2)
        if len(parts) != 3 or parts[1].lower() not in ("new", "open"):
            raise ValueError("Use /workspace new <name> or /workspace open <name>.")
        name = parts[2]
        if name[0] in ("'", '"') and name[-1] == name[0]:
            name = name[1:-1].strip()
        return f"/workspace {parts[1].lower()}", name
    if command not in COMMANDS:
        raise ValueError("Unknown command. Type /help to see commands.")
    arg = parts[1] if len(parts) == 2 else ""
    if command == "/list":
        arg = arg.casefold()
        if arg not in ("", "workspaces", "papers"):
            raise ValueError("Use /list for workspaces or /list papers for the active workspace.")
        return command, arg
    if arg and command not in {*SHORTCUTS, "/plan", "/pdf", "/new", "/resume", "/sources"}:
        raise ValueError(f"{command} takes no arguments.")
    return command, arg


def request(sid: str, command: str, arg: str, pdf: str | None = None) -> Request:
    if command in ("/run", "/trace", "/resume"):
        return Request(session_id=sid, action=command[1:])
    mode = SHORTCUTS.get(command)
    return Request(session_id=sid, action="plan", mode=mode, question=arg,
                   paper_ids=[pdf] if pdf and mode in (None, "read") else [])
