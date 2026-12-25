# Core harness and session control

ResearchOS separates the choice of a research task from permission to perform it.
Both interfaces and the evaluation runner send a typed request to one Python controller.
The controller first checks explicit shortcuts, selected paper IDs and rules for clear
requests. A single structured classification call can resolve other requests. Missing
information prompts a clarification. Planning runs zero research tools.

```mermaid
flowchart LR
  A[Client] --> B[Controller]
  B --> C[Route and plan]
  C --> D{Approved?}
  D -->|No| A
  D -->|Yes| E[One fixed skill]
  E --> F[Restricted context]
  F --> G[Validated tools]
  F --> H[Ollama or Gemini]
  G --> I[Evidence and answer checks]
  H --> I
  I --> A
  B <--> J[JSONL session log]
  F --> J
```

The design adapts [Pi's on-demand skill loading](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/skills.md)
and [OpenCode's tool permissions](https://opencode.ai/docs/permissions/).
A skill controls its sequence of calls. Python validates the arguments and results,
tracks where evidence came from and enforces the approved paper selection. Student 3's
checker verifies the excerpts and Student 4's comparison tool decides compatibility.
The harness checks that the returned references and verdict agree with those decisions.
Human review still determines whether the evidence supports every sentence.

A session maps to a single file under `.researchos/sessions/`. Each timestamped entry
links to the previous entry. The controller reconstructs the transcript, selected
paper, ranked results and latest run by reading this chain. The first question doubles
as the start of a plan revision. Approval creates a separate run ID. The transcript
appears on `resume` and the latest plan's events appear on `trace`.

Following [Pi's compaction approach](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/compaction.md),
the model receives a summary plus recent turns. A compaction entry records the
summary and the first retained message. Older messages remain in the file. If the
model budget is tight or summarization fails, the controller uses local excerpts.
The input budget uses an estimate of four characters per token.

A run starts with eight tool attempts, three model calls including routing and compaction, and
one retry for a transient tool fault. The controller stores attempts before dispatch,
then saves each successful typed result and its event together. After interruption,
explicit reapproval lets the controller replay matching checkpoints. It refuses to
replay a changed operation. A completed run returns the recorded reply. A local
session lock prevents concurrent approval from duplicating work. Only the writer
repairs an incomplete final line. Invalid interior records stop recovery.

A controller is bound to an existing research workspace. The canonical folder path
identifies its private session directory. Every conversation can use the shared
`read`, `write` and `edit` tools after plan approval. File mutations carry expected
versions and persist their intent before atomic replacement. Recovery recognizes
completed changes by their content hash. File locks coordinate concurrent conversations
in the same workspace. File reads supply context and scientific claims still require
verified paper evidence.

The shared passage tool uses local EmbeddingGemma cosine similarity by default and falls
back to BM25 on embedding failure. Each controller caches vectors for up to 12 papers in
memory, keyed by PDF content, extracted text and model digest. Embedding requests stay within
the authorized passage operation and their count and fallback reason are saved in the trace.
Checkpoint replay uses the stored passages and metadata. The
[retrieval benchmark](retrieval_benchmark.md) records the model selection experiment.

## Tests and limitations

Offline tests exercise permissions, invalid output, budget accounting, approval,
simultaneous clients, citation failures and recovery in a new Python process.
The P01/P02 example uses synthetic data. Benchmark scores require the integrated
research plugins and Student 4's matched baseline. The score sheet remains blank
until those runs are available. Keep development prompts separate from test labels.

The controller runs trusted local plugins on one host. It cannot terminate a
misbehaving Python tool. Each tool must implement its own timeout. A process
failure between an external call and its checkpoint can cause an unfinished call
to be repeated, so tools must tolerate repetition. Future work could isolate
untrusted tools and add distributed coordination if the deployment requires it.

## Contribution and AI use

Student 1's workstream covers contracts, routing, provider adapters, execution
limits, persistence, plugin wiring and control tests. Codex assisted with the
implementation, test fixtures and documentation. The team should verify this
section against its final integration and measured results before submission.
