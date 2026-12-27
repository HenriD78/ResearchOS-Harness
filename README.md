<p align="center">
  <img src="docs/assets/researchos.svg" width="104" height="104" alt="ResearchOS logo">
</p>

<h1 align="center">ResearchOS</h1>

<p align="center">
  A lightweight Python harness for scientific research.<br>
  Review the plan, approve the tools, and trace each answer back to its evidence.
</p>

<p align="center">
  <a href="pyproject.toml"><img alt="Python 3.12 or newer" src="https://img.shields.io/badge/python-3.12%2B-3776AB?style=flat-square&amp;logo=python&amp;logoColor=white"></a>
  <a href="config.example.toml"><img alt="Providers: Ollama and Gemini" src="https://img.shields.io/badge/models-Ollama%20%2F%20Gemini-0F766E?style=flat-square"></a>
  <a href="LICENSE"><img alt="License: MITNC-1.0" src="https://img.shields.io/badge/license-MITNC--1.0-475569?style=flat-square"></a>
</p>

<p align="center">
  <a href="#quickstart">Quickstart</a> ·
  <a href="#terminal">Terminal</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#deep-paper-understanding">PDF reading</a> ·
  <a href="#models">Models</a> ·
  <a href="#baselines">Baselines</a> ·
  <a href="examples/v1/README.md">Plugin guide</a>
</p>

## Quickstart

Start the terminal from the repository root with Python 3.12 or newer.
The offline demo uses two synthetic papers and works without a model or API key.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -c requirements.lock -e '.[test]'
researchos --demo
```

On Windows, run these commands in PowerShell. They work without activating
the virtual environment or enabling symbolic links.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -c requirements.lock -e ".[test]"
.\.venv\Scripts\python.exe -m researchos.ui.cli --demo
```

Use `/pdf papers/study.pdf` or `/pdf papers\study.pdf` for workspace PDFs.
Tests that require creating a symbolic link skip if Windows denies that privilege.

Try these commands in the terminal. The first run streams two scripted claims through
the reading skill's citation checks. The second compares the two synthetic experiments.

```text
/read P01 What was the retrieval accuracy?
/run
/compare P01 P02 Compare retrieval accuracy
/run
/trace
```

| Paper | Accuracy | Evaluation split |
|:------|---------:|:-----------------|
| P01   | 84%      | Test             |
| P02   | 81%      | Validation       |

**Verdict · `incompatible`** — The papers used different evaluation splits, so the scores cannot establish which method performed better.

For the original noninteractive JSON example, run `python -m examples.v1.demo`. It
automatically approves one comparison in a temporary conversation.

## Terminal

Install the reading extra, configure [Ollama or Gemini](#models), then select an existing
research folder. You can also launch the client with `python -m researchos.ui.cli`.

```sh
python -m pip install -c requirements.lock -e '.[reading]'
researchos --workspace ~/Papers --session experiments
```

To start a new project, launch `researchos` and enter `/workspace new Transformers`.
The terminal starts a fresh conversation in the new folder. Names can include spaces.
Each Markdown file starts with a heading. Add your own PDFs to `papers/`.

```text
.researchos/workspaces/Transformers/
├── papers/
├── notes/
│   └── reading-notes.md
├── comparisons/
│   └── experiments.md
└── reports/
    └── literature-review.md
```

Return with `/workspace open Transformers`, then use `/continue` or `/sessions` to
resume a conversation. Creating a workspace with an existing name leaves it untouched.

In the terminal, `/list` shows folders opened by the CLI with the same session storage.
The active workspace appears first. Use `/list papers` to see PDFs in that folder
and its subfolders. Type `/pdf ` or `/pdf papers/` to browse matching PDFs, or
press Tab to open the completion menu. Spaces are fine.
The same menu suggests workspace names, conversation IDs, citation numbers and
known paper IDs. Research commands also offer editable question starters.

```text
/list
/list papers
/pdf experiments/my paper.pdf
/read How was the test set constructed?
/run
```

The top border of the prompt shows the active workspace name. Use `/status` for its path.
The terminal shows the plan and permissions before execution. Press Enter or click
**Approve** to start. Click **No · Revise** (or type `n` and press Enter) to add
feedback to the question and review the revised plan. During execution, it shows
tool calls, retries, model activity, elapsed time and budget usage. When the model
streams a citation first, the terminal checks its quote and displays the sentence
as it arrives. The validated answer replaces the draft. Use `/trace` for operation
details, including retrieval and fallback information.

After an answer, scroll and select text as usual in your terminal. Press **F2** to
open the citations above the prompt. Click a citation to reveal or hide its quote.
The ‹ and › controls switch between cited answers, including after `/resume`.
Press **Esc** or **F2** to close the panel and return to normal scrolling and selection.

Use `/sources` for keyboard navigation with ↑, ↓, Enter, Space, ←, → and Esc, or
`/sources 2` to print the second excerpt from the latest cited answer. Check that
the quote on the indicated PDF page supports the claim. Mouse controls require an
interactive terminal with mouse reporting. Redirected output skips animation and
`/sources` prints all excerpts from the latest cited answer.

The prompt shows cumulative input and output tokens for the current conversation.
`/status` breaks them down by direction. Counts include routing, summaries and answer
generation. A `≥` marks a partial total when a provider omits counts. The history
estimate uses four characters per token and shows the percentage of the configured
history budget. It can drop after compaction while the cumulative total keeps growing.
Use `/new` to start at zero or `/resume` to restore a conversation's totals.

| Action | Command or key |
|---|---|
| Plan a task | Type a question, `/plan`, `/read`, `/research` or `/compare` with a question |
| Approve or continue an interrupted plan | Enter, click Approve, or `/run` |
| Revise a pending plan | Click No · Revise or type `n` and press Enter, then describe changes |
| Open or close inline citations | F2 to toggle, Esc to close |
| Browse citations or print one excerpt | `/sources` or `/sources 2` |
| Inspect events, tools or usage | `/trace`, `/tools`, `/status` |
| Create or open a named workspace | `/workspace new <name>` or `/workspace open <name>` |
| List workspaces or papers | `/list` or `/list papers` |
| Start a conversation | `/new [name]` or Ctrl+N |
| Switch conversations | `/resume`, `/sessions` or Ctrl+O, then type to filter and use ↑ ↓ Enter or Esc |
| Resume by ID or latest activity | `/resume <id>` or `/continue` |
| Complete commands and arguments | Type `/` or an argument, use Tab or ↑ ↓ to select |
| Interrupt work | Ctrl+C |
| Clear the terminal | `/clear` or Ctrl+L |
| Reset ResearchOS and exit | `/reset`, then type `RESET` to confirm |
| Get help or exit | `/help`, `/exit` or Ctrl+D |

**Reset permanently deletes all files in the default workspace (`.researchos/workspace/`)
and named workspaces (`.researchos/workspaces/`), including PDFs.**
It also clears all live and demo conversations, plans, traces, checkpoints and remembered
workspace paths in the configured session store. External project folders keep their
files. ResearchOS preserves `config.toml`, `.env` and legacy SQLite databases.
Press Enter to cancel. A successful reset exits the CLI so the next launch starts fresh.

Conversations save automatically from the first planning request. Reopen the same
workspace from the same working directory with `--resume` for the picker, `--continue`
for the latest session or `--session <id>` to open or create a named one. A resumed
conversation restores the transcript and pending plan. Press Enter to continue interrupted
work. Selecting another PDF requires a new question. Keep session files private.

Live mode currently supports workspace PDF reading. Discovery and comparison await
their live plugins. Use `--demo` for the synthetic workflows and their separate saved
conversations. The shared file tools are available to approved skills.

## How it works

The [controller](researchos/core/controller.py) exposes one Python entry point,
`handle(request) → Reply`. A client sends one of four actions for a given session.

| Action | What happens |
|:-------|:-------------|
| `plan` | Select a skill, show the paper IDs and permitted tools, or ask for missing details. No research tools run. |
| `run` | Approve the latest plan and execute it. Repeating a completed run returns the saved answer. |
| `resume` | Restore the full visible conversation in `messages`, plus the latest plan, answer and events. |
| `trace` | Inspect the latest plan's ordered events, including calls, timings and failures. |

The default budget allows **8 tool attempts**, **3 model calls** and **1 retry** for a transient tool failure.
Routing and model-generated summaries count toward the model budget.

Each model call has a 180-second limit within 240 seconds of active work.
Ctrl+C records elapsed time when the session can be saved. After a process crash,
an unfinished call costs its full time reservation. If an older `config.toml` sets
`timeout = 300`, remove that override to use the current default and make a fresh plan.

Each session ID identifies one linear conversation under `.researchos/sessions/`.
Reusing the ID restores the last selected paper and the latest discovery ranking.
After an interruption, approve continuation with `run` to reuse completed operations within
the original limits. Recent questions and answers stay in context alongside a summary of older
turns. The full transcript stays available through `resume`.

The JSONL store starts fresh. Existing SQLite files stay on disk. A legacy `database` path
such as `study.db` selects the adjacent `study/` directory. Set `session_dir` to override it.
See the [session examples](examples/v1/README.md#conversation-history).

Select a research project folder with `build(workspace=Path(...))` or the
`workspace_dir` configuration option. Its conversations share notes and reports
through the core `read`, `write` and `edit` tools. Each project has its own session
history. Try `python -m examples.v1.workspace_demo` for an offline example.
See the [workspace tool contract](examples/v1/README.md#research-workspaces-and-file-tools).

To add a skill, start with the [plugin guide](examples/v1/README.md#team-plugin-contract)
and [shared Python types](researchos/contracts.py). Each skill calls tools through
`ctx.call()` and requests structured model responses through `ctx.generate()`.

## Deep Paper Understanding

The optional `reading` extra installs PyMuPDF for text extraction and page citations.
From the repository root, activate your virtual environment and run the offline demo.

```sh
python -m pip install -c requirements.lock -e ".[reading]"
python -m examples.reading.demo
```

The demo creates a two-page PDF, cites the result on page 2 and returns `insufficient`
for a follow-up with no supporting evidence. It supplies its own one-paper catalog
while the shared `paper()` tool is pending. The core and both baselines work without PyMuPDF.

See the [reading guide](docs/evidence.md#try-it) to try a local PDF with your configured model.

## Models

Copy [config.example.toml](config.example.toml) to `config.toml` in the repository root to change providers or execution limits.

- **Ollama** is the default. Start Ollama with `qwen3.5:4b` installed locally, or set
  `ollama_model` to an installed tag. The harness connects to `127.0.0.1:11434` and never downloads models.
- **Gemini** is optional. Install `python -m pip install -c requirements.lock -e '.[gemini]'`,
  set `provider = "gemini"` and supply `GOOGLE_AI_STUDIO` in your environment or a local `.env` file.
  Google receives the prompt and any evidence included by the skill.
- **EmbeddingGemma** is recommended for PDF passage retrieval with either generation
  provider. Install it locally for semantic search. ResearchOS automatically falls back to
  BM25 if the embedding model is unavailable or fails. Set `retrieval = "bm25"` to use
  lexical retrieval offline.

```sh
ollama pull qwen3.5:4b
ollama pull embeddinggemma-2:440m
```

| Model or dependency | Requirement |
|---|---|
| PyMuPDF (reading extra) | PDF reading |
| `qwen3.5:4b` | Default local answer generation |
| `embeddinggemma-2:440m` | Recommended for semantic passage retrieval, optional for ResearchOS |
| BM25 | Built into ResearchOS |

With `retrieval = "auto"` (the default), each controller caches embeddings for up to
12 papers in memory. Embedding retrieval has a 15-second deadline by default
(`embedding_timeout`), bounded by the configured timeout.
See the [retrieval benchmark](submission/S1/retrieval_benchmark.md) for the selection results.

## Baselines

Both experiments use the same [development questions](baseline%201/data/dev_questions.jsonl)
and local generation model. Each has its own setup instructions and results directory.

| Experiment | Method | Required Ollama models |
|:-----------|:-------|:-----------------------|
| [Baseline 1 · Single prompt](baseline%201/README.md) | Answer from the model's existing knowledge. | `qwen3.5:4b` |
| [Baseline 2 · Fixed RAG](baseline%202/README.md) | Retrieve passages from 30 paper summaries and log the ranked evidence alongside each answer. | `qwen3.5:4b`, `nomic-embed-text:latest` |

<details>
<summary>Run both experiments from the repository root</summary>

```sh
(cd "baseline 1" && python -m researchos.baseline_1 --input data/dev_questions.jsonl)
(cd "baseline 2" && python -m researchos.baseline_2 --input data/dev_questions.jsonl)
```

</details>

## Development

Install the reading and test extras to include PDF extraction, retrieval and reading tests.
Without PyMuPDF, pytest skips those modules.

```sh
python -m pip install -c requirements.lock -e ".[reading,test]"
python -m pytest -q
```

[Live provider tests](examples/v1/README.md#configuration-and-live-smoke-tests) are opt-in.
See the [architecture notes](submission/S1/architecture.md) for the execution flow and recovery limits.

## License

[MITNC-1.0](LICENSE)
