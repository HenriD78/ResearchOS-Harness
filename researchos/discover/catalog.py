"""Trusted local paper catalog loaded from corpus/manifest.json."""

import json
from collections.abc import Callable, Mapping
from pathlib import Path

from researchos.contracts import Paper, ToolError

DEFAULT_CORPUS = Path("corpus")
MANIFEST = "manifest.json"


def _pdf_path(corpus_dir: Path, value) -> Path:
    """Resolve a catalog path against the corpus. Never accept a path outside it."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Each catalog entry needs a relative pdf_path.")
    relative = Path(value)
    if relative.is_absolute() or relative.drive:
        raise ValueError(f"pdf_path must be relative to the corpus: {value!r}")
    path = corpus_dir / relative
    if not path.resolve().is_relative_to(corpus_dir.resolve()):
        raise ValueError(f"pdf_path escapes the corpus directory: {value!r}")
    return path


def load_catalog(corpus_dir: Path = DEFAULT_CORPUS) -> dict[str, Paper]:
    """Return papers keyed by ID, in manifest order. The first entry for an ID wins.

    A missing manifest yields an empty catalog so the application can start before
    the corpus is installed. A malformed manifest raises ValueError.
    """
    path = Path(corpus_dir) / MANIFEST
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{path}: invalid JSON manifest") from exc
    entries = data.get("papers") if isinstance(data, dict) else data
    if not isinstance(entries, list):
        raise ValueError(f"{path}: expected a list of papers")
    catalog: dict[str, Paper] = {}
    for index, entry in enumerate(entries, 1):
        if not isinstance(entry, dict):
            raise ValueError(f"{path}: entry {index} is not an object")
        paper = Paper.model_validate({**entry, "pdf_path": _pdf_path(Path(corpus_dir), entry.get("pdf_path"))})
        catalog.setdefault(paper.id, paper)
    return catalog


def make_paper_tool(catalog: Mapping[str, Paper]) -> Callable[[str], Paper]:
    def paper(paper_id: str) -> Paper:
        try:
            return catalog[paper_id]
        except KeyError:
            raise ToolError("NOT_FOUND") from None

    return paper
