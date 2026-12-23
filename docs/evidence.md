# Evidence tools and the reading skill

For teammates who call `passages()` and `check_refs()`, and for anyone who scores
citations. Student 3 owns `researchos/evidence/` and `researchos/read/`.

## Using the tools from a skill

```python
paper = ctx.call("paper", paper_id="P01")
found = ctx.call("passages", paper=paper, query="retrieval accuracy on the test split")
ref = Ref(paper_id=paper.id, passage_id=found[0].id, page=found[0].page, quote="...")
ctx.call("check_refs", refs=[ref], passages=found)
```

| Tool | Behavior |
|---|---|
| `passages(paper, query, k=4)` | Up to `k` passages, best first. The same file and query give the same list. |
| `check_refs(refs, passages)` | `True` only if every reference matches a supplied passage. |

- **Pages** are one-based positions in the PDF file. They can differ from the printed number.
- **Passage IDs** look like `P01-p8-3`: paper, page, position on the page. They stay the
  same until the PDF file, the chunking code or the PyMuPDF version changes.
- **"page 5" in a query** limits retrieval to that page. A page past the end returns nothing.
- **An empty list** means no passage shares a content word with the query. The controller
  ends the run with `insufficient`.
- **`NO_TEXT`** means a missing, damaged, encrypted or scanned PDF. There is no OCR.

`check_refs` compares the paper, passage, page and quotation. It ignores differences in
whitespace only. A quote may not cut a word or a number, so `4%` does not match `84%`.
Models often change a dash, a capital or a line-end hyphen when they copy. Call
`researchos.evidence.locate(quote, text)` first: it returns the source's own wording, or
`None` when the content differs. Use its result as `Ref.quote`.

`examples/reading/sample.json` holds sample passages with valid and invalid references.

## How it works

1. PyMuPDF extracts text blocks page by page. Headings join their paragraph and captions
   join their table. Blocks above 1,200 characters split at sentence ends. Text never
   joins across an omitted figure, so each passage is continuous text on its page.
2. BM25 ranks passages after light stemming. Reference-list entries get 20% of their score.
3. The skill makes one model call with the four passages. It withholds a claim if the quote
   is not in the named passage, is shorter than three words, lacks a number that the
   statement reports, or is a table row of three or more bare numbers. If no claim survives, the model gets one more attempt.
4. `check_refs` runs through the controller on the surviving references.

A successful run uses three tool calls and one or two model calls.

## Try it

Run from the repository root in an activated virtual environment. The `reading` extra
installs PyMuPDF. The core harness can run without it.

```sh
python -m pip install -c requirements.lock -e ".[reading]"
python -m examples.reading.demo
python -m examples.reading.demo --pdf paper.pdf --question "How was it evaluated?"
```

The first demo is offline and synthetic. The second uses the provider in `config.toml`.
Load a local model before a live demo. On one laptop the first call took 153 seconds,
close to the 180-second timeout. Later calls took 1 to 7 seconds.

## Citation limitations

- **A verified quote is not a verified claim.** The checks prove that the words are on the
  page. A person must judge whether they support the statement. Example from development:
  the model reported ReAct's average success rate as 71%, while the quote says "the *best*
  ReAct trial achieves an average success rate of 71%".
- **Tables lose their columns.** Rows become plain text such as `92 58 96 86 78 41 71`. In
  development a local 4B model reported the wrong row, then the wrong column, under a genuine
  quote. The reading skill now withholds claims that rest on such a row, so many table
  questions end as `insufficient`. `check_refs` does not apply this rule. A comparison that
  extracts scores from tables needs its own check.
- **Search matches words, not meaning.** A question that uses other terms than the paper can
  miss the right passage and end as `insufficient`.
- **Figures and equations are mostly lost.** Labels inside a figure may appear as fragments.
- **Follow-ups keep the paper, not the conversation.** The plan carries the new question
  only. "Why?" on its own retrieves poorly, so ask a complete question.
- **An `insufficient` reply is generic.** The controller replaces the skill's explanation
  with a fixed message.
