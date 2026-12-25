# Evidence and deep paper understanding

The reading mode answers a question about one paper and ties each statement to an exact
excerpt on a numbered PDF page. If the evidence is missing, it says so.

```mermaid
flowchart LR
  A[Question and paper ID] --> B[Resolve paper]
  B --> C[Extract pages]
  C --> D[Rank four passages]
  D -->|No match| I[Insufficient]
  D --> E[Model writes claims with quotes]
  E --> F{Quote and numbers in source?}
  F -->|Some| G[check_refs]
  F -->|None, once| E
  F -->|None, twice| I
  G --> H[Answer with page citations]
```

PyMuPDF extracts text from the local file and keeps one-based page numbers. Passages follow
page and paragraph boundaries and have stable IDs. EmbeddingGemma ranks passages against the
question using cosine similarity, with BM25 available as an automatic fallback. The retrieval
benchmark found the labeled supporting passage in the top four for 59 of 72 questions with
EmbeddingGemma and 42 of 72 with BM25. See the [benchmark record](../S1/retrieval_benchmark.md).

The model never supplies the final quotation. The skill finds the model's excerpt in the
named passage and copies the wording from the source. A claim is withheld if its excerpt is
absent, lacks a number that the claim reports, or is a table row whose columns were lost. The controller then runs the shared
`check_refs` tool, which also protects the comparison mode.

## Tests and limitations

Offline tests cover page numbering, damaged, encrypted, blank and missing PDFs, repeatable
ranking, wrong pages, altered quotations, partial numbers, the repair attempt and follow-up
questions. In three arXiv papers (67 pages, 503 passages), every passage was found verbatim on
its page. This check covers extraction only and does not measure answer quality.

A matching quotation proves that the text exists. It does not prove that the text supports
the claim. During development the model took table values from the wrong row and the wrong
column while quoting genuine text. The skill now withholds claims that rest on a row of bare
numbers, so it declines many table questions. The system has no OCR. Embedding search improves
recall for paraphrases and can also retrieve unrelated passages for unsupported questions.
Layout-aware table extraction remains an improvement to test.

Held-out scores: *to be added after the feature freeze.*

## Contribution and AI use

Student 3's workstream covers PDF extraction, passage retrieval, citation checking, the
reading skill, their tests and the reading cases. Claude Code assisted with the
implementation, tests, case drafts and documentation. Student 3 should verify the case
labels against the PDFs and check this section against the measured results before submission.
