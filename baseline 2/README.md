# ResearchOS

[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-red.svg)](https://github.com/the-shop/mitnc/blob/main/LICENSE)

## Baseline 2 · fixed retrieval-augmented generation

This implements Baseline B on page 13 of the ResearchOS proposal. Each question
gets one search over a frozen corpus and one fresh Ollama generation. The model
receives the highest-scoring passages and a fixed prompt asking for numbered
citations, limits on conclusions and clarification when needed. There is no
query rewriting, live search, conversation history or citation verification.

### Run locally

Use Python 3.12 or later and a local Ollama server with `qwen3.5:4b` and
`nomic-embed-text:latest` installed. The CLI uses the Python standard library,
checks both tags on loopback, rejects cloud models and never downloads models
or papers. Keep both baseline directories together. The source checkout imports
the client and evaluation helpers from Baseline 1 without symbolic links.
The offline tests check that both baselines use identical development questions.

If you need to start Ollama, run this in another terminal.

```sh
OLLAMA_NO_CLOUD=1 OLLAMA_HOST=127.0.0.1:11434 ollama serve
```

From the repository root, run the page 15 demonstration or the development batch.

```sh
cd "baseline 2"
python3 -m researchos.baseline_2 \
  --question "Does self-reflection improve the reasoning capabilities of large language models?"

python3 -m researchos.baseline_2 --input data/dev_questions.jsonl
```

Single-question mode prints the answer to standard output and the ranked
source list to standard error. Both modes report progress and the results path
on standard error. Use `--help` for all options.

| Option | Default | Meaning |
| --- | --- | --- |
| `--model` | `qwen3.5:4b` | Local generation model |
| `--embedding-model` | `nomic-embed-text:latest` | Local encoder for passages and questions |
| `--corpus` | Bundled JSONL | Frozen passage collection |
| `--top-k` | `6` | Maximum passages per question |
| `--temperature` | `0` | Sampling temperature |
| `--max-tokens` | `2048` | Maximum generated tokens per answer |
| `--timeout` | `180` | Socket timeout in seconds |
| `--port` | `11434` | Ollama port on `127.0.0.1` |

### Corpus and retrieval

The [development corpus](researchos/baseline_2/corpus.jsonl) contains one
short paraphrase per paper for 30 papers on LLMs, agents and retrieval. Each
entry links to a specific arXiv version and identifies the relevant section
or table. Abstract summaries have limited coverage. Missing evidence in this
corpus cannot establish that a paper lacks a result.

To use full-text passages, split papers into chunks in advance and pass
`--corpus path/to/passages.jsonl`. Each UTF-8 line needs six nonempty strings.
Give every passage a unique `id` and repeat the same `paper_id` across a paper's
passages. An optional seventh string, `authors`, supplies the attribution for
the prompt. This example summarizes [Section 3.5](https://arxiv.org/abs/1706.03762v7).

```json
{"id":"1706.03762-s3.5","paper_id":"1706.03762","title":"Attention Is All You Need","source":"https://arxiv.org/abs/1706.03762v7","location":"Section 3.5","authors":"Vaswani et al.","text":"Positional encodings give the Transformer information about token order."}
```

The runner validates the questions and corpus before inference. It embeds
titles and passage text once per run in batches of up to 32. Nomic prefixes
`search_document:` and `search_query:` stay fixed even if the encoder changes.
Embedding requests disable truncation. Choose chunks that fit the encoder and
keep the combined prompt within the generation model's context window.

Each search embeds only the question and ranks all passages by cosine
similarity. Ties follow file order. The first six passages, or all passages
in a smaller corpus, go into the prompt even when similarity is low. Six
was chosen during development because [Self-Refine](https://arxiv.org/abs/2303.17651v2)
ranked sixth on the demonstration question. This lets the model compare it
with [Huang et al.](https://arxiv.org/abs/2310.01798v2) using the same cutoff
as every other question.

### Results and evaluation

The [Baseline 1 question format](../baseline%201/README.md#batch-format-and-results)
applies here. The optional question ID and category are logged separately.
Run outputs go to `results/baseline_2_<UTC timestamp>/`, ignored by Git.

- `results.jsonl` records each question, prompt, answer, model settings, status,
  error and chat token counts. It also stores the embedding tag, corpus SHA-256,
  passage count, cutoff and ranked passages with scores, IDs and source links.
  Citation numbers refer to ranks within that answer.
- `summary.csv` uses Baseline 1's columns. Latency includes query embedding,
  ranking and generation. The JSON log separates retrieval time in
  `retrieval_ms`. Count `index_ms` once per run, even though each row carries it.

A failed query embedding skips generation for that question. A failed chat
preserves the retrieved context. Both errors are recorded and the batch
continues. Model or index setup failures stop the run. Exit codes are `0` for
completed generations, `1` for errors or truncation and `2` for invalid input.

For comparison with the future harness, use the same frozen corpus, model
and generation settings. Compare retrieved paper IDs against annotated
relevant papers and inspect whether each citation supports the claim.
Successful generation alone says nothing about factual accuracy. Keep the
eight development questions separate from the proposed 40 evaluation cases.

Run `pytest -q` here for offline tests or from the repository root for both
baselines. To set up an isolated test environment, run the following commands
inside this directory.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[test]'
.venv/bin/python -m pytest -q
```
