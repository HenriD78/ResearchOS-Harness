"""These tests must run even when the reading extra is absent."""

import subprocess
import sys

from examples.reading.demo import catalog
from researchos import read
from researchos.bootstrap import build
from researchos.contracts import Paper, Request
from researchos.core.config import Settings


def test_package_imports_without_pymupdf():
    code = "import sys; sys.modules['pymupdf'] = None; import researchos.read as r; r.plugin()"
    subprocess.run([sys.executable, "-c", code], check=True)


def test_missing_reader_reports_install_command(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "pymupdf", None)
    path = tmp_path / "paper.pdf"
    path.touch()
    paper = Paper(id="P01", title="Example", year=2025, abstract="", source_url="", pdf_path=path)
    harness = build(Settings(session_dir=tmp_path / "sessions"), plugins=[catalog(paper), read.plugin()])
    plan = harness.handle(Request(session_id="s", action="plan", question="/read P01 methods"))
    assert plan.status == "planned"
    reply = harness.handle(Request(session_id="s", action="run"))
    assert reply.status == "error"
    assert "PyMuPDF" in reply.answer.markdown and ".[reading]" in reply.answer.markdown
    assert [(e.tool, e.outcome) for e in reply.events if e.kind in ("model", "tool")] == [
        ("paper", "ok"), ("passages", "missing_dependency"),
    ]


def test_demo_missing_reader_shows_hint_without_traceback():
    code = "import sys; sys.modules['pymupdf'] = None; from examples.reading.demo import main; main()"
    result = subprocess.run([sys.executable, "-X", "utf8", "-c", code], capture_output=True, encoding="utf-8")
    assert result.returncode != 0
    assert "PyMuPDF" in result.stderr and ".[reading]" in result.stderr
    assert "Traceback" not in result.stderr
