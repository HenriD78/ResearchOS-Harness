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
  B <--> J[(SQLite)]
  F --> J
```

The design adapts [Pi's on-demand skill loading](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/skills.md)
and [OpenCode's tool permissions](https://opencode.ai/docs/permissions/).
A skill controls its sequence of calls. Python validates the arguments and results,
tracks where evidence came from and enforces the approved paper selection. Student 3's
checker verifies the excerpts and Student 4's comparison tool decides compatibility.
The harness checks that the returned references and verdict agree with those decisions.
Human review still determines whether the evidence supports every sentence.

A run starts with eight tool attempts, three model calls including routing, and
one retry for a transient tool fault. The controller stores attempts before dispatch,
then saves each successful typed result and its event together. After interruption,
explicit reapproval lets the controller replay matching checkpoints. It refuses to
replay a changed operation. A completed run returns the recorded reply. A local
session lock prevents concurrent approval from duplicating work.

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
