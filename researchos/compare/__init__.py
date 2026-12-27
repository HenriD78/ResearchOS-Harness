"""Scientific Comparison: compare one verified result from each of two papers."""

from pathlib import Path

from researchos.contracts import Plugin

from .rules import compare
from .skill import execute


def plugin() -> Plugin:
    return Plugin("compare", Path(__file__).with_name("SKILL.md"), {"compare": compare}, execute, version="1")
