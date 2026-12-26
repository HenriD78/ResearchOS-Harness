"""Run from the root with python -m examples.v1.demo. No network or real papers."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from researchos.bootstrap import build
from researchos.contracts import Request
from researchos.core.config import Settings

from .fixtures import HERE, plugins


def main():
    request = Request.model_validate_json((HERE / "request.json").read_text(encoding="utf-8"))
    with TemporaryDirectory() as root:
        harness = build(Settings(session_dir=Path(root)), plugins=plugins())
        for req in (request, Request(session_id=request.session_id, action="run")):
            reply = harness.handle(req)
            print(json.dumps(reply.model_dump(mode="json", exclude_none=True), indent=2))
        if reply.status != "done":
            raise SystemExit(1)


if __name__ == "__main__":
    main()
