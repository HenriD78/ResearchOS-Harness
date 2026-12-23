# ResearchOS

[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-red.svg)](https://github.com/the-shop/mitnc/blob/main/LICENSE)

[Baseline 1](baseline%201/README.md) answers each scientific question with a single
prompt to a local Ollama model. Its directory contains the Python project,
development questions, tests and instructions for running the experiment.

```sh
cd "baseline 1"
python3 -m researchos.baseline_1 --help
```

[Baseline 2](baseline%202/README.md) runs fixed retrieval-augmented generation
over a frozen set of paper summaries. It uses the same generation model and
development questions as Baseline 1 and logs the ranked evidence for each answer.

```sh
cd "baseline 2"
python3 -m researchos.baseline_2 --input data/dev_questions.jsonl
```

Run `pytest -q` from the repository root to test both baselines offline.
