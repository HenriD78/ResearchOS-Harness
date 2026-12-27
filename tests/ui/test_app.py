"""Tests for the Streamlit web UI helpers, CLI interoperability, and optional AppTest."""

from io import StringIO
from pathlib import Path
from unittest.mock import Mock

import pytest
from rich.console import Console

from researchos import discover
from researchos.bootstrap import build, build_cli
from researchos.core.config import Settings
from researchos.ui import app
from researchos.ui.cli import Terminal

ROOT = Path(__file__).parents[2]


def _console() -> Console:
    return Console(file=StringIO(), force_terminal=False, color_system=None, width=100)


def test_plan_run_trace_discover_flow_without_model_calls(tmp_path):
    model = Mock()
    settings = Settings(session_dir=tmp_path / "sessions")
    controller = build(
        settings,
        plugins=[discover.plugin(ROOT / "corpus")],
        model=model,
        workspace_pdfs=False,
    )
    sid = app.new_session_id()

    planned = app.plan_request(controller, sid, "Attention Is All You Need", mode="discover")
    assert planned.status == "planned"
    assert planned.plan is not None and planned.plan.mode == "discover"
    assert not any(e.kind == "tool" for e in planned.events)
    assert app.can_run_plan(planned) is True
    plan_view = app.extract_render_data(planned)
    assert plan_view["can_run"] is True
    assert plan_view["plan"]["allowed_tools"] == list(planned.plan.allowed_tools)

    done = app.run_request(controller, sid)
    assert done.status == "done"
    assert done.answer is not None
    assert done.answer.paper_ids == ["P01"]
    assert "Attention Is All You Need" in done.answer.markdown
    assert app.can_run_plan(done) is False

    traced = app.trace_session(controller, sid)
    assert [(e.kind, e.tool, e.outcome) for e in traced.events] == [
        ("planned", None, "discover awaits /run."),
        ("running", None, "Approved."),
        ("tool", "search", "ok"),
        ("done", None, "Completed."),
    ]
    view = app.extract_render_data(done, trace_reply=traced)
    assert view["status"] == "done"
    assert view["paper_ids"] == ["P01"]
    assert view["verdict"] is None
    assert view["citations"] == []
    assert [row["tool"] for row in view["trace"]] == ["-", "-", "search", "-"]
    model.generate.assert_not_called()


def test_cli_and_streamlit_share_sessions_and_traces(tmp_path):
    session_dir = tmp_path / "sessions"
    cli_controller = build_cli(Settings(session_dir=session_dir))
    cli = Terminal(cli_controller, _console())
    cli.activate("shared-cli-session")

    assert cli.dispatch("/research chain of thought reasoning")
    assert cli.latest.status == "planned"
    assert cli.dispatch("/run")
    assert cli.latest.status == "done"
    expected_ids = ["P11", "P02", "P04", "P03", "P08"]
    assert cli.latest.answer.paper_ids == expected_ids

    web_controller = app.build_controller(session_dir=session_dir)
    sessions = app.list_sessions(web_controller)
    assert [s.id for s in sessions] == ["shared-cli-session"]
    assert sessions[0].status == "done"

    resumed = app.resume_session(web_controller, "shared-cli-session")
    traced = app.trace_session(web_controller, "shared-cli-session")
    assert resumed.status == cli.latest.status == "done"
    assert resumed.answer == cli.latest.answer
    assert traced.events == cli.latest.events
    assert len(resumed.messages) >= 3

    view = app.extract_render_data(resumed, trace_reply=traced)
    assert view["paper_ids"] == expected_ids
    assert "Chain-of-Thought" in view["answer_markdown"]
    assert any(row["tool"] == "search" and row["outcome"] == "ok" for row in view["trace"])
    assert view["can_run"] is False


def test_cli_and_streamlit_demo_interoperability_preserves_citations_and_verdict(tmp_path):
    session_dir = tmp_path / "sessions"
    cli_controller = build_cli(Settings(session_dir=session_dir), demo=True)
    cli = Terminal(cli_controller, _console(), demo=True)
    cli.activate("demo-compare")

    assert cli.dispatch("/compare P01 P02 Compare retrieval accuracy")
    assert cli.dispatch("/run")
    assert cli.latest.status == "done"

    web_controller = app.build_controller(session_dir=session_dir, demo=True)
    assert [s.id for s in app.list_sessions(web_controller)] == ["demo-compare"]
    resumed = app.resume_session(web_controller, "demo-compare")
    traced = app.trace_session(web_controller, "demo-compare")
    view = app.extract_render_data(resumed, trace_reply=traced)

    assert view["status"] == "done"
    assert view["verdict"] == "incompatible"
    assert view["paper_ids"] == ["P01", "P02"]
    assert len(view["citations"]) == 2
    assert [c["paper_id"] for c in view["citations"]] == ["P01", "P02"]
    assert all(c["page"] == 1 and c["quote"] for c in view["citations"])
    assert any(row["tool"] == "compare" and row["outcome"] == "ok" for row in view["trace"])


def test_error_handling_for_missing_skill_and_invalid_plans(tmp_path):
    controller = app.build_controller(session_dir=tmp_path / "sessions")
    discovery_only = build(Settings(session_dir=tmp_path / "partial"), plugins=[discover.plugin()])

    missing = app.plan_request(
        discovery_only,
        "err-missing-skill",
        "Compare accuracy",
        mode="compare",
        paper_ids=["P01", "P02"],
    )
    assert missing.status == "error"
    assert "Missing compare" in missing.answer.markdown
    assert app.can_run_plan(missing) is False

    empty = app.plan_request(controller, "err-empty-question", "   ", mode="discover")
    assert empty.status == "needs_input"
    assert app.can_run_plan(empty) is False

    one_paper = app.plan_request(
        controller,
        "err-one-paper",
        "Compare accuracy",
        mode="compare",
        paper_ids=["P01"],
    )
    assert one_paper.status == "needs_input"
    assert app.can_run_plan(one_paper) is False


def test_skill_availability_and_paper_id_helpers(tmp_path):
    live = app.build_controller(session_dir=tmp_path / "live")
    assert app.skill_availability(live) == {"discover": True, "read": True, "compare": True}
    assert app.available_paper_ids(live, corpus_dir=ROOT / "corpus") == [f"P{i:02d}" for i in range(1, 13)]

    demo = app.build_controller(session_dir=tmp_path / "demo", demo=True)
    assert app.skill_availability(demo) == {"discover": True, "read": True, "compare": True}
    assert app.available_paper_ids(demo, demo=True) == ["P01", "P02"]

    assert app.parse_paper_ids(" P02, P01  P02 ") == ["P02", "P01"]
    assert app.parse_paper_ids(["P03", " P01 ", "P03", ""]) == ["P03", "P01"]


def test_streamlit_apptest_smoke():
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(ROOT / "researchos" / "ui" / "app.py"))
    at.run()
    assert not at.exception
