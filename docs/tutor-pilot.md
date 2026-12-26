# Deep Paper Understanding — development ablation

Question — *What is attention? Explain why it is revolutionary.*

Paper — local copy of Vaswani et al., *Attention Is All You Need*, arXiv 1706.03762v1.

All variants used `gemini-3.5-flash`, minimal thinking, and a 4,096-token output
budget. Retrieval used local EmbeddingGemma with BM25 fallback. Every controller
variant started a fresh session. The manually selected evidence covered the
definition, mathematical mechanism, architectural motivation, computational
advantages, and translation results. The raw outputs and page references are
saved in `.researchos/experiments/` and kept out of version control.

## Measured runs

| Variant | Result | Active wall time (s) | Reported input tokens | Reported output tokens | Verified references |
|---|---|---:|---:|---:|---:|
| A — raw Gemini | Complete | 63.643 | 11 | 1,216 | 0 |
| B — old instructions alone | Abstained | 54.324 | 410 | 21 | 0 |
| C — old reading skill, first run | API error | 4.994 | — | — | 0 |
| C — repeat with same model and question | Done | 22.720 | 1,054 | 173 | 2 |
| D — new tutor, single-query retrieval | Done | 47.491 | 1,605 | 1,981 | 2 |
| E — new tutor, manually selected excerpts | Done | 37.151 | 1,920 | 1,973 | 4 |
| F — new tutor, adaptive retrieval | Done | 26.935 | 1,854 | 1,925 | 3 |

The first complete ablation is `reading-ablation-20261225-231705-783450.json`.
Variant C's repeat uses the same legacy skill revision and shared controller.
The initial C failure provided no token counts; the repeat succeeded with the
existing API credentials. The raw variants have no paper retrieval or reference
verification. Provider response times varied substantially between calls.

## Qualitative assessment

Development spot scores from 0 to 5, where zero means absent or incorrect and
five means strong coverage. These are initial reviewer judgments, with no
independent blinded annotation. Missing paper citations score zero on source
coverage and citation support for this paper-specific task.

| Variant | Factual accuracy | Intuition | Mathematics | Depth | Question coverage | Examples | Evidence | Citation support | Limitations |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| A | 2 | 4 | 1 | 3 | 3 | 3 | 0 | 0 | 0 |
| B | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| C (repeat) | 4 | 0 | 2 | 1 | 2 | 0 | 3 | 4 | 0 |
| D | 4 | 4 | 5 | 4 | 4 | 5 | 3 | 4 | 4 |
| E | 4 | 4 | 5 | 4 | 3 | 4 | 4 | 5 | 0 |
| F | 4 | 4 | 5 | 4 | 3 | 4 | 4 | 5 | 0 |

Raw generation was engaging but overstated the historical and computational
claims and supplied no verified sources. The legacy pipeline returned two
cited statements with no developed intuition or worked example. The new tutor
variants gave dimensional definitions, intermediate mathematical calculations
and labeled hypothetical examples. The examples in these three outputs were
numerically consistent. The single-query variant included a quoted critical
interpretation of computational trade-offs. The manual and adaptive variants
withheld some model-proposed statements and omitted critical interpretation
in their first outputs.

An additional diagnostic call located the issue. The model converted a textual
claim about a constant number of sequential operations to asymptotic notation,
and it included an evaluation year outside its selected short quotation. The
strict quantity check rejected both paraphrases. A critical block attached to a
rejected claim was withheld, even though the actual quotation was available.

The subsequent revision preserves a verified direct quotation when a broad
tutorial's numerical paraphrase fails, permits theoretical asymptotic notation
in explicitly labeled critical reasoning, and optionally supplements missing
critical analysis within the existing run budgets. Reported empirical quantities
remain subject to the strict source check.

## Revised adaptive run

The repeat of F after these corrections completed with one model call, three
tool calls and four verified references. The six retrieved excerpts covered five
inferred sections. It answered the initial conceptual question, reported the
paper's translation benchmark using a verbatim quotation on PDF page 7, and
anchored a discussion of computational trade-offs to the quotation on PDF page 6.
The dimensional definitions, softmax weights and worked vector calculation were
consistent. The extracted equation lost some formatting, so the original PDF
still matters when verifying mathematical typography.

| Variant | Result | Active wall time (s) | Reported input tokens | Reported output tokens | Verified references |
|---|---|---:|---:|---:|---:|
| F2 — revised adaptive tutor | Done | 106.874 | 1,877 | 2,424 | 4 |

| Variant | Factual accuracy | Intuition | Mathematics | Depth | Question coverage | Examples | Evidence | Citation support | Limitations |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| F2 | 4 | 4 | 5 | 5 | 5 | 5 | 5 | 4 | 4 |

The repeat and its private diagnostic captures are stored in
`reading-ablation-20261226-153211-114457.json`. F2 followed a code revision, so it
should be treated as a development improvement and reported separately from the
initial ablation. API latency was variable; this pilot establishes no speed
advantage over direct generation.

## Grounding fallback smoke test

A separate live streaming request asked the Transformer paper, “What does
hemoglobin do?” Gemini returned a general biological explanation after the
application's grounding notice, with `status="insufficient"` and no citations.
It used one model call (1,278 reported input tokens and 256 output tokens), two
tool calls, and 21.438 seconds of active execution. This verified the CLI's
streaming provider path and the explicit ungrounded fallback on an unrelated
topic. The automated tests also cover persistence and replay of this status.

A subsequent factual streaming smoke test received HTTP 503 on both attempts
with Flash, and the same question received HTTP 503 with Flash-Lite. These
provider failures are recorded separately from answer-quality failures. Earlier
Flash and Flash-Lite calls succeeded with the same API key; the factual live
smoke test remains unverified until provider availability returns.

The next formal step is a frozen held-out evaluation across all question types,
including ambiguous PDFs, absent evidence, and critique. One development case
does not measure general accuracy or provide confidence intervals.
