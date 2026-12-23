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

The demo uses a temporary SQLite database, fixture tools and synthetic scores. It prints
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
  its first line. Matching completed calls replay from SQLite. An unfinished call may
  be issued again within the remaining budgets. Only use read-only, repeatable tools.
  A signature mismatch requires a new plan. Restart the process after changing config or skills.
- Give independent trials separate session IDs. Tool and model events count physical attempts.
  A blocked operation has its own event. Phase timings cover the current request, including
  its calls. Avoid counting nested timings twice. Token fields can be null.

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

The local database contains questions, answers and typed checkpoints, including evidence.
Keep it private. Store secrets outside prompts, plugin data and submissions. Use a fresh
database for the demo or benchmark. The core assumes a single host with a local filesystem.
