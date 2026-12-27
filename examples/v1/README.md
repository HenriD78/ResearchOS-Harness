# ResearchOS v1 · Student 1

Use Python 3.12 from the repository root. The local install includes Pydantic v2,
Rich and prompt_toolkit.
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
  be issued again within the remaining budgets. Shared file mutations persist their intended
  before and after versions, allowing safe recovery of interrupted writes and edits.
  A signature mismatch requires a new plan. Restart the process after changing config or skills.
- Give independent trials separate session IDs. Tool and model events count physical attempts.
  A blocked operation has its own event. Phase timings cover the current request, including
  its calls. Avoid counting nested timings twice. Token fields can be null.

### Live updates

With installed plugins, `build()`, `build_cli()` and the cached `handle()` all enable
workspace PDF lookup. Pass `workspace_pdfs=False` to `build()` to disable it.
Injected plugins keep their own lookup unless you set `workspace_pdfs=True`.
The terminal runs `controller.handle(request, on_event=callback)`.
The optional synchronous callback receives a `LiveEvent` when a plan is ready, an
operation starts or ends, generation progresses, a claim passes checks, a retry or
checkpoint is used, or a request finishes. Progress counts describe received characters.
The returned `Reply` is authoritative. A completed replay emits no new work.

Providers can implement `generate_stream(prompt, schema, on_text)` alongside
`generate(prompt, schema)`. The return type is the same validated record. A skill
can supply the optional pure `Plugin.preview(prefix, question, passages)` function
to return checked statement and reference pairs. The optional `Plugin.preview_draft`
hook supplies provisional text for `model_progress` events. The reading skill checks
the passage ID and complete quote before showing an unfinished statement and holds
back incomplete numbers. When the statement comes first, the preview waits for a
complete claim. The ordinary `check_refs` call remains mandatory. Only
validated final answers enter the visible transcript. Private checkpoints may include
structured drafts and excerpts.

`controller.list_sessions()` returns workspace-local IDs, first-question titles,
last activity timestamps and statuses, newest first. It reads logs without repairing
incomplete tails. The CLI's `--demo` sessions use a separate `demo/` subdirectory.
Both modes protect the entire session tree from workspace tools and PDF selection.
On POSIX, new private directories use mode `0700` and logs and locks use `0600`.
A writer also restricts existing logs when reopening them.

## Conversation history

The first planning request saves the user question immediately. A session owns one
append-only file at `<session_dir>/<session-hash>.jsonl` for the default workspace or
`<session_dir>/<workspace-hash>/<session-hash>.jsonl` for a selected project.
Use the same workspace and ID after restart. A different ID starts a separate conversation. The controller resolves references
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

## Research workspaces and file tools

Select an existing project folder when starting the harness.

```python
from pathlib import Path
from researchos.bootstrap import build

harness = build(workspace=Path("~/Documents/Transformer Research").expanduser())
```

Set `workspace_dir` in the configuration for clients using the default handler. The explicit
`build(workspace=...)` argument takes precedence. The default `.researchos/workspace/` is
created on the first write. Each controller keeps its selected folder for its lifetime.
Conversations in the same folder share documents. Other workspaces have their own files
and conversation histories, even when session IDs match.

The core registers the following tools for every skill. They appear in the plan and run
through the same approval, attempt budgets and checkpoint system as research calls.
The [synthetic workspace reply](workspace_result.json) shows the relative file path in a trace.

```python
note = ctx.call("read", path="notes/review.md")
ctx.call("write", path="reports/results.csv", content="paper,score\nP01,84\n")
ctx.call("edit", path=note.path, old_text="Pending", new_text="Reviewed")
```

| Tool | Arguments | Result |
|---|---|---|
| `read` | `path`, optional `start_line=1`, `end_line`, `page`, `offset=0` | `FileContent` with content, version and continuation |
| `write` | `path`, `content`, `overwrite=False` | `FileChange` with path, operation, byte count and version |
| `edit` | `path`, `old_text`, `new_text` | `FileChange` for exactly one matching passage |

Use relative paths within the selected workspace. Text reads support UTF-8 research
documents including Markdown, CSV, JSON, JSONL, TSV, text, reStructuredText and LaTeX.
Line ranges are one-based and inclusive. PDFs use one-based pages (page 1 by default).
For a truncated read, repeat the same selection with the returned `next_offset`.
Each read returns at most 64 KiB of UTF-8 content. `next_page` advances to the following
PDF page. The context budget still applies to text passed to the model.

Write creates parent directories and requires `overwrite=True` to replace an existing
file. Edit preserves text outside the exact replacement, including line endings.
PDFs are read-only. Protected files, hidden paths, source directories, symbolic links
and private session storage are outside the file tool policy. Treat documents as data.
Scientific answers still require current paper retrieval and citation verification.

File versions are SHA-256 hashes of the bytes. A file read earlier in a run carries
its expected version into later mutations. Mutations use per-file locks and atomic
replacement. A durable mutation intent lets recovery recognize an already-applied
change or continue an interrupted operation if the original version still matches.
Conflicting changes require a fresh plan. Write and edit have no automatic transient
retry. These controls coordinate ResearchOS conversations on one local filesystem.
External editors operate independently of the harness locks.

Run the offline workspace demonstration with real temporary files and synthetic papers.

```sh
python -m examples.v1.workspace_demo
```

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
| Core | read(path, …), write(path, content, overwrite=False), edit(path, old_text, new_text) | FileContent / FileChange |

Tools receive keyword arguments. Implement `execute(plan, ctx) -> Answer` using
`ctx.call("paper", paper_id=...)` and `ctx.generate(prompt, ResponseModel)`.
Pass a Pydantic model class for typed generation. Resolve papers before retrieval.
Verify references against retrieved passages before returning them. Comparison findings
follow plan order and include the verified refs. The final verdict must match the comparison.
See the [shared synthetic fixtures](../../researchos/demo/fixtures.py) for example plugin definitions.

Raise `ToolError("NOT_FOUND")`, `ToolError("NO_TEXT")`, `ToolError("INSUFFICIENT")`
or `ToolError("TRANSIENT")` for expected tool failures. A transient fault or
`TimeoutError` can consume one retry shared by the entire run.
Repeated identical read-only tool calls without progress are blocked. Invalid
structured model output can consume one corrective call within the same model and
time budgets. Optional history summaries can fall back to local excerpts.

The default `total_timeout_seconds` is 240 seconds of active time across routing,
execution, summaries, corrections and retries. Approval and restart waits are excluded.
Private JSONL records save elapsed time and reserve each attempt's maximum duration.
Ctrl+C records the elapsed time when the journal can be committed. After a crash,
an unfinished attempt costs its full reservation. Completed results
still replay, including those from previous releases. Changes to timeouts or the
reading plugin require a fresh plan for older unfinished work. Reselect workspace
PDFs with `/pdf` if their saved selection ID is from an earlier version.

Each attempt gets at most the time left in the investigation. Model calls have a
180-second ceiling (`timeout`), tools 30 seconds (`tool_timeout_seconds`) and
embedding retrieval 15 seconds (`embedding_timeout`). Local checks run between
pages, batches and file chunks and before atomic replacement. A blocking native
operation can overrun its limit until it returns. Use
`researchos.core.deadline.remaining()` to bound I/O in additional tools.

Plugins are trusted Python code. The context checks calls through the API and
provides no OS sandbox. Route file mutations through the shared tools and keep direct
provider calls out of skills.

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
