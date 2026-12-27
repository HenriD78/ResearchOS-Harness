"""Streamlit web client for ResearchOS.

Run with:
    streamlit run researchos/ui/app.py
    streamlit run researchos/ui/app.py -- --demo
    streamlit run researchos/ui/app.py -- --workspace path/to/folder --session-dir path/to/sessions

All research operations go exclusively through Controller.handle(Request).
A Streamlit rerender never approves or executes a plan.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any
from uuid import uuid4

from researchos.bootstrap import build_cli
from researchos.contracts import Event, Mode, Reply, Request
from researchos.core.config import Settings
from researchos.core.controller import Controller
from researchos.core.registry import PERMISSIONS
from researchos.core.sessions import SessionInfo

MODE_LABELS: dict[Mode, str] = {
    "discover": "Research & Discovery (/research)",
    "read": "Deep Paper Understanding (/read)",
    "compare": "Scientific Comparison (/compare)",
}
STATUS_LABELS: dict[str, str] = {
    "planned": "Planned (awaiting approval)",
    "needs_input": "Needs input",
    "done": "Done",
    "insufficient": "Insufficient evidence",
    "error": "Error",
}


def new_session_id() -> str:
    """Generate a short session ID matching the CLI convention."""
    return uuid4().hex[:12]


def build_controller(
    *,
    settings: Settings | None = None,
    workspace: Path | str | None = None,
    session_dir: Path | str | None = None,
    demo: bool = False,
) -> Controller:
    """Build the same controller and session store used by researchos.ui.cli."""
    base = Settings.model_validate(settings) if settings is not None else Settings.load()
    if session_dir is not None:
        base = base.model_copy(update={"session_dir": Path(session_dir)})
    folder = Path(workspace) if workspace is not None else None
    return build_cli(base, workspace=folder, demo=demo)


def list_sessions(controller: Controller) -> list[SessionInfo]:
    """List saved sessions in the active workspace, newest first."""
    return controller.list_sessions()


def skill_availability(controller: Controller) -> dict[Mode, bool]:
    """Report which v1 skills have all required tools registered."""
    return {
        mode: mode in controller.registry.skills
        and set(tools) <= set(controller.registry.tools)
        for mode, tools in PERMISSIONS.items()
    }


def parse_paper_ids(raw: str | list[str] | tuple[str, ...]) -> list[str]:
    """Normalize paper IDs from free text or selections while preserving order."""
    if isinstance(raw, str):
        parts = [token.strip() for chunk in raw.split(",") for token in chunk.split()]
    else:
        parts = [str(item).strip() for item in raw]
    return list(dict.fromkeys(part for part in parts if part))


def available_paper_ids(
    controller: Controller,
    *,
    demo: bool = False,
    reply: Reply | None = None,
    corpus_dir: Path = Path("corpus"),
) -> list[str]:
    """Collect selectable paper IDs for the UI without executing any research tools."""
    ids: list[str] = []
    if demo:
        ids.extend(("P01", "P02"))
    else:
        manifest = corpus_dir / "manifest.json"
        if manifest.is_file():
            try:
                data = json.loads(manifest.read_text(encoding="utf-8"))
                entries = data.get("papers") if isinstance(data, dict) else data
                if isinstance(entries, list):
                    for entry in entries:
                        if isinstance(entry, dict) and isinstance(entry.get("id"), str) and entry["id"].strip():
                            ids.append(entry["id"].strip())
            except (OSError, ValueError):
                pass
    if reply is not None:
        if reply.plan:
            ids.extend(reply.plan.paper_ids)
        if reply.answer:
            ids.extend(reply.answer.paper_ids)
        for message in reply.messages:
            ids.extend(message.paper_ids)
    return list(dict.fromkeys(ids))


def build_plan_request(
    session_id: str,
    question: str,
    *,
    mode: Mode | None = None,
    paper_ids: str | list[str] | tuple[str, ...] = (),
) -> Request:
    """Create a v1 plan Request without running any research tool."""
    return Request(
        session_id=session_id,
        action="plan",
        question=question.strip(),
        mode=mode,
        paper_ids=parse_paper_ids(paper_ids),
    )


def plan_request(
    controller: Controller,
    session_id: str,
    question: str,
    *,
    mode: Mode | None = None,
    paper_ids: str | list[str] | tuple[str, ...] = (),
) -> Reply:
    """Submit a planning request through the shared controller."""
    request = build_plan_request(session_id, question, mode=mode, paper_ids=paper_ids)
    return controller.handle(request)


def run_request(controller: Controller, session_id: str) -> Reply:
    """Approve and execute the current pending plan through the shared controller."""
    return controller.handle(Request(session_id=session_id, action="run"))


def resume_session(controller: Controller, session_id: str) -> Reply:
    """Load the full transcript, latest plan, answer and events in read-only mode."""
    return controller.handle(Request(session_id=session_id, action="resume"))


def trace_session(controller: Controller, session_id: str) -> Reply:
    """Load the latest plan's ordered event trace in read-only mode."""
    return controller.handle(Request(session_id=session_id, action="trace"))


def can_run_plan(reply: Reply | None) -> bool:
    """Only an explicitly planned reply may enable the approval button."""
    return bool(reply is not None and reply.status == "planned" and reply.plan is not None)


def _event_details(event: Event) -> str:
    parts: list[str] = []
    if event.path:
        parts.append(f"path={event.path}")
    if event.retrieval is not None:
        info = event.retrieval
        label = info.model if info.method == "embeddinggemma" and info.model else info.method
        if info.fallback_reason:
            label += f" (fallback: {info.fallback_reason})"
        if info.selected_count is not None:
            label += f", {info.selected_count} excerpts"
        parts.append(f"retrieval={label}")
    if event.input_tokens is not None or event.output_tokens is not None:
        parts.append(f"tokens={event.input_tokens or 0} in / {event.output_tokens or 0} out")
    if event.finish_reason:
        parts.append(f"finish={event.finish_reason}")
    return "; ".join(parts)


def extract_render_data(reply: Reply | None, *, trace_reply: Reply | None = None) -> dict[str, Any]:
    """Project a controller Reply into plain data structures for rendering and testing."""
    if reply is None:
        return {
            "status": None,
            "status_label": "New session",
            "plan": None,
            "can_run": False,
            "answer_markdown": "",
            "paper_ids": [],
            "verdict": None,
            "citations": [],
            "trace": [],
            "messages": [],
            "tokens": None,
        }

    plan_data = None
    if reply.plan is not None:
        plan_data = {
            "mode": reply.plan.mode,
            "question": reply.plan.question,
            "paper_ids": list(reply.plan.paper_ids),
            "allowed_tools": list(reply.plan.allowed_tools),
        }

    answer = reply.answer
    citations = [
        {
            "index": index,
            "paper_id": ref.paper_id,
            "passage_id": ref.passage_id,
            "page": ref.page,
            "quote": ref.quote,
        }
        for index, ref in enumerate(answer.refs if answer else [], 1)
    ]

    events = trace_reply.events if (trace_reply is not None and trace_reply.events) else reply.events
    trace_rows = [
        {
            "step": event.step,
            "kind": event.kind,
            "tool": event.tool or "-",
            "outcome": event.outcome,
            "elapsed_ms": event.elapsed_ms,
            "details": _event_details(event),
        }
        for event in events
    ]

    return {
        "status": reply.status,
        "status_label": STATUS_LABELS.get(reply.status, reply.status),
        "plan": plan_data,
        "can_run": can_run_plan(reply),
        "answer_markdown": answer.markdown if answer else "",
        "paper_ids": list(answer.paper_ids) if answer else [],
        "verdict": answer.verdict if answer else None,
        "citations": citations,
        "trace": trace_rows,
        "messages": list(reply.messages),
        "tokens": reply.tokens,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--workspace", type=Path, default=None)
    parser.add_argument("--session-dir", type=Path, default=None)
    parser.add_argument("--demo", action="store_true", default=False)
    args, _ = parser.parse_known_args(argv)
    return args


def _render_citations(st, citations: list[dict[str, Any]]) -> None:
    if not citations:
        return
    st.subheader("Citations / Evidence")
    for item in citations:
        st.markdown(f"**[{item['index']}] {item['paper_id']}** — PDF page {item['page']} (`{item['passage_id']}`)")
        st.markdown(f"> {item['quote']}")


def _render_trace(st, trace_rows: list[dict[str, Any]]) -> None:
    with st.expander("Session Trace (/trace)", expanded=False):
        if not trace_rows:
            st.caption("No trace events recorded for this session yet.")
            return
        st.dataframe(trace_rows, use_container_width=True, hide_index=True)


def main(argv: list[str] | None = None) -> None:
    try:
        import streamlit as st
    except ModuleNotFoundError as exc:
        raise SystemExit(
            "Streamlit is required to launch the web UI. Install it with: python -m pip install streamlit"
        ) from exc

    args = parse_args(argv if argv is not None else sys.argv[1:])
    st.set_page_config(page_title="ResearchOS", layout="wide")
    st.title("ResearchOS")
    st.caption("Review the plan, approve the allowed tools, and inspect every trace and citation.")

    if "demo_mode" not in st.session_state:
        st.session_state["demo_mode"] = bool(args.demo)
    if "active_demo_mode" not in st.session_state:
        st.session_state["active_demo_mode"] = bool(st.session_state["demo_mode"])
    if "session_id" not in st.session_state:
        st.session_state["session_id"] = new_session_id()
    if "reply" not in st.session_state:
        st.session_state["reply"] = None

    with st.sidebar:
        st.header("Workspace & Sessions")
        demo = st.checkbox("Offline demo mode (synthetic P01/P02)", key="demo_mode")
        if demo != st.session_state["active_demo_mode"]:
            st.session_state["active_demo_mode"] = demo
            st.session_state["session_id"] = new_session_id()
            st.session_state["reply"] = None
        controller = build_controller(
            workspace=args.workspace,
            session_dir=args.session_dir,
            demo=demo,
        )
        st.caption(f"Workspace: `{controller.settings.workspace_dir}`")
        st.caption(f"Session store: `{controller.settings.session_dir}`")

        st.subheader("Available Skills")
        for mode, ready in skill_availability(controller).items():
            badge = "Ready" if ready else "Unavailable"
            st.markdown(f"- **{mode}**: {badge}")

        st.divider()
        if st.button("New session", use_container_width=True):
            st.session_state["session_id"] = new_session_id()
            st.session_state["reply"] = None
            st.rerun()

        saved_sessions = list_sessions(controller)
        current_sid: str = st.session_state["session_id"]
        known_ids = [item.id for item in saved_sessions]
        labels = {
            item.id: f"{item.id} · {item.status} · {item.title[:42]}"
            for item in saved_sessions
        }
        options = [current_sid] + [sid for sid in known_ids if sid != current_sid]
        labels.setdefault(current_sid, f"{current_sid} · new")

        selected_sid = st.selectbox(
            "Session",
            options=options,
            index=0,
            format_func=lambda sid: labels.get(sid, sid),
        )
        if selected_sid != current_sid:
            st.session_state["session_id"] = selected_sid
            st.session_state["reply"] = (
                resume_session(controller, selected_sid) if selected_sid in known_ids else None
            )
            st.rerun()
        elif st.session_state["reply"] is None and current_sid in known_ids:
            st.session_state["reply"] = resume_session(controller, current_sid)

        current_reply: Reply | None = st.session_state["reply"]
        if current_reply is not None and current_reply.tokens is not None:
            tokens = current_reply.tokens
            total = tokens.input_tokens + tokens.output_tokens
            prefix = "≥" if tokens.incomplete else ""
            st.divider()
            st.caption(f"Session tokens: {prefix}{total:,} ({tokens.input_tokens:,} in / {tokens.output_tokens:,} out)")
            st.caption(f"Retained history: ~{tokens.history_tokens:,} / {controller.settings.history_budget:,} tokens")

    current_sid = st.session_state["session_id"]
    current_reply = st.session_state["reply"]

    st.subheader("Research Request")
    mode_options: list[Mode | None] = [None, "discover", "read", "compare"]
    selected_mode = st.selectbox(
        "Mode",
        options=mode_options,
        format_func=lambda m: "Auto (use /research, /read, /compare or routing)" if m is None else MODE_LABELS[m],
    )
    question = st.text_input(
        "Question",
        placeholder="Ask a research question or prefix with /research, /read, or /compare",
    )

    known_papers = available_paper_ids(controller, demo=demo, reply=current_reply)
    col_pick, col_free = st.columns(2)
    with col_pick:
        picked_ids = st.multiselect("Paper IDs (optional)", options=known_papers)
    with col_free:
        extra_ids = st.text_input("Additional paper IDs (optional)", placeholder="e.g. P01, P02")
    combined_paper_ids = parse_paper_ids([*picked_ids, *parse_paper_ids(extra_ids)])

    plan_col, run_col = st.columns(2)
    with plan_col:
        if st.button("Plan", type="primary", use_container_width=True):
            st.session_state["reply"] = plan_request(
                controller,
                current_sid,
                question,
                mode=selected_mode,
                paper_ids=combined_paper_ids,
            )
            st.rerun()

    current_reply = st.session_state["reply"]
    with run_col:
        if st.button(
            "Run approved plan",
            disabled=not can_run_plan(current_reply),
            use_container_width=True,
        ):
            st.session_state["reply"] = run_request(controller, current_sid)
            st.rerun()

    current_reply = st.session_state["reply"]
    trace_reply = (
        trace_session(controller, current_sid)
        if current_reply is not None and current_sid in {s.id for s in list_sessions(controller)}
        else None
    )
    view = extract_render_data(current_reply, trace_reply=trace_reply)

    if view["status"] is None:
        st.info("Submit a question and click **Plan** to inspect the proposed skill and allowed tools.")
        return

    st.divider()
    header_cols = st.columns(2)
    with header_cols[0]:
        st.markdown(f"**Status:** `{view['status']}` — {view['status_label']}")
    with header_cols[1]:
        if view["verdict"] is not None:
            st.markdown(f"**Verdict:** `{view['verdict']}`")

    if view["plan"] is not None:
        plan_info = view["plan"]
        st.subheader("Current Plan")
        st.markdown(
            f"- **Mode:** `{plan_info['mode']}`\n"
            f"- **Question:** {plan_info['question']}\n"
            f"- **Paper IDs:** {', '.join(plan_info['paper_ids']) or 'None'}\n"
            f"- **Allowed tools:** {', '.join(f'`{t}`' for t in plan_info['allowed_tools'])}\n"
            f"- **Limits:** {controller.settings.max_tool_attempts} tool attempts · "
            f"{controller.settings.max_model_calls} model calls · "
            f"{controller.settings.max_retries} retry"
        )
        if view["can_run"]:
            st.info("No research tools have executed yet. Click **Run approved plan** to approve and execute.")

    if view["answer_markdown"]:
        st.subheader("Result")
        if view["status"] == "error":
            st.error(view["answer_markdown"])
        elif view["status"] in ("needs_input", "insufficient"):
            st.warning(view["answer_markdown"])
        else:
            st.markdown(view["answer_markdown"])
        if view["paper_ids"]:
            st.caption(f"Returned paper IDs: {', '.join(view['paper_ids'])}")

    _render_citations(st, view["citations"])

    if view["messages"]:
        with st.expander(f"Conversation History ({len(view['messages'])} messages)", expanded=False):
            for msg in view["messages"]:
                st.markdown(f"**{msg.role}** (`{msg.timestamp.isoformat()}`)")
                st.markdown(msg.content)

    _render_trace(st, view["trace"])


if __name__ == "__main__":
    main()
