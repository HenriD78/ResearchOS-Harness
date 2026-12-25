"""Existing fixture imports shared by examples, tests and the installed offline CLI."""

from pathlib import Path

from researchos.demo.fixtures import PAPERS, comparison, discover, evidence, plugins, read

HERE = Path(__file__).parent

__all__ = ["HERE", "PAPERS", "comparison", "discover", "evidence", "plugins", "read"]
