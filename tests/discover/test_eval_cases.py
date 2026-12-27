"""Validate S2 evaluation case files and their consistency with corpus/manifest.json."""

import csv
import json
from pathlib import Path

import pytest

from researchos.contracts import Request, ToolError
from researchos.discover.catalog import load_catalog, make_paper_tool
from researchos.discover.search import make_search_tool

ROOT = Path(__file__).parents[2]
DEV_PATH = ROOT / "evaluation" / "cases" / "S2" / "dev.jsonl"
TEST_PATH = ROOT / "evaluation" / "cases" / "S2" / "test.jsonl"
SCORES_PATH = ROOT / "evaluation" / "scores" / "S2.csv"
REQUIRED_KEYS = {"id", "request", "fixture", "actions", "expected", "required_evidence", "forbidden_actions"}


def _load_cases(path: Path) -> list[dict]:
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [json.loads(line) for line in lines]


def test_s2_jsonl_files_have_expected_counts_and_valid_schema():
    dev = _load_cases(DEV_PATH)
    test = _load_cases(TEST_PATH)
    assert len(dev) == 2
    assert len(test) == 5
    seen = set()
    for entry in dev + test:
        assert REQUIRED_KEYS <= entry.keys()
        assert entry["id"] not in seen
        seen.add(entry["id"])
        Request.model_validate(entry["request"])
        assert isinstance(entry["required_evidence"], list) and entry["required_evidence"]
        assert isinstance(entry["forbidden_actions"], list) and entry["forbidden_actions"]


def test_s2_cases_are_consistent_with_shipped_corpus():
    catalog = load_catalog(ROOT / "corpus")
    search = make_search_tool(catalog)
    paper = make_paper_tool(catalog)
    by_id = {entry["id"]: entry for entry in _load_cases(DEV_PATH) + _load_cases(TEST_PATH)}

    assert [p.id for p in search(query=by_id["S2-dev-01"]["request"]["question"], limit=5)] == [
        "P03", "P04", "P10", "P08", "P09"
    ]
    assert [p.id for p in search(query=by_id["S2-dev-02"]["request"]["question"], limit=5)] == [
        "P07", "P06", "P05", "P08", "P12"
    ]
    assert [p.id for p in search(query=by_id["S2-01"]["request"]["question"], limit=5)] == ["P01"]
    assert [p.id for p in search(query=by_id["S2-02"]["request"]["question"], limit=5)] == [
        "P11", "P02", "P04", "P03", "P08"
    ]
    assert [p.id for p in search(query=by_id["S2-05"]["request"]["question"], limit=5)] == []

    unknown_id = by_id["S2-04"]["request"]["paper_ids"][0]
    assert unknown_id not in catalog
    with pytest.raises(ToolError) as error:
        paper(paper_id=unknown_id)
    assert error.value.code == "NOT_FOUND"


def test_s2_scores_csv_matches_shared_schema():
    with SCORES_PATH.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
        header = rows[0].keys() if rows else ()
    assert list(header) == ["id", "system", "passed", "trace", "notes"]
    harness_rows = {row["id"]: row for row in rows if row["system"] == "harness"}
    assert set(harness_rows) == {"S2-dev-01", "S2-dev-02", "S2-01", "S2-02", "S2-03", "S2-04", "S2-05"}
    assert all(row["passed"] == "true" and row["trace"] for row in harness_rows.values())
