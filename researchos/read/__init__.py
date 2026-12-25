"""Deep Paper Understanding: explain one paper with verified page citations."""

from pathlib import Path

from researchos.contracts import Plugin
from researchos.evidence import check_refs, passages

from .skill import execute, preview, preview_draft


def plugin(retriever=passages) -> Plugin:
    return Plugin("read", Path(__file__).with_name("SKILL.md"),
                  {"passages": retriever, "check_refs": check_refs}, execute, version="3",
                  preview=preview, preview_draft=preview_draft)
