# ResearchOS v1 · Student 1

Use Python 3.12 from the repository root. The minimal local install requires Pydantic v2.
The lock file captures the full development environment, including the optional Gemini SDK
and PyMuPDF. Use `.[reading,test]` instead of `.[test]` below to include the PDF tests.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -c requirements.lock -e '.[test]'
python -m examples.v1.demo
python -m pytest -q
```

For the complete pinned environment, install `python -m pip install -r requirements.lock`
and then `python -m pip install --no-build-isolation --no-deps -e .`.

The demo uses a temporary JSONL conversation, fixture tools and synthetic scores. It prints
the plan and the reply for a scripted approval. It runs offline. The expected trace has
two paper lookups, two retrievals, one citation check and one comparison. Different
splits prevent ranking. Run the tests to see the matched and missing evidence variants.

## Client API

```python
from researchos.bootstrap import handle
from researchos.contracts import Request

reply = handle(Request(session_id="study-1", action="plan",
                       question="Compare retrieval accuracy", mode="compare",
                       paper_ids=["P01", "P02"]))
```

Show the plan and wait for confirmation. On approval, call
`handle(Request(session_id="study-1", action="run"))`. A run request carries
only the session ID and action. Use one client to approve a given session's
latest plan. A new plan replaces that pending approval, even when it needs
clarification. Send the complete revised question and IDs with another plan request.

- `/research`, `/read` and `/compare` can prefix a plan question. Clients may also supply
  the mode and IDs separately. Use explicit IDs for catalogs outside the P01 convention.
- `needs_input` returns the clarification in `answer.markdown`. Show the same field for
  `error` and `insufficient`. On `done`, show the answer, refs and optional verdict.
- `resume` and `trace` return the latest plan, answer and ordered events without execution.
  A completed run returns the stored reply. A running or interrupted plan reports
  `planned` with an incomplete-execution message. A live writer blocks duplicate execution.
- On interruption, explicitly approve continuation with `run`. The skill restarts from
  its first line. Matching completed calls replay from the JSONL file. An unfinished call may
  be issued again within the remaining budgets. Only use read-only, repeatable tools.
  A signature mismatch requires a new plan. Restart the process after changing config or skills.
- Give independent trials separate session IDs. Tool and model events count physical attempts.
  A blocked operation has its own event. Phase timings cover the current request, including
  its calls. Avoid counting nested timings twice. Token fields can be null.

## Conversation history

The first planning request saves the user question immediately. A session owns one
append-only file at `<session_dir>/<hash of session ID>.jsonl`. Use the same ID after
restart. A different ID starts a separate conversation. The controller resolves references
such as “the second one” from the ordered IDs of the last successful discovery.

This offline example checks a timeout, retry and restart with synthetic papers.

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from examples.v1.fixtures import PAPERS, plugins
from researchos.bootstrap import build
from researchos.contracts import Request
from researchos.core.config import Settings

with TemporaryDirectory() as root:
    settings = Settings(session_dir=Path(root))
    items = plugins()
    search = Mock(side_effect=[TimeoutError(), [PAPERS["P01"]]])
    items[0].tools["search"] = search
    app = build(settings, plugins=items)
    plan = app.handle(Request(session_id="demo", action="plan", question="/research accuracy"))
    assert plan.status == "planned" and search.call_count == 0
    run = Request(session_id="demo", action="run")
    answer = app.handle(run)
    assert answer.status == "done"
    reopened = build(settings, plugins=items)
    assert reopened.handle(run) == answer and search.call_count == 2
    history = reopened.handle(Request(session_id="demo", action="resume"))
    for message in history.messages:
        print(message.role, message.content)
```

Only `resume` populates `Reply.messages`. Each message includes its ID, timestamp, role,
content, paper IDs and references. The transcript includes proposed plans and approvals.
The [synthetic reply](resume.json) shows a clarification. Tool checkpoints stay private.

The model sees the current plan and evidence plus prior questions and answers. The
default estimate uses four characters per token, 8,000 tokens for input and 1,000 for
history. When history exceeds its allocation, the harness keeps up to 600 tokens of
recent whole turns and summarizes older turns in up to 400 tokens. It reserves calls
for the skill and uses local excerpts when a model summary cannot fit or fails.
Compaction preserves the original messages. Old citations provide context and each
new answer must pass checks against its own retrieval.

## Team plugin contract

Production bootstrap imports `researchos.discover`, `researchos.read` and
`researchos.compare` once. Each package exports a no-argument `plugin()`.
Unavailable integrations report an error for the affected plan. The fixtures are
loaded only when supplied explicitly to `build(..., plugins=...)`.

```python
from pathlib import Path
from researchos.contracts import Plugin

def plugin():
    return Plugin("discover", Path(__file__).with_name("SKILL.md"),
                  {"search": search, "paper": paper}, execute, version="1")
```

Use the v1 records in `researchos/contracts.py`. Bump the plugin version for changes to
the skill workflow or its underlying corpus. Instructions are cached until process restart.

| Owner | Callable signatures | Returns |
|---|---|---|
| Student 2 | search(query, limit=5), paper(paper_id) | list[Paper], Paper |
| Student 3 | passages(paper, query, k=4), check_refs(refs, passages) | list[Passage], bool |
| Student 4 | compare(left, right) | Comparison |

Tools receive keyword arguments. Implement `execute(plan, ctx) -> Answer` using
`ctx.call("paper", paper_id=...)` and `ctx.generate(prompt, ResponseModel)`.
Pass a Pydantic model class for typed generation. Resolve papers before retrieval.
Verify references against retrieved passages before returning them. Comparison findings
follow plan order and include the verified refs. The final verdict must match the comparison.
See `fixtures.py` for example plugin definitions.

Raise `ToolError("NOT_FOUND")`, `ToolError("NO_TEXT")`, `ToolError("INSUFFICIENT")`
or `ToolError("TRANSIENT")` for expected tool failures. A transient fault or
`TimeoutError` can consume one retry shared by the entire run. Tools must enforce
their own I/O deadlines. The configured timeout applies to model requests.
Plugins are trusted Python code. The context checks calls through the API and
provides no OS sandbox. Keep side effects and direct provider calls out of skills.

## Configuration and live smoke tests

Copy `config.example.toml` to `config.toml` in the working directory to change
settings. The default local adapter checks an installed tag on loopback. It never
pulls a model. Local mode leaves the Google SDK and credentials unloaded.

For Gemini, install `python -m pip install -c requirements.lock -e '.[gemini]'`,
set `provider = "gemini"` and supply `GOOGLE_AI_STUDIO` via the environment or
the root `.env`. The environment wins. No key rename is needed. The selected
provider receives the task and any excerpts the skill includes. No automatic fallback occurs.

Run these optional tests separately. The second sends a short synthetic prompt to Google
and may use API quota.

```sh
RESEARCHOS_LIVE_PROVIDER=ollama python -m pytest -q tests/core/test_providers.py -k opt_in
RESEARCHOS_LIVE_PROVIDER=gemini python -m pytest -q tests/core/test_providers.py -k opt_in
```

Local session files contain questions, answers and typed checkpoints, including evidence.
Keep them private. Store secrets outside prompts, plugin data and submissions. Use a fresh
session directory for the demo or benchmark. The core assumes a single host with a local filesystem.
