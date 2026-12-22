"""Write each completed attempt immediately so earlier results survive interruptions."""

import csv
import json
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path


SUMMARY_FIELDS = (
    "id", "category", "status", "model", "prompt_version", "timestamp",
    "latency_ms", "input_tokens", "output_tokens", "done_reason", "error",
)


@contextmanager
def result_files(root: Path, experiment: str):
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
    directory = root / f"{experiment}_{stamp}"
    directory.mkdir(parents=True)
    with (
        (directory / "results.jsonl").open("x", encoding="utf-8") as log,
        (directory / "summary.csv").open("x", encoding="utf-8", newline="") as summary,
    ):
        writer = csv.DictWriter(summary, fieldnames=SUMMARY_FIELDS, extrasaction="ignore")
        writer.writeheader()

        def save(record: dict) -> None:
            log.write(json.dumps(record, ensure_ascii=False) + "\n")
            log.flush()
            writer.writerow(record)
            summary.flush()

        yield directory, save
