# ResearchOS

[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-red.svg)](https://github.com/the-shop/mitnc/blob/main/LICENSE)

## Baseline 1 · one research prompt

This is the first comparison system from page 13 of the ResearchOS proposal.
Each question gets a fresh conversation with one fixed prompt and one local
Ollama generation. The model answers from its own knowledge. It has no search,
paper collection, tools, conversation history or citation verification.
Treat all references and numerical claims as unverified.

### Run locally

Use Python 3.12 or later and Ollama with `qwen3.5:4b` already installed.
The CLI uses the Python standard library and needs no package installation
or API key. From the repository root, enter the baseline directory before
running the commands below.

```sh
cd "baseline 1"
```

If you need to start Ollama, run this in another terminal. It disables cloud
features for that server process only.

```sh
OLLAMA_NO_CLOUD=1 OLLAMA_HOST=127.0.0.1:11434 ollama serve
```

If that port is in use, use the existing local server or start a separate
one on `127.0.0.1:11435` and add `--port 11435` to the Python commands.
The CLI checks the model list on loopback before sending questions. It rejects
missing and cloud models and never downloads a model.

Run the demonstration from page 15 or the eight development questions.

```sh
python3 -m researchos.baseline_1 \
  --question "Does self-reflection improve the reasoning capabilities of large language models?"

python3 -m researchos.baseline_1 --input data/dev_questions.jsonl
```

Single-question mode prints the answer to standard output. Both modes print
progress and the local run directory to standard error. Use `--help` for options.

| Option | Default | Meaning |
| --- | --- | --- |
| `--model` | `qwen3.5:4b` | Exact installed tag from `ollama list` |
| `--temperature` | `0` | Sampling temperature |
| `--max-tokens` | `2048` | Maximum generated tokens per answer |
| `--timeout` | `180` | Socket timeout in seconds |
| `--port` | `11434` | Ollama port on `127.0.0.1` |

### Batch format and results

Supply one UTF-8 JSON object per line. Only the nonempty `question` text is
inserted into the prompt. The optional `id` must be a unique string and defaults
to the line number. The optional `category` is used for later analysis.

```json
{"id":"example-01","category":"methodology","question":"How does ReAct use observations?"}
```

The CLI validates the entire file before inference, then processes questions in
order. A failed request is recorded once and the batch continues.
Each run writes two files under `results/baseline_1_<UTC timestamp>/`, ignored by Git.
Historical runs retain the prompt version recorded when they were generated.

- `results.jsonl` contains the exact rendered prompt, prompt version, raw answer,
  configuration, timestamp, status, error, latency, token counts and stop reason.
- `summary.csv` contains one row per attempt for comparing completion rates,
  elapsed time and token usage. Latency includes local queue and model loading
  time for the chat request. Missing counts remain blank.

A `success` means the model finished generating. A `truncated` answer reached
the token limit and is preserved for inspection. An `error` indicates a failed
request. Exit codes are `0` for all successful generations, `1` for runtime
failures or truncation, and `2` for invalid arguments or malformed batch data.

### Evaluation and tests

Keep the eight development examples separate from the proposed 40 annotated
evaluation scenarios. Use the same questions, model and generation settings
when comparing future systems. Review claims and citations against the annotated
evidence to measure factual accuracy, hallucinations, task success and abstention.
Retrieval recall does not apply to this baseline. When changing the template,
update `PROMPT_VERSION` so runs stay distinguishable.

Run offline tests with `pytest -q`. To install the optional test dependencies
in a fresh environment, use the following commands.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[test]'
.venv/bin/python -m pytest -q
```
