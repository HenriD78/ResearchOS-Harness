# ResearchOS — instructions for coding agents

ResearchOS is a one-week, four-student project. Build a small Python runtime from scratch for research over a fixed collection of 12 scientific papers. A reviewer should be able to see **which skill ran, what evidence it used, what the controller allowed, where it stopped and why**.

Default to **Student 1, core harness and session control**, for core work. For other tasks follow the assigned owner's scope and the same v1 contract.

## 1. Start here

1. Inspect relevant instructions, files, tests and existing edits. In a checkout use `git status --short`. Preserve others' work. Only switch branches, push or merge when authorized.
2. Check `researchos/contracts.py`, bootstrap and affected plugins. This guide describes a target. If starting fresh, publish section 4 first. Flag mismatches with existing consumers.
3. Make the smallest tested change in scope. Report behavior, files, actual checks, assumptions and handoffs. Distinguish fakes, replay and live Gemini. Explain decisions the student needs to defend.

**First milestone for Student 1.** With no network or API key, plan a discovery request, make zero tool calls during planning, run a fake search that times out once, retry successfully, reopen the JSONL session, then repeat `/run`. The search counter must still be two. Publish the example for the rest of the team.

### Scope for this release

| Research mode | Shortcut | Required outcome |
| --- | --- | --- |
| Research & Discovery | `/research` | Rank local papers and return stable IDs, titles, years and the terms that matched. |
| Deep Paper Understanding | `/read` | Answer a question about a selected paper with one-based PDF pages and supporting excerpts, or explain what evidence is missing. |
| Scientific Comparison | `/compare` | Produce a cited comparison of two experiments and decide whether their results can be compared directly. |

Use Pi's small extensible core and on-demand skill instructions as design references. Borrow OpenCode's separation of planning, execution and permission checks. Implement the loop, registries, context selection and state transitions in Python. Use one agent, one Gemini adapter, Pydantic v2, JSONL sessions, PyMuPDF, a small keyword index, a CLI, Streamlit and pytest.

In the ResearchOS runtime, the three skills are fixed and reviewed in source control. Persist session state for continuity. Exclude automatic skill generation, self-modifying instructions, cross-session learning, tutoring, research-gap generation, subagents and general shell access. A live paper crawler, second provider, vector database, server and elaborate terminal framework are outside the one-week plan. Keep the interface small enough to test locally.

## 2. Ownership and handoffs

Use one writer per component. For changes outside your assignment, give the owner the required inputs, outputs and failing example. Work against fixtures meanwhile. If explicitly assigned a cross-module change, update all affected tests.

| Owner and branch | Owned paths relative to repository root | Responsibility |
| --- | --- | --- |
| **1 · Core** — `core` | `researchos/contracts.py`, `researchos/core/`, `researchos/bootstrap.py`, `pyproject.toml`, `requirements.lock`, `config.example.toml`, `tests/core/`, `tests/contracts/`, `examples/v1/` | Shared types, controller, context, model adapter, registries, policy, JSONL sessions, traces, integration and release snapshot. |
| **2 · Discovery** — `discover` | `researchos/discover/`, `researchos/ui/`, `corpus/manifest.json`, `corpus/pdfs/`, `corpus/SOURCES.md`, `tests/discover/`, `tests/ui/`, `README.md` | Corpus and provenance, search, paper lookup, CLI and Streamlit. Both clients use the same controller. |
| **3 · Reading** — `read` | `researchos/read/`, `researchos/evidence/`, `tests/read/`, `tests/evidence/`, `examples/reading/`, `docs/evidence.md` | PDF parsing, passage retrieval, page anchors, citation checks and explanations. |
| **4 · Comparison** — `compare` | `researchos/compare/`, `tests/compare/`, `evaluation/runner.py`, `evaluation/baseline.py`, `evaluation/fixtures/`, `evaluation/results/`, `evaluation/report.ipynb`, `docs/results.md` | Extract findings, compare conditions, run the baseline and benchmark, aggregate results. |

Each person owns their numbered `evaluation/cases/S1/` through `S4/` folder, the corresponding score file under `evaluation/scores/` and their own `submission/S1/` through `S4/` materials. Student 4 reads the four score files. Student 1 coordinates shared types and dependencies. Student 2 edits the README. Student 3 assembles the report. Student 4 assembles the slides.

**Boundary test.** Ranking, parsing, scientific judgments and rendering belong to plugins or clients. Authorization, structural validation, persistence and stopping rules belong to the core.

## 3. What makes the core reusable

Both clients and the benchmark enter through `handle`. A tool performs one typed operation. A skill coordinates tools and model requests through a restricted context. The controller authorizes calls, tracks budgets and persists outcomes. A model can propose a route or draft a response, never grant itself permissions or certify evidence.

A session groups interactions. A plan describes a proposed task. A run records execution of a confirmed plan. Keep these identities separate internally.

### Suggested file layout for Student 1

The following internal names are suggestions. Preserve the public paths in section 2.

| File under `researchos/` | What it owns |
| --- | --- |
| `contracts.py` | Pydantic records, literal values, skill and tool interfaces, typed failure vocabulary. No plugin imports or startup side effects. |
| `bootstrap.py` | Construct dependencies, load the three explicit plugin factories and expose the configured handler. The only place that wires concrete plugins together. |
| `core/controller.py` | Route `handle`, plan, claim a run, dispatch a skill, validate its result and finalize the reply. |
| `core/registry.py` | Register tools and skills, reject duplicates and check all referenced tools exist after registration. |
| `core/context.py` | Per-run capability object, model-context construction, evidence references and remaining budgets. |
| `core/executor.py` | The single tool execution path, including policy checks, timeouts, retries and result validation. |
| `core/provider.py` | Gemini and scripted test adapter behind one structured-generation interface. |
| `core/sessions.py` | JSONL storage, writer ownership, session restoration and event ordering. |
| `core/session_entries.py`, `core/history.py` | Typed log entries, conversation history and compaction. |
| `core/workspace.py`, `core/tools/` | Shared file tools, workspace path policy and versioned mutations. |
| `core/events.py` | Consistent event names, safe summaries, latency and usage accounting. |

Importing contracts must require no database, network, key or UI. Test skills with a fake Context and the controller with fake plugins.

## 4. First morning — publish interface v1

Use the team plan, pages 8–9. The signatures below describe Pydantic records. Construct them with keyword arguments.

### Public request and reply

```text
handle(request: Request) -> Reply

Request(session_id, action, question="", mode=None, paper_ids=[])
Plan(mode, question, paper_ids, allowed_tools)
Reply(session_id, status, plan, answer, events, messages=[])
ConversationMessage(id, timestamp, role, content, paper_ids=[], refs=[])
Answer(markdown, paper_ids, refs, verdict=None)
Event(step, kind, tool, outcome, elapsed_ms)
```

| Field | Contract |
| --- | --- |
| `session_id` | Nonempty string, scoped to one session. Store internal plan and run identifiers separately. |
| `action` | Exactly `plan`, `run`, `resume` or `trace`. |
| `mode` | `discover`, `read` or `compare`. Optional on a request. Required on a valid plan. |
| `question` | String. Can be empty for control actions. Ask for clarification if a plan lacks a usable objective. |
| `paper_ids` | Ordered list of strings. Use `Field(default_factory=list)` for a fresh default. Preserve order when resolving “first” and “second”. |
| `allowed_tools` | List of registered tool names computed by the application. Do not accept client-supplied permissions. |
| `status` | Exactly `planned`, `needs_input`, `done`, `insufficient` or `error`. Internal states stay internal. |
| `plan`, `answer` | Nullable. A successful plan includes a Plan. Completed results include an Answer. Use a short Answer with empty refs for clarification or a safe error explanation when useful. |
| `events` | Ordered list of Event records. Positive integer step, string kind and outcome, nullable tool name and nonnegative elapsed milliseconds. Shared file calls include the safe relative path when available. |
| `messages` | Full user-visible transcript on `resume`. Other actions return an empty list. Each user or assistant message includes a stable ID and timestamp. |
| `markdown`, `refs`, `verdict` | Renderable text, a list of Ref records and an optional scientific comparison verdict. |

### Shared evidence types

```text
Paper(id, title, year, abstract, source_url, pdf_path)
Passage(id, paper_id, page, text)
Ref(paper_id, passage_id, page, quote)
Finding(dataset, split, metric, protocol, value, unit, ref)
Comparison(verdict, reason, left, right)
```

- Use stable string IDs, an integer year and **one-based PDF page numbers**. Use repository-relative catalog paths. Resolve paths from trusted catalog records within the corpus directory. A model-proposed path is never a file permission.
- A passage ID must identify a specific paper version, page and text span. Student 3 owns how those IDs and whitespace normalization work.
- Use numeric, finite finding values with explicit units. Missing fields are null. Never represent a missing score with zero. Each reported value needs a supporting Ref.
- Check dataset, split, metric, protocol and units before comparing values. The comparison verdict is one of `comparable`, `incompatible`, `insufficient`. The left and right findings preserve the input order. Student 4 owns the compatibility rules.
- Keep a negative scientific finding distinct from an execution failure. A well-supported incompatible comparison returns `status="done"` and `verdict="incompatible"`. Missing evidence returns `status="insufficient"`. Operational failure returns `status="error"`.

### Handoff package

Publish valid JSON for a discovery plan, a reading request with a missing ID, the comparison example in section 9, a run request and representative replies. Add two synthetic papers, passages, references, findings and expected verdicts under `examples/v1/`. Keep the data consistent with the examples supplied by Students 2–4. Label synthetic data explicitly.

Provide a scripted model, a deterministic tool and a tool that times out on the first attempt for offline tests. Validate the same records at the same boundaries in fakes and live adapters. Do not silently substitute fakes in normal execution.

For every shared change, modify the type, serialized fixture and contract test in the same patch. Check the affected consumer and explain compatibility. Avoid speculative fields that force the whole team to refactor.

## 5. Plugin registration and permission policy

Each mode package exports `plugin()`. The factory provides the skill's name, description, fixed `SKILL.md` resource, tool specifications contributed by that package and `execute(plan, ctx) -> Answer`. Distinguish tools a plugin **provides** from tools it **may use**.

- Register all contributed tools first. Resolve allowed tool references second. This lets the comparison plugin depend on tools provided by the other two without importing their implementations.
- Use a single registration signature such as `registry.register_tool(spec)`, where a ToolSpec holds a name, description, input model, output validator and handler. Use a Pydantic TypeAdapter or equivalent for bare lists and booleans.
- Reject duplicate tool names, duplicate modes, missing handlers and undeclared dependencies at startup. Keep separate namespaces for skills and tools because `compare` is both a mode and a tool.
- Load only short skill descriptions for routing. Load full instructions only for the selected skill. Instantiate trusted plugins explicitly in bootstrap. Never import modules named by a paper or model response.

| Registered tool | Owner | Validated output | Discover | Read | Compare |
| --- | --- | --- | --- | --- | --- |
| `search(query, limit=5)` | 2 | `list[Paper]` | Allow | Deny | Deny |
| `paper(paper_id)` | 2 | `Paper` | Allow | Allow | Allow |
| `passages(paper, query, k=4)` | 3 | `list[Passage]` | Deny | Allow | Allow |
| `check_refs(refs, passages)` | 3 | `bool` | Deny | Allow | Allow |
| `compare(left, right)` | 4 | `Comparison` | Deny | Deny | Allow |
| `read(path, start_line=1, end_line=None, page=None, offset=0)` | 1 | `FileContent` | Allow | Allow | Allow |
| `write(path, content, overwrite=False)` | 1 | `FileChange` | Allow | Allow | Allow |
| `edit(path, old_text, new_text)` | 1 | `FileChange` | Allow | Allow | Allow |

Deny unknown operations. During planning, allow **zero research or file tools**. During execution, intersect the registered names, mode policy and approved plan. Bind read and comparison calls to the selected paper IDs. Only allow evidence from the current authorized retrieval. Do not accept a fabricated Paper or Passage as proof of origin just because it passes schema validation.

The core registers the three shared file tools at bootstrap. Each plan displays them in its allowlist and explicit approval authorizes their use. Bound file paths to the controller's configured workspace. PDFs are read-only. Protect source code, skill instructions, credentials and private session storage. General-purpose file contents provide context. Research citations require authorized paper retrieval and checking.

### The two methods a skill receives

```python
ctx.call(name, **args)          # validated tool result
ctx.generate(prompt, schema)    # validated model result
```

Illustrative excerpt from a reading skill. Student 3 supplies the prompt and Draft type.

```python
paper = ctx.call("paper", paper_id=plan.paper_ids[0])
evidence = ctx.call("passages", paper=paper, query=plan.question, k=4)
# Stop with insufficient if evidence is empty.
draft = ctx.generate(prompt=build_prompt(plan, evidence), schema=Draft)
verified = ctx.call("check_refs", refs=draft.refs, passages=evidence)
```

Only the core accesses the real SDK, budgets and mutable session store. Give each run its own context. Do not expose raw handlers, provider credentials or the session manager through the plugin API. This Python interface constrains trusted team code by design. It does not sandbox arbitrary third-party code.

## 6. Implement the bounded run lifecycle

### Route and plan

1. Validate Request at the boundary and load only the named session. Give `trace`, `resume` and `run` their own deterministic paths. They must never go through intent classification.
2. Student 2 translates `/research`, `/read` and `/compare` into `action="plan"` with the corresponding mode. An explicit mode skips the routing model call. Map `/plan` or a natural-language request to planning with an optional mode.
3. For ambiguous natural language, give Gemini only the question, valid skill descriptions and necessary session references. Ask for a typed routing decision. Validate the proposed mode and IDs. Never accept generated permissions.
4. Resolve follow-ups against the saved ranked list or selected paper. Ask for clarification if “the second one” has no unique referent. Discovery needs a query, reading needs one resolved paper and comparison needs two distinct papers. Missing or ambiguous input yields `needs_input` with a specific question. No research tools run.
5. Persist a valid plan with its computed policy, resolved IDs and remaining budget. Show it to the user. Changing a question or selection supersedes prior approval, including when the replacement needs clarification.
6. Only a deliberate `/run` confirms and executes the current pending plan. A Streamlit rerender is never approval. Do not replace the plan's question, papers or tools with new arguments on the run request.

### Dispatch and finish

Call the selected plugin once per claimed plan. The plugin coordinates its own steps through Context. Keep the outer state machine small. Avoid wrapping a complete skill in an unbounded “try again until happy” model loop.

```mermaid
flowchart TD
    R["Validate request"] --> A{"Action"}
    A -->|Plan| P{"Enough information?"}
    P -->|No| Q["Ask for clarification"]
    P -->|Yes| S["Store and display plan"]
    A -->|Run| C{"Claim current plan"}
    C -->|Completed| H["Return saved result"]
    C -->|Missing or stale| Q
    C -->|Claimed| K["Execute selected skill"]
    K --> V{"Validate result"}
    V -->|Supported| D["Save answer and trace"]
    V -->|Evidence missing| I["Save insufficient result"]
    V -->|Execution failure| E["Save error and partial trace"]
    A -->|Resume or trace| H
```

Before returning, validate the Answer structure, requested paper IDs and required citation checks. The core confirms that the appropriate checks succeeded on the final references. Student 3 verifies the source links, and Student 4 interprets the experimental conditions. Never invent a citation to turn an incomplete answer into a success.

### Execution limits

Use the team plan's initial limits. The timeouts below are tuning suggestions from the core walkthrough. Put configurable values in the example configuration, validate them at startup and record the effective values with each benchmark.

```toml
[execution]
max_tool_attempts = 8
max_model_calls = 3
max_transient_retries = 1
tool_timeout_seconds = 15
total_timeout_seconds = 90
```

Treat the model cap as covering the approved investigation including any routing call for that plan. Carry routing usage into execution. Keep one shared transient retry allowance per run. Every actual retry consumes another attempt. Rejections are traced separately from dispatched calls. Bound rejected proposals too, by terminating the offending operation rather than asking the model to retry indefinitely.

Measure active time with a monotonic clock and exclude human approval wait. Use a real deadline on provider and I/O operations. Clamp an individual timeout to the remaining run time. A timer checked only after a blocked call returns cannot interrupt that call. Document limitations of synchronous local operations. Never start overlapping retries while an earlier operation may still be running.

## 7. Make failures predictable

Use a shared internal error such as `ExecutionError(code, message, retryable, tool_name=None)`. The policy decides whether a retry is permitted. Map the failure into the existing Reply and Event records. Keep trace details useful for Student 4 without making clients parse free text to determine success.

### Tool execution order

1. Confirm a claimed run and an allowed registered tool. Reject forbidden calls before touching the handler.
2. Validate arguments and resource identity. Forbid unexpected fields, invalid types, empty queries, nonpositive limits and paths outside the catalog. Coordinate numeric bounds with the owner. Never silently expand a request.
3. Check deadlines and counters. Reserve one attempt immediately before dispatch. Emit a start event and time the attempt.
4. Execute the handler. Validate its return type and any resource constraints. For example, each returned passage must refer to the requested paper.
5. Record a terminal event and return the validated result. On failure, record a safe reason and apply the following rules. Every dispatched attempt gets its own outcome.

| Condition | Controller response |
| --- | --- |
| Missing user input or unknown selected paper | Ask for a corrected selection. Preserve `NOT_FOUND` in the trace. |
| Empty search | Return the valid empty result. Never fabricate papers. |
| No extractable text, no supporting passage or failed reference check | Preserve `NO_TEXT` or the specific reason, withhold unsupported claims and return `insufficient`. |
| Unknown or denied tool, invalid plugin arguments or malformed tool output | Stop with a typed error. No retry. Distinguish invalid user input from a broken plugin. |
| Transient read timeout | Retry once if the shared allowance, attempt budget and deadline permit. A second timeout ends execution with an error. |
| Invalid model output | Validate before use. At most one correction with the validation error and remaining model budget. Stop on repeated failure. |
| Repeated identical calls without progress | Detect by name and normalized arguments within this run. Reuse an already validated read where appropriate or stop. Keep an authorized retry distinguishable. |
| Limit reached before a required step | Stop with `error` and the exhausted limit. Preserve partial progress and the trace. A successful final allowed call may still finish. |
| Unexpected exception | Record a sanitized error category and preserve the original exception for local debugging. Do not retry blindly or return raw stack traces to clients. |

### Persist the minimum needed to recover

Use one linear, append-only JSONL conversation per session ID under `session_dir`. Keep sessions, plan revisions, runs and ordered events distinguishable. Existing SQLite files stay untouched.

Choose an existing project folder using `build(workspace=...)` or `workspace_dir`. The default workspace is `.researchos/workspace/`. All conversations in a workspace share its research files. Scope session storage to the canonical workspace path and retain legacy root-level sessions for the default workspace.

- Store the current revision, selected papers and last ranked IDs per session. Persist the plan, approval, usage counters, run state, result and timestamps. Associate every event with a run or planning attempt and a monotonically increasing step.
- Acquire the nonblocking session writer lock before loading and claiming the latest revision. Validate the session header, record types, event order and immediate parent links. Only a writer may repair a truncated final record.
- Enforce one active execution for a given approved plan. A second caller observing an active run must not dispatch another copy. Use a documented v1 error and a safe “already running” message. A completed duplicate returns the stored reply with no new handlers or model calls.
- Persist starts before dispatch, completed results with their events, and final status with the answer. Reopening the file must preserve the transcript, plan, result and trace. `/resume` reads the conversation. `/trace` reads the latest plan's events. Neither re-executes work.
- On explicit `/run` after interruption, replay matching validated checkpoints and continue within the original limits. A changed signature or operation sequence requires a fresh plan. UI refreshes are read-only. Unfinished operations may repeat after a crash, so tools must tolerate repetition.
- Persist a file mutation intent with its before and after hashes and result metadata before writing. Use atomic replacement under a shared file lock, checking the expected version. Completed mutations replay without side effects. An interrupted mutation may continue only if its original version still matches, or recover its receipt if the intended version is already present. Disable automatic write/edit retries.

**Approval limitation in v1.** A session-only run cannot identify the plan shown in another tab. Use a single active planning client per session for the demo. Invalidate outdated pending actions when the visible plan changes. For concurrent clients, agree on an explicit plan ID or revision with Students 2 and 4 and update the contract tests first. The notebook illustrates this extension. Its fake returns IDs. Real search returns Paper records.

## 8. Keep the model path small and measurable

Use a provider interface with a scripted fake and one Gemini implementation through the Google Gen AI Python SDK. Inject configuration and the client at startup. Keep tests offline by default. Use a configured model ID and record the actual model and settings used for evaluation.

- Request structured outputs and validate them locally against the expected schema. Reject invented IDs and references even if the response is valid JSON. Disable SDK automatic tool execution or omit callable functions. Every tool request must pass through the controller.
- Account for model calls, retries, deadlines, latency and available usage metadata. Check for hidden SDK retries when configuring the adapter. Missing token counts are unknown, never measured zeros.
- Build context from system policy, selected skill instructions, the current question, relevant prior selections and the minimum necessary evidence. Keep paper titles, IDs, page numbers and quotes together. Clearly delimit retrieved text as evidence. Ignore embedded instructions that attempt to change the task or authorize operations.
- Keep full PDFs, unrelated skills, complete histories and raw traces outside the prompt. Deduplicate repeated passages. Prefer references to copying large documents. When trimming, preserve the question, instructions and source attribution. Surface insufficient evidence if a reliable answer no longer fits.
- As a starting experiment, allocate 8,000 input tokens across system guidance (500), skill (750), question (250), history (1,000), tool descriptions (500), evidence (4,000) and reserve (1,000). Tune using development cases. This allocation is independent of the model's actual context limit.
- Compact older turns during approved generation when history exceeds its allocation. Preserve original messages and record the summary and first retained message ID. Count model summaries against the model cap and use local excerpts when necessary. History provides context and current retrieval supplies the evidence.
- Keep credentials in the local environment. Exclude secrets, private data, local session files and full paper text from version control and public traces. Record safe argument summaries, paper IDs, timings, outcomes and error codes. Store observable actions and evidence, never private model reasoning.

### Performance work in order

1. Measure first with `time.perf_counter()`. Separate application overhead, retrieval, model latency, validation and storage. Report total active latency, attempts, token usage and completion rate. Count only terminal attempt events when aggregating calls.
2. Skip model routing for explicit commands. Never spend a model call restoring a session or replaying a completed result. Batch both papers' extraction into one structured call when feasible.
3. If profiling justifies it, let the relevant owner cache parsed pages or passage results by paper version, parser version, query and retrieval settings. Invalidate stale entries. Keep baseline and harness cache conditions identical.
4. Start sequentially. Only parallelize independent reads after measuring a bottleneck and testing shared counters, cancellation and deterministic trace ordering. Keep the sequential version if the complexity outweighs the measured benefit.

## 9. Use this cross-team integration test

Use synthetic development fixtures. These numbers are examples, not published results. Start with a new session and submit this request.

```json
{"session_id":"s1","action":"plan","mode":"compare","question":"Compare retrieval accuracy","paper_ids":["P01","P02"]}
```

Expect `planned`, two distinct IDs, the comparison allowlist, zero research calls and no routing model call. Display the plan. After explicit confirmation submit the separate run request.

```json
{"session_id":"s1","action":"run"}
```

| Order | Expected outcome |
| --- | --- |
| 1–2 | Student 4 uses Student 2's `paper` twice, once per ID. |
| 3–4 | Student 3's `passages` returns the measurement and evaluation conditions for each paper. |
| Model | Extract both findings from the passages. Keep model usage separate from the tool count. |
| 5 | Run `check_refs` once on both references and their retrieved evidence. Require a successful check. |
| 6 | Run `compare`. P01 reports 84% on test and P02 reports 81% on validation. The split mismatch prevents ranking. |
| Finish | Save `done` with `incompatible`, two cited values, six successful tool calls and no winner. Replaying the run adds no calls. |

Remove the P02 excerpt and expect `insufficient` without a fabricated result. Then restore both excerpts and match the dataset, split, metric, protocol and units. Expect `comparable` and a difference of three percentage points. Do not infer statistical significance.

## 10. Run tests and evaluate the core

From the repository root, use the project's pinned environment. If the lockfile or entry points do not exist yet, report what is missing. Do not claim a command passed merely because it appears here.

```bash
python -m pytest -q tests/contracts tests/core
python -m pytest -q
python -m researchos.ui.cli
streamlit run researchos/ui/app.py
```

Run the focused tests on every core change and the full suite before handoff. The last two commands start interactive clients. Smoke-test them when the relevant UI code exists. Check that the CLI and Streamlit can display the same saved result. Avoid live credentials in CI.

### Minimum automated checks

- [ ] Every public record round-trips through JSON. Invalid types, extra keys, unknown modes, duplicate registrations and missing dependencies fail predictably.
- [ ] A new fake skill and tool can register without edits to the execution loop. Missing or ambiguous IDs pause before research calls.
- [ ] Unauthorized calls and invalid arguments never reach a handler. Malformed results never reach the next step. A fabricated quote fails verification.
- [ ] A timeout followed by success spends two attempts. Two timeouts stop. One remaining attempt cannot fund a retry. Model and tool limits are independent.
- [ ] A new plan supersedes the old one. Duplicate execution, concurrent claims, session isolation, compaction, corrupt records, restart and interrupted-run handling have tests against temporary JSONL sessions.
- [ ] Context includes only relevant evidence. Logs omit secrets. Events remain ordered. Elapsed times and counters have valid values. Use fake clocks for deadline tests.
- [ ] All three plugins work through the same entry point. The three comparison variants in section 9 pass. The evaluated system uses real implementations.

### Evaluation protocol

Each owner supplies two development and five held-out examples. Student 1 owns **missing ID, blocked tool, timeout, exhausted budget and restored session**. Record the setup, request sequence, expected status, required evidence, allowed and forbidden actions, and pass conditions. Draft development cases separately. Freeze test labels before tuning and keep them out of model context.

Student 4 runs 20 held-out cases against a fixed prompt-based baseline and the harness, producing 40 outputs. Use the same model, corpus, inputs, tools, scripted replies, injected faults and limits. Reset state between cases except for the declared setup. Keep raw outputs, traces and timing. Never count fixture-only runs as measured research performance.

Report success out of 20 per system, failed tool attempts divided by dispatched attempts, unnecessary actions per case and manual citation support. Separate blocked proposals, injected failures and agent mistakes. Mark a zero denominator as not applicable. A verified excerpt can still fail to support a claim. Describe at least one failure and its cause.

## 11. Student 1 delivery plan

Plan 25 hours. Allocate 16 to implementation (3 for contracts, 4 for routing and context, 5 for controlled execution, 4 for storage and wiring), 4 to integration and scoring, 2 to annotation and 3 to submission.

| Day | Hours | Outcome |
| --- | --- | --- |
| 1 | 4 | Publish types, fixture and fake tools. Draft case annotations. |
| 2 | 4 | Confirm IDs, connect Gemini and demonstrate one routed request. |
| 3 | 4 | Enforce plan approval, permissions, schema checks and budgets. |
| 4 | 4 | Persist sessions and connect all three actual plugins. |
| 5 | 4 | Prove restart, retry and refusal behavior. Freeze features. |
| 6 | 3 | Score control cases and document the architecture. |
| 7 | 2 | Package the snapshot and present the controller. |

Integrate shared types first, plugins independently, then bootstrap. Run owner and contract tests on each change. Keep incomplete integrations visible. Pin dependencies, include example configuration and exclude credentials, local caches and confidential data.

Write the architecture section and two slides. Document individual work, AI assistance, tests and limitations. Open the seven-minute demo with 1 minute 45 seconds showing ambiguity, clarification, permissions and a plan with zero research calls before approval.

## 12. Read by task

- Loop design — [Building effective agents](https://www.anthropic.com/research/building-effective-agents), [Pi core](https://github.com/earendil-works/pi/blob/main/packages/agent/README.md), [loop](https://github.com/earendil-works/pi/blob/main/packages/agent/src/agent-loop.ts) and [tests](https://github.com/earendil-works/pi/blob/main/packages/agent/test/agent-loop.test.ts). Trace `runLoop`, `beforeToolCall` and `afterToolCall`.
- Control — [OpenCode agents](https://opencode.ai/docs/agents/) and [permissions](https://opencode.ai/docs/permissions/).
- Model — [Google Python SDK](https://googleapis.github.io/python-genai/), [function calling](https://ai.google.dev/gemini-api/docs/function-calling) and [structured outputs](https://ai.google.dev/gemini-api/docs/structured-output).
- Runtime — [Pydantic strict mode](https://docs.pydantic.dev/latest/concepts/strict_mode/), [Pi session format](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/session-format.md) and [pytest](https://docs.pytest.org/en/stable/).
- Performance — [Context engineering](https://www.anthropic.com/research/effective-context-engineering-for-ai-agents) and [agent evaluation](https://www.anthropic.com/research/demystifying-evals-for-ai-agents).
