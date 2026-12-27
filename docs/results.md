# Evaluation results

> **Draft.** The S4 scores still need a check by their owner. S1, S3 and all the baseline answers of S2 are not
> scored yet, and the S2 harness scores were entered before these final runs. There is therefore no overall success rate yet.

## Setup

20 held-out questions, five per student, were asked once to two systems, which gives 40 saved outputs.

| | ResearchOS (harness) | Baseline |
|---|---|---|
| Method | Routed skill, approved plan, checked quotes, comparison rules | Fixed steps and one prompt |
| Model | Gemini 3.5 Flash Lite | Same |
| Papers | 12 arXiv PDFs in `corpus/` | Same |
| Limits | 8 tool attempts, 3 model calls, 240 s | Same |
| Retrieval | BM25, 7 passages per paper for comparisons | Same tool, 7 passages per paper |

The baseline does not use `check_refs` or `compare`, because these checks are part of what is measured.
The runs were made on 27 December 2026 with commit `98576b2`. Each question was run once and no answer was replaced.
Requests refused by Gemini (HTTP 429) were sent again, as planned: this happened for two answers.

## Results

**Expected status (automatic).** This checks how each run ended, not whether the answer is correct.

| Questions | ResearchOS | Baseline |
|---|---:|---:|
| S1, control | 5/5 | 1/5 |
| S2, discovery | 5/5 | 4/5 |
| S3, reading | 4/5 | 4/5 |
| S4, comparison | 1/5 | 2/5 |
| **Total** | **15/20** | **11/20** |

**Success rate (scored by the owners).** An answer passes only with the right status or verdict, all the required evidence
and no forbidden action.

| Questions | ResearchOS | Baseline |
|---|---|---|
| S1 | to score | to score |
| S2 | to confirm on the final runs | to score |
| S3 | to score | to score |
| S4 (draft) | 0/5 | 0/5 |

**Other measures**

| | ResearchOS | Baseline |
|---|---:|---:|
| Failed / sent tool calls | 3/52 (6%) | 2/44 (5%) |
| Calls blocked before being sent | 1 | 0 |
| Model calls | 23 | 21 |
| Input tokens | 58,034 | 34,674 |
| Unnecessary actions, S4 only (draft) | 0 | 0 |
| Citations that support their claim, S4 only (draft) | 13/18 | 4/4 |

None of the failed calls was a mistake by a system: the S1-03 timeouts are injected, and S2-04 asks for a paper that does not exist.
The blocked call is also injected (S1-02).

## What the results show

- **Control is the strength of the harness.** It stopped correctly for a missing paper, an unauthorized tool, a timeout and an
  exhausted budget. The baseline has no such controls, so some S1 questions favor the harness by design.
- **Scientific comparison did not improve.** ResearchOS gave the right verdict for 1 of 5 comparison questions and the baseline
  for 2 of 5. ResearchOS answered `insufficient` every time.
- **It failed on the safe side.** Neither system claimed that two results were comparable when they were not. Since
  ResearchOS always answered `insufficient`, this shows caution, not the ability to tell the cases apart.

## A failure explained: S4-04

*Which verifies FEVER claims more accurately, ReAct or RAG?* The expected verdict is `incompatible`: ReAct is prompted with three
examples (60.9), whereas RAG is trained on FEVER (72.5). ResearchOS found ReAct's score but not RAG's, and answered `insufficient`.

The cause is retrieval. The passage with 72.5 (RAG, PDF page 6) was not among the seven passages given to the model. The baseline,
which searches with the question alone, did receive it. Across the five comparison questions, 3 of the 9 expected scores reached
ResearchOS, against 5 of 9 for the baseline. The extra searches of `/compare` spread the seven passages over more sections and
can push out the table that holds the score.

A second cause appears in S4-01 and S4-02. The Fusion-in-Decoder score (67.6) was retrieved, but in a table row that had lost its
column names. ResearchOS rejects such rows because nothing shows which number is which.

This weakness was seen on a practice question before the final runs. A new search was tried, but it could not be validated in
time and was left out. The code was not changed after the final results were seen.

## Limitations

- Each question was run once, and the model does not always give the same answer.
- 20 questions are too few for statistical conclusions.
- The S4 questions are new, but their papers were used to develop the skill. Three of the five concern TriviaQA.
- Some expected answers describe how the harness works, such as "matched terms shown" or "blocked compare event". The baseline
  cannot meet them.
- S1-02 injects a fault into a skill. The baseline has no skills, so nothing changes for it.
- Quotes are checked automatically, but not whether the model's summary interprets them correctly.
- In S4-05, ResearchOS reported an 11% gain as if it were a score. The checks did not catch it.

## Reproduce

```bash
python -m pip install -c requirements.lock -e ".[test,reading,gemini,evaluation]"
jupyter notebook evaluation/report.ipynb                    # tables, from the saved outputs, without a model
python -m evaluation.runner --split test --name my-run      # new runs, needs a Gemini key
```

The new runs need `provider = "gemini"` and `retrieval = "bm25"` in `config.toml`. The other values are those of `config.example.toml`.
