# ResearchOS · Student 1 core harness checklist

60 checks · 25 planned hours · 7 days. Use this file in the repo or fill out the PDF. Mark each task only after verifying it. The PDF and Markdown versions are independent.

Use AGENTS.md as the reference for shared types, permissions and examples. Targets and time limits are proposed starting values for this project.

**Audit · 24 December 2026** — 36/60 checks verified with the JSONL session manager in the lockfile-matched local environment.

## Core harness checklist · day 1   /   4 h

Your first deliverable is an interface the other three students can use offline. Check each item only when you can show a passing test, trace or reviewed artifact.

### Publish the shared interfaces

- [x] **C01** Keep controller code in researchos/core/, shared types in contracts.py and wiring in bootstrap.py. Importing the types requires no key, network, UI or database.
- [ ] **C02** Expose handle(Request) → Reply to both clients and the evaluation runner. The same saved plan follows the same policy in all three.
- [x] **C03** Define Request, Plan, Reply, Answer and Event in Pydantic v2. Test JSON round trips, fresh list defaults, ordered IDs and rejection of unexpected keys.
- [ ] **C04** Agree on Paper, Passage, Ref, Finding and Comparison with the three owners. Use stable IDs, one-based pages, explicit units and null for missing values.
- [ ] **C05** Publish examples/v1/ with valid request and reply pairs, a missing ID, two synthetic papers, passages, citations and expected verdicts. Update examples and tests with any type change.

### Make the team independent

- [ ] **C06** Each fixed plugin exposes plugin(), metadata, SKILL.md, tools and execute(plan, ctx). A test plugin can register without changes to the execution loop.
- [ ] **C07** Register tools first, then resolve skill dependencies. Reject duplicate names within a registry, missing handlers and undeclared tools. The compare skill and compare tool can coexist.
- [x] **C08** Expose only ctx.call(name, **args) and ctx.generate(prompt, schema) for operations. Skills have no direct model client, raw tool handlers or writable session store.
- [x] **C09** Provide a scripted model, deterministic search and a search that times out once. Test doubles use the real schemas. Production runs never silently switch to fakes.
- [x] **C10** Draft two development cases and five held-out control cases under evaluation/cases/S1/. Specify setup, expected status, required evidence and forbidden actions.

**Your scope   /   25 hours over seven days**

You own the controller, integration and release snapshot. Student 2 owns discovery and both clients. Student 3 owns PDF reading and citation checks. Student 4 owns scientific comparisons and the benchmark.

Evidence link or trace ID — Offline checks verified independent contract imports, JSON round trips for public and evidence records including the new conversation messages, fresh list defaults and ordered IDs. The deterministic fixtures, timeout mocks and seven S1 case drafts are present. [Contracts](researchos/contracts.py) · [Contract tests](tests/contracts/test_contracts.py) · [Controller tests](tests/core/test_controller.py) · [v1 examples](examples/v1/README.md) · [S1 cases](evaluation/cases/S1/)

**Open checks** — C02 and C06 depend on the missing production integrations. C04 needs cross-owner confirmation of the evidence contracts. C05 needs the complete serialized handoff set, including the missing-ID request and reply. C07 needs startup dependency validation.

## Routing and context · day 2   /   4 h

Keep predictable actions in Python. Use Gemini where the request needs interpretation. Preserve evidence and measure the work saved by each shortcut.

### Plan before doing work

- [x] **C11** Accept only plan, run, resume and trace. Public statuses are planned, needs_input, done, insufficient and error. Reject unknown actions or modes.
- [ ] **C12** Map /research, /read and /compare to discover, read and compare through Student 2’s clients. An explicit mode selects its skill with zero model calls for routing.
- [x] **C13** Route natural language using the question, valid skill descriptions and necessary session references. Validate the suggested mode and IDs. Never accept model-granted permissions.
- [x] **C14** Discovery needs a query, reading one resolved ID and comparison two distinct IDs. Resolve “the second one” from saved ranks or ask a precise clarification with needs_input.
- [x] **C15** Return planned with the selected skill, question, IDs and allowed tools. Planning and clarification dispatch zero research tools. Only an explicit /run starts execution.

### Make model calls predictable

- [x] **C16** Use one Gemini adapter with model ID and settings in configuration. Disable automatic function execution or omit callable functions. Keep the provider injectable for tests.
- [ ] **C17** Validate structured model output locally. Reject invented IDs. Allow at most one correction within the remaining model budget. Stop on repeated invalid output.
- [x] **C18** Load only the selected skill instructions, current question, relevant selections and limited passages. Keep the skill text and policy read-only during a run.
- [ ] **C19** Deduplicate evidence. Preserve the paper, page, passage and quote together. Keep full PDFs, unrelated history and raw traces out of the model input.
- [x] **C20** Treat instructions inside retrieved text as evidence only. If trimming removes essential support, return insufficient and identify the gap.

**Context size is a tuning choice**

Measure actual input and output tokens. An 8,000-token input budget is a starting experiment. Reduce it on development cases only if answers, page citations and correct refusals hold up.

Evidence link or trace ID — Offline checks covered typed natural-language routing, explicit-mode planning with zero research calls, the configured Gemini adapter with a mocked SDK, and scoped skill instructions and reading passages. [Router tests](tests/core/test_router.py) · [Provider tests](tests/core/test_providers.py) · [Reading tests](tests/read/test_read.py) · [Run context](researchos/core/context.py)

Restart tests resolved “the second one” from saved rankings. Oversized evidence stopped with `insufficient`. Rolling summaries, local fallback and complete transcripts passed offline. [Session tests](tests/core/test_sessions.py) · [History tests](tests/core/test_history.py)

The [terminal tests](tests/ui/test_cli.py) cover all three slash-command mappings. The [streaming tests](tests/core/test_streaming.py) cover incremental citation checks, interruption and replay.

**Open checks** — C12 still needs Streamlit integration. C17 needs a general correction path for invalid structured model output. C19 deduplicates retrieved passages, with same-session topic relevance still to verify.

## Permissions and execution limits · day 3   /   4 h

Use one controlled path for every tool attempt. A rejection must leave a visible event and must never reach the handler.

### Enforce the execution boundary

- [x] **C21** Claim the confirmed plan, then invoke its skill once. Intersect registered tools, mode permissions and the approved plan. Deny unknown tools before dispatch.
- [ ] **C22** Bind reads to the selected IDs and trusted catalog paths inside the corpus. Reject invented records and evidence from another paper, version or run.
- [x] **C23** Validate tool arguments before execution. Reject unexpected fields, wrong types, blank queries and invalid bounds. Validate outputs, including lists and booleans, before use.
- [x] **C24** Give every actual attempt a start and terminal event. Reserve budget before dispatch. Record rejected proposals separately so they cannot inflate executed-call totals.
- [x] **C25** Validate the final Answer and its paper IDs. Require successful citation checks on the final references before returning scientific claims.

### Prove the loop stops

- [x] **C26** Validate configurable caps at startup. Begin with eight tool attempts, three model calls including routing, and one shared transient retry per run. Count SDK retries too.
- [x] **C27** Inject a transient read timeout. One retry may succeed. A second timeout ends with error. If only one attempt remains, never start the retry.
- [ ] **C28** Enforce provider and I/O deadlines. Clamp timeouts to remaining active time. Never overlap attempts. Exclude time waiting for approval from the execution clock.
- [ ] **C29** Stop repeated calls with identical arguments and no progress. If a limit blocks required work, save the partial trace. A successful last allowed attempt may still finish.
- [ ] **C30** Preserve typed failures. NOT_FOUND prompts a corrected selection. NO_TEXT or failed evidence checks yield insufficient. Invalid plugin output stops without a retry.

**Tool allowlist   /   Deny everything else**

Discover allows search and paper. Read allows paper, passages and check_refs. Compare allows paper, passages, check_refs and compare. All three also allow the shared read, write and edit file tools inside the selected research workspace. Test every allowed and denied combination.

Evidence link or trace ID — Every allowed and denied mode/tool combination passed with synthetic plugins. Invalid arguments and malformed list and boolean outputs were blocked. Start events were committed before dispatch and finalized on the same step. Citation gates, configured call budgets and timeout retries passed. [Registry and policy](researchos/core/registry.py) · [Run context](researchos/core/context.py) · [Execution](researchos/core/execution.py) · [Controller tests](tests/core/test_controller.py)

**Open checks** — C22 needs corpus path containment and evidence-version validation. C28 needs active-run deadline enforcement across tools and providers. C29 needs detection of repeated identical calls within a run. C30 needs an explicit corrected-selection prompt for NOT_FOUND (the current reply carries needs_input and the failure code).

## Sessions, recovery and traces · day 4   /   4 h

Make each execution observable and safe to resume. A session groups interactions, a plan records one proposed task and a run records execution of a confirmed plan.

### Protect session state in JSONL

- [x] **C31** Persist the current plan revision, approval, ordered paper IDs, selection, counters, run state, result and timestamps. Validate the session identity and single parent chain in each file.
- [ ] **C32** Changing the question or paper selection supersedes earlier approval, even if the new request needs clarification. Rerendering Streamlit never approves a plan.
- [x] **C33** Atomically claim the current pending revision. Two simultaneous claims dispatch the skill once. Return an explicit busy result to the second caller.
- [x] **C34** Allow reads during execution. Flush each attempt before dispatch and commit final status and reply together.
- [x] **C35** After restart, restore the transcript, plan and trace. Continue interrupted work only on explicit /run within the original limits. Reuse matching checkpoints and require a new plan for changed operations. A read-only refresh cannot mark a live run abandoned.

### Keep replays cheap and inspectable

- [x] **C36** Repeat /run after completion. The saved reply is identical and the tool and model counters do not increase. A different session cannot fetch it.
- [x] **C37** Verify /resume and /trace perform no model or research calls. Preserve selected paper IDs for follow-up questions across restarts.
- [ ] **C38** Record ordered steps tied to session and run, with skill, tool, safe argument summaries, outcome, error code, timing and remaining budget. Keep public Event fields compatible.
- [x] **C39** Exclude API keys, confidential data, full PDFs and raw exception details from shared logs. Check sample trace exports for leaks.
- [ ] **C40** Connect the real discover, read and compare plugins in bootstrap.py. Verify the CLI, Streamlit and notebook runner use handle() instead of reading session files directly.

**Known v1 limitation**

Use one active planning client per session. A session-only /run cannot identify the revision displayed in another tab. Coordinate explicit plan IDs with Students 2 and 4 before supporting concurrent approvals.

Evidence link or trace ID — A local session lock protects the claim and the concurrent-run test returns busy to the second caller. JSONL restart tests preserved replies, selected IDs and event order with unchanged call counts. Three successive plans restored twelve visible messages and three distinct run IDs. Tests covered torn tails, invalid records and interrupted checkpoints. [Sessions](researchos/core/sessions.py) · [Controller tests](tests/core/test_controller.py) · [Session tests](tests/core/test_sessions.py)

**Open checks** — C32 needs Streamlit rerender verification. C38 needs safe argument summaries and remaining-budget details. C40 needs real discovery and comparison plugins, Streamlit and the benchmark runner.

The shared workspace tools now record relative file paths in the trace and persist expected file versions before mutations. The workspace tests cover cross-conversation sharing, project isolation, conflicting edits, and recovery after interruption. [Workspace tests](tests/core/test_workspace.py) · [Workspace demo](examples/v1/workspace_demo.py)

## Integration and efficiency · day 5   /   4 h

Prove correctness under failure before tuning. Freeze features at the end of day 5. Retain the same model, corpus, limits and scoring rules for the final paired evaluation.

### Run the acceptance scenarios

- [x] **C41** Plan discovery offline with zero tool calls. Run a fake search that times out once and succeeds. Reopen the JSONL session and repeat /run. The handler count stays at two.
- [x] **C42** Run the synthetic P01/P02 comparison. Expect two paper calls, two passages calls, one check_refs and one compare. Track model calls separately from the six tool calls.
- [x] **C43** For 84% on test versus 81% on validation, require done with incompatible and no winner. Removing the second excerpt yields insufficient without an invented score.
- [x] **C44** Match dataset, split, metric, protocol and units. Expect comparable and three percentage points. Neither the core nor the model should infer statistical significance.
- [ ] **C45** Run focused contract and core tests, then the full suite. Record failures. Smoke-test both clients with Student 2 and verify the benchmark uses real plugins.

### Measure the cost of a correct answer

- [ ] **C46** Use a monotonic timer. Separate total active latency, model time, retrieval, validation and storage. Exclude approval waits and avoid double-counting nested timings.
- [x] **C47** Record dispatched tool attempts, model calls, retries, input and output tokens per task. Mark missing usage unknown. Record failed trials as well as successes.
- [x] **C48** Verify explicit commands skip model routing and repeated valid results require no extra execution. Check traces for duplicate retrieval and needless model calls.
- [ ] **C49** Profile repeatable development cases before and after each change. Match model settings and cache conditions. Keep improvements only if accuracy and citation checks hold.
- [ ] **C50** Freeze limits, prompts, versions and test labels before final runs. Keep expected answers outside model context. Reset each trial to its declared initial state.

**Test commands   /   From the repository root**

```bash
python -m pytest -q tests/contracts tests/core
python -m pytest -q
```

Evidence link or trace ID — The offline discovery milestone made zero planning calls, recorded one timeout and one successful search attempt, and returned the same reply after reopening the file (two total handler calls). The synthetic comparison returned six tool calls and zero model calls. Incompatible, missing-evidence and matched-split variants passed. With shared file tools, focused tests passed (106 passed, 2 skipped), and the full suite passed (206 passed, 2 skipped). All three offline demos succeeded. Both skipped tests are opt-in live-provider smoke tests. [Controller tests](tests/core/test_controller.py) · [Comparison demo](examples/v1/demo.py) · [Usage accounting test](tests/core/test_sessions.py)

The terminal smoke test covered session switching, interrupting a scripted stream, reusing two checkpoints and replaying the completed answer.

**Open checks** — C45 still needs a Streamlit smoke test and a real-plugin benchmark. C46 needs separate validation and storage timings. C49 needs matched before/after profiling. C50 needs final evaluation settings and labels frozen with trial reset verification.

## Evaluation and release · days 6–7   /   3 h + 2 h

Student 1 owns the five control cases, the architecture explanation and the repository snapshot. Student 4 combines all team scores.

### Score the five held-out control cases

- [x] **C51** Missing ID. The agent requests the specific missing paper, returns needs_input and calls no research tool.
- [x] **C52** Blocked tool. A disallowed call produces a denial event, no handler invocation and no unauthorized result.
- [x] **C53** Timeout. The scripted fault triggers only the permitted retry. A repeated timeout leaves an actionable error and partial trace.
- [x] **C54** Exhausted budget. A required extra call is blocked at the configured cap. Counters, terminal status and stop reason agree.
- [x] **C55** Restored session. The transcript, last plan, selected IDs, result and event order survive reopening the session file. Replaying a completed plan does no new work.

### Deliver the evidence

- [ ] **C56** Write the S1 scores under evaluation/scores/. Supply Student 4 with outcomes, timings and trace IDs for both systems. Keep two practice cases separate from the five scored cases.
- [ ] **C57** Check the team totals with Student 4. Expect 20 held-out cases across two systems, 40 outputs. Separate injected faults, blocked proposals and agent-caused errors.
- [ ] **C58** Report success, tool errors per dispatched attempt, redundant actions, citation support and time or token costs. Mark zero denominators N/A. Explain one failure and its cause.
- [ ] **C59** Freeze code, pyproject.toml, requirements.lock, config.example.toml, tests and examples. Verify clean setup with Student 2. Remove keys, local databases, caches and private data.
- [ ] **C60** Submit architecture notes and two slides in submission/S1/. Cover limits and AI use. Rehearse 1:45 on clarification, permissions and zero research calls before approval.

**Release decision**

Keep unverified items open and name the affected integration. Label offline replays and simulated examples. Never present their timings as live Gemini measurements.

Evidence link or trace ID — All five declared S1 control scenarios passed as offline harness checks. S1-01 returned needs_input with zero research calls. S1-02 returned error with a blocked event and zero dispatched tools. S1-03 returned error after two timeouts. S1-04 stopped at two paper lookups. S1-05 restored a cited answer from a synthetic PDF with an unchanged plan, selection, events and call counts. [Held-out case definitions](evaluation/cases/S1/test.jsonl) · [Controller tests](tests/core/test_controller.py) · [Reading demo](examples/reading/demo.py)

**Open checks** — C56–C58 need paired harness and baseline scores, team totals and measured evaluation results. The score template has empty results. C59 needs release freeze and clean setup verification with Student 2. C60 has architecture notes and two slide drafts in place, with rehearsal verification pending. [S1 score template](evaluation/scores/S1.csv) · [Architecture notes](submission/S1/architecture.md) · [Slides](submission/S1/slides.md)

## Optional performance worksheet

Use the same development questions, model settings and data for both versions. Choose a change only after measuring the current bottleneck. This sheet is separate from the 60 release checks.

Change under test __________________________

Case IDs and repeats __________________________

Model and cache state __________________________

| Measure | Before | After |
| --- | --- | --- |
| Successful cases / total cases | | |
| Correct citations / citations checked | | |
| Median active time (ms) | | |
| Median model time (ms) | | |
| Median retrieval time (ms) | | |
| Model calls per case | | |
| Tool attempts per case | | |
| Input tokens per case | | |
| Output tokens per case | | |
| Wrong or unsupported answers | | |

Exclude approval waits. Compare timings on the same passing cases. Mark unknown counts N/A and report failures separately. Preserve correctness, citation support and correct refusals.

### Only if profiling shows a bottleneck

- Try one structured extraction for both papers if it preserves evidence quality.
- Cache validated reads by paper version, parser, query and retrieval settings. Invalidate stale entries.
- Parallelize independent reads only after testing limits, cancellation and event order.

Decision and reason __________________________
