# Corpus sources

Status: **complete 12-paper corpus.** `manifest.json` contains official titles,
publication years, and abstracts retrieved from the arXiv API for all 12 versioned
PDFs stored under `corpus/pdfs/`. Every PDF was verified with PyMuPDF for valid
structure and extractable text.

## Layout

```text
corpus/
├── manifest.json   # 12 entries matching researchos.contracts.Paper
├── SOURCES.md      # provenance and comparable-pair documentation
└── pdfs/           # 12 versioned arXiv PDFs (<arxiv_id>.pdf)
```

Each manifest entry has exactly the six `Paper` fields: `id`, `title`, `year`,
`abstract`, `source_url`, and `pdf_path` (relative to `corpus/`). Paths outside
`corpus/` are rejected by `researchos.discover.catalog.load_catalog`.

## Provenance table

| ID | Title | arXiv version | Year | Pages | Source URL | PDF file | SHA-256 |
|---|---|---|---:|---:|---|---|---|
| P01 | Attention Is All You Need | `1706.03762v7` | 2017 | 15 | https://arxiv.org/abs/1706.03762v7 | `pdfs/1706.03762v7.pdf` | `bdfaa68d8984f0dc02beaca527b76f207d99b666d31d1da728ee0728182df697` |
| P02 | ReAct: Synergizing Reasoning and Acting in Language Models | `2210.03629v3` | 2022 | 33 | https://arxiv.org/abs/2210.03629v3 | `pdfs/2210.03629v3.pdf` | `f285b0971ae4a790e402fb93966bed3adde2cf0a04977d08b2b40d6ab0cace69` |
| P03 | Self-Refine: Iterative Refinement with Self-Feedback | `2303.17651v2` | 2023 | 54 | https://arxiv.org/abs/2303.17651v2 | `pdfs/2303.17651v2.pdf` | `81e44592314d80218ad108d3490cd0b84ba5962fefd5c84819987afd77a57087` |
| P04 | Large Language Models Cannot Self-Correct Reasoning Yet | `2310.01798v2` | 2023 | 17 | https://arxiv.org/abs/2310.01798v2 | `pdfs/2310.01798v2.pdf` | `15e1731e255ec6b217792a1e077926807da77e8e46b69e6c57dda30d67794761` |
| P05 | Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks | `2005.11401v4` | 2020 | 19 | https://arxiv.org/abs/2005.11401v4 | `pdfs/2005.11401v4.pdf` | `23e3249e9a1e75418d82efecab0ea8c4d033b89c93742f63208d47ce01f21233` |
| P06 | Leveraging Passage Retrieval with Generative Models for Open Domain Question Answering | `2007.01282v2` | 2020 | 6 | https://arxiv.org/abs/2007.01282v2 | `pdfs/2007.01282v2.pdf` | `f1ee7e927c3fb31beb2146f8c205692a91b40dadd65d80e025c6686e4d430953` |
| P07 | Dense Passage Retrieval for Open-Domain Question Answering | `2004.04906v3` | 2020 | 13 | https://arxiv.org/abs/2004.04906v3 | `pdfs/2004.04906v3.pdf` | `3e67fc1a9977715acf722d85f0b7d124b03715e975f6310a4d6c12094190912f` |
| P08 | Self-RAG: Learning to Retrieve, Generate, and Critique through Self-Reflection | `2310.11511v1` | 2023 | 30 | https://arxiv.org/abs/2310.11511v1 | `pdfs/2310.11511v1.pdf` | `d9eaa1398abac0df67a9d0933a5bf8b6d9d83d2e72da2a486073cd842dd52978` |
| P09 | Reflexion: Language Agents with Verbal Reinforcement Learning | `2303.11366v4` | 2023 | 19 | https://arxiv.org/abs/2303.11366v4 | `pdfs/2303.11366v4.pdf` | `6059b6f89fea9959bd3dab553fbb97756a3dfb1b15e3cbab2fbf3ab6664333bd` |
| P10 | CRITIC: Large Language Models Can Self-Correct with Tool-Interactive Critiquing | `2305.11738v4` | 2023 | 78 | https://arxiv.org/abs/2305.11738v4 | `pdfs/2305.11738v4.pdf` | `ed5cbff53c8ff550b72d6abba0d7e4d83c5d214d61d0fafde10cbe4bbfc31a5b` |
| P11 | Chain-of-Thought Prompting Elicits Reasoning in Large Language Models | `2201.11903v6` | 2022 | 43 | https://arxiv.org/abs/2201.11903v6 | `pdfs/2201.11903v6.pdf` | `7d9f878c23b460e4566aa4ec9201b1abfb3b8faefb2b1356e411cb90fef72a12` |
| P12 | Lost in the Middle: How Language Models Use Long Contexts | `2307.03172v3` | 2023 | 18 | https://arxiv.org/abs/2307.03172v3 | `pdfs/2307.03172v3.pdf` | `653b29619eae2ae4b361d7bdcdc06db4bedcb1b0eabe31814036beca8c1af0b1` |

## Comparable pairs for Student 4 (`/compare`)

The corpus intentionally includes two high-value pairs designed for scientific
comparison and compatibility analysis:

### 1. P03 vs. P04 — Self-correction in reasoning (`Self-Refine` vs. `LLMs Cannot Self-Correct Reasoning Yet`)

- **Papers:**
  - **P03 (`2303.17651v2`):** Madaan et al. (2023), *Self-Refine: Iterative Refinement with Self-Feedback*.
  - **P04 (`2310.01798v2`):** Huang et al. (2023), *Large Language Models Cannot Self-Correct Reasoning Yet*.
- **Shared scope:** Both papers evaluate iterative self-correction / self-refinement of large language models (including GPT-3.5 / GPT-4) on reasoning benchmarks such as **GSM8K** (math word problems).
- **Compatibility & experimental conditions to check:**
  - **Feedback and stopping protocol:** P04 explicitly distinguishes *intrinsic self-correction* (no external oracle or ground-truth label used for stopping/feedback) from settings that use oracle stopping or carefully engineered initial vs. refinement prompts.
  - **Initial prompt quality & task scope:** P03 averages gains across 7 diverse tasks (including open-ended generation, sentiment, and code optimization where self-feedback helps), whereas P04 focuses on reasoning benchmarks (GSM8K, CommonSenseQA, HotpotQA) and shows accuracy can stagnate or degrade without external feedback.
  - **Use for Student 4:** Supports testing whether extracted `Finding` records share the exact dataset, split, metric, backbone model, and feedback/stopping protocol before declaring `comparable` vs. `incompatible`.

### 2. P05 vs. P06 — Generative retrieval-augmented Open-Domain QA (`RAG` vs. `FiD`)

- **Papers:**
  - **P05 (`2005.11401v4`):** Lewis et al. (2020), *Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks* (RAG-Sequence / RAG-Token).
  - **P06 (`2007.01282v2`):** Izacard & Grave (2020), *Leveraging Passage Retrieval with Generative Models for Open Domain Question Answering* (Fusion-in-Decoder, FiD).
- **Shared scope:** Both papers evaluate retrieval-augmented sequence-to-sequence models on the same standard open-domain QA benchmarks — **Natural Questions (NQ)** and **TriviaQA** — using **Exact Match (EM)** on the standard open-domain test splits over Wikipedia passages retrieved with DPR.
- **Compatibility & experimental conditions to check:**
  - **Direct comparison:** On NQ open-domain test EM (and TriviaQA open-domain test EM when using the same split), P05 and P06 report directly comparable Exact Match scores on the same benchmark and metric (`comparable` when dataset, split, and metric align).
  - **Protocol differences to note:** P05 marginalizes over a small number of retrieved passages (typically 5–10) with BART-large, whereas P06 (FiD) encodes up to 100 passages independently and fuses them in the T5-base / T5-large decoder. Student 4 should also guard against comparing mismatched TriviaQA splits (e.g., open-domain test vs. TQA-Wiki/filtered splits) or mismatched metrics.
