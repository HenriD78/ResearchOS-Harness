# Does EmbeddingGemma improve passage retrieval?

**Decision. Use EmbeddingGemma as the default passage retriever, with BM25 available when the embedding model is unavailable or disabled.** Dense retrieval found the target for 17 more questions than BM25. The best hybrid gained three more hits on the paper that inspired it and none on fresh papers. Its extra query cost is hard to justify on these results.

This is a local retrieval experiment using the actual ResearchOS PDF parser and BM25 function. At the time of this experiment, the application used BM25. The experiment bypasses planning, generation and citation checks. It measures the four passages available to the reading skill. It cannot establish answer accuracy or citation support.

## Results

The [recorded run](retrieval_benchmark.json) used 1,518 passages across nine versioned PDFs from the Baseline 2 paper list. Each query searched only its selected PDF. Each of 36 evidence targets has two hand-written questions, one direct and one paraphrased. The two questions are related observations. The even split deliberately stresses vocabulary changes and may differ from actual use.

| Method | First hit at rank 1 | Target in top 4 | Direct | Paraphrased | MRR@4 | Median / p95 query time |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| BM25 | 36/72 | 42/72 (58.3%) | 35/36 | 7/36 | 0.529 | 12.8 / 25.0 ms |
| EmbeddingGemma | 48/72 | 59/72 (81.9%) | 36/36 | 23/36 | 0.722 | 14.1 / 20.8 ms |
| Reciprocal rank fusion | 41/72 | 51/72 (70.8%) | 36/36 | 15/36 | 0.630 | 27.7 / 42.2 ms |
| Alternating results | 36/72 | 53/72 (73.6%) | 35/36 | 18/36 | 0.608 | 27.7 / 42.1 ms |
| Dense first, one fusion slot | 48/72 | 62/72 (86.1%) | 36/36 | 26/36 | 0.733 | 27.7 / 42.2 ms |

A hit requires the exact annotated passage ID. An alternative excerpt might also be useful and still score zero. MRR@4 averages the reciprocal of the target rank, counting misses as zero. Each target has a short text anchor checked before indexing. The anchor and target ID stay out of query embeddings.

| Top-four hits | Initial six PDFs | Three new PDFs |
| --- | ---: | ---: |
| BM25 | 26/48 | 16/24 |
| EmbeddingGemma | 40/48 | 19/24 |
| Reciprocal rank fusion | 34/48 | 17/24 |
| Alternating results | 39/48 | 14/24 |
| Dense first, one fusion slot | 43/48 | 19/24 |

The last method was designed after inspecting the initial results. Its three additional hits all came from ReAct, on questions about browser lookup, the simulated home and the online store. For example, neither individual ranking put the online store passage in its first four. Combining both top-20 lists put it first. On Self-Refine, Tree of Thoughts and Lost in the Middle, the new hybrid and dense retrieval hit exactly the same targets. Both missed the paraphrased question about how often readers favored branching over linear reasoning. The sample is too small to conclude the hybrid improves general performance.

**Missing evidence.** For nine additional unrelated queries, BM25 returned nothing twice. All methods using embeddings returned candidates every time. None uses a similarity threshold. Retrieved passages still need evidence checks. Adding dense retrieval would change the current empty-result behavior for questions with no matching terms.

**Existing reading cases.** Scored separately, all methods found all four annotated targets from the project's S3 development and test files, including the follow-up question for S3-03. All respected the page 99 restriction and returned candidates on the two other unsupported questions. This checks retrieval alone. These seven probes are excluded from the tables.

## Method and cost

- BM25 calls the existing `passages` function with its current stemming and bibliography penalty. The top four of the first 20 candidates matched the default call on every question.
- Local Ollama ran `embeddinggemma-2:440m` with 768-dimensional vectors, truncation disabled, batches of 16 documents and one query per request. Inputs use the installed model's retrieval prefixes `title: none | text: ` and `task: search result | query: `. Ranking uses exact cosine similarity, subject to the same explicit page restriction.
- Reciprocal rank fusion adds `1 / (60 + rank)` for each appearance in the top 20 of each list, with one-based ranks and BM25 first in ties. Alternating takes BM25 rank 1, dense rank 1, BM25 rank 2 and so on, skipping duplicates. The dense-first hybrid keeps the first three dense hits and uses the fusion winner fourth if new, otherwise keeping dense rank 4.
- Building document vectors took **33.89 seconds** in total, between 2.08 and 6.76 seconds per paper, after model warmup. PDF parsing and model startup are excluded. Vectors are held in memory for one paper at a time. BM25 uses cached PDF extraction and recomputes term counts per query. Query timings include embedding the question. Hybrid times sum both measured retrieval times and fusion time for sequential execution. These are single-run local timings. All four original methods reproduced the same top-four lists on all 61 repeated probes.
- For an application trial, cache vectors by PDF content, parser and chunker versions, model digest and input format. Preserve the page filter, citation checks and BM25 fallback. Test unsupported questions end to end before changing the default.

## Recorded evidence and integration check

The archived JSON records all 88 queries and their target passage IDs, top-four rankings,
query timings, per-paper index timings, PDF SHA-256 hashes and model provenance. The paper
keys identify exact arXiv versions. The first six papers formed the development set and
the three later papers formed the validation set.

- Model tag `embeddinggemma-2:440m`, digest `1740d08dd29c925b4290e2d1e10df4c1f9af977f637918c408f4215c23c249df`.
- Local Ollama 0.40.26, Python 3.12.1, PyMuPDF 1.28.2, arm64.
- 72 answerable custom queries, nine unrelated custom probes and seven separate S3 probes.
- The integrated retriever reproduced all 88 recorded dense top-four rankings. It used
  EmbeddingGemma for 87 queries and returned an empty list locally for the nonexistent page.
- The live controller smoke test used real local embeddings and scripted answer generation.
  Attention Is All You Need took 2.3 seconds and seven embedding requests on the first
  retrieval. A new approved run on the same controller took 64 ms and one embedding request.
  An unavailable loopback port triggered BM25 in 9 ms. Completed run replay returned the
  saved results and trace.
  This experiment measures retrieval relevance. Full end-to-end research evaluation remains
  part of the shared evaluation protocol.

Query rows use page and chunk suffixes, so `7-5` means the fifth extracted passage on PDF
page 7. The archived results contain query text and passage IDs, with PDF content and
vectors omitted. Temporary benchmark code and downloaded PDFs were removed after verification.
