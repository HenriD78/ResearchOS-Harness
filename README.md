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
  <a href="#how-it-works">How it works</a> ·
  <a href="#deep-paper-understanding">PDF reading</a> ·
  <a href="#models">Models</a> ·
  <a href="#baselines">Baselines</a> ·
  <a href="examples/v1/README.md">Plugin guide</a>
</p>

## Quickstart

Run the offline demo from the repository root with Python 3.12 or newer.
It uses two synthetic papers and a temporary JSONL conversation file. You can try it without a model or API key.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -c requirements.lock -e '.[test]'
python -m examples.v1.demo
```

**Did P01 outperform P02 on retrieval accuracy?** The [demo](examples/v1/demo.py) prints a plan,
automatically approves it, then returns a JSON answer and a trace of six tool calls.

| Paper | Accuracy | Evaluation split |
|:------|---------:|:-----------------|
| P01   | 84%      | Test             |
| P02   | 81%      | Validation       |

**Verdict · `incompatible`** — The papers used different evaluation splits, so the scores cannot establish which method performed better.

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
