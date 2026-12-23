# Every statement leads to a page

> How are the few-shot prompts chosen for HotpotQA?

- Rank the paper's passages and give the best four to the model.
- Require one exact quote for each statement.
- Copy the final quote from the PDF, never from the model.
- Show the page number and the excerpt with the answer.

**Demo, 3:30–4:30** — Ask the question about ReAct. Open the PDF at page 4 and search for
the excerpt. Load the model before the session starts.

---

# When the evidence is missing, the agent stops

| Problem | Result |
|---|---|
| Invented quotation | Claim withheld |
| Number missing from the quote | Claim withheld |
| Table row without columns | Claim withheld |
| No supported claim | `insufficient` |
| Scanned or damaged PDF | `NO_TEXT` |

**A real quote can still support a wrong claim. People check the meaning.**

**Demo, 4:30–5:15** — Ask how many kilowatt-hours the ReAct experiments consumed. Show the
`insufficient` status and the trace. Hand off to comparison.
