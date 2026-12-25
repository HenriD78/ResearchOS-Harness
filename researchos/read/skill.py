"""Fixed reading workflow: resolve, retrieve, generate, verify."""

import json
import re

from pydantic import Field, ValidationError
from pydantic_core import from_json

from researchos.contracts import Answer, Context, Passage, Plan, Record, Ref
from researchos.evidence import locate, supported
from researchos.evidence.citations import QUANTITY, quantities

MIN_QUOTE_WORDS = 3
# Three bare values in a row: a table line whose column headers were lost in extraction.
TABLE_ROW = re.compile(r"(?<!\S)(?:\d+(?:[.,]\d+)*%?\s+){2}\d+(?:[.,]\d+)*%?(?!\S)")


class Claim(Record):
    passage_id: str
    quote: str
    statement: str


class Reading(Record):
    answered: bool = Field(description="True when any passage supports an answer or part of an answer.")
    claims: list[Claim] = Field(default_factory=list)


def _source_id(passage: Passage) -> str:
    # Workspace IDs contain file-version hashes that small models struggle to copy.
    label = re.sub(r"@[0-9a-f]{32}$", "", passage.id)
    if passage.paper_id.startswith("pdf:"):
        return label.removeprefix(passage.paper_id + "-")
    return label


def _sources(passages: list[Passage]) -> dict[str, Passage]:
    return {_source_id(p): p for p in passages}


def _prompt(question: str, title: str, passages: list[Passage], rejected: list[str]) -> str:
    excerpts = [{"passage_id": _source_id(p), "page": p.page, "text": p.text} for p in passages]
    prompt = (f"Paper: {json.dumps(title, ensure_ascii=False)}\n"
              f"Passages:\n{json.dumps(excerpts, ensure_ascii=False, indent=1)}\n"
              f"Question: {json.dumps(question, ensure_ascii=False)}\n"
              "Give up to four cited facts that answer the topic, even if the question asks "
              "for a longer explanation or a full course. A supported partial answer counts as answered.")
    if rejected:
        prompt += ("\nA previous attempt failed verification. Fix these problems, or set "
                   "answered to false:\n- " + "\n- ".join(rejected))
    return prompt


def _verify(claim: Claim, by_id: dict[str, Passage]) -> tuple[Ref | None, str]:
    """Return a reference in the source's own words, or the reason to withhold the claim."""
    passage = by_id.get(claim.passage_id)
    if passage is None:
        return None, f"Unknown passage_id {claim.passage_id!r}. Choose from {', '.join(by_id)}."
    if not claim.statement.strip():
        return None, "Empty statement."
    quote = locate(claim.quote, passage.text)
    if quote is None:
        return None, f"Quote is not in {_source_id(passage)}: {claim.quote[:200]!r}."
    if len(quote.split()) < MIN_QUOTE_WORDS:
        return None, f"Quote is too short to check: {quote!r}."
    if TABLE_ROW.search(quote):
        return None, f"Columns of this table row cannot be checked: {quote[:200]!r}."
    # Check the quote, not the passage: a value from another table row is a wrong answer.
    missing = set(quantities(claim.statement)) - set(quantities(quote))
    if missing:
        values = ", ".join("".join(parts) for parts in sorted(missing))
        return None, f"The quote does not contain these quantities: {values}."
    return Ref(paper_id=passage.paper_id, passage_id=passage.id, page=passage.page, quote=quote), ""


def preview_draft(prefix: str, question: str, passages: list[Passage]) -> tuple[str, Ref] | None:
    """Project only a streaming statement after its complete citation has arrived."""
    try:
        data = from_json(prefix, allow_partial="trailing-strings")
        if data["answered"] is not True:
            return None
        last = data["claims"][-1]
        # A partial quote or ID must never count as a complete source.
        if list(last) != ["passage_id", "quote", "statement"]:
            return None
        if "statement" in from_json(prefix, allow_partial=True)["claims"][-1]:
            return None  # Closed strings belong to the complete-claim preview.
        claim = Claim.model_validate(last, strict=True)
    except (ValueError, KeyError, IndexError, TypeError):
        return None
    # A trailing digit, decimal separator or partial word can still change the unit.
    statement = claim.statement
    for match in QUANTITY.finditer(statement):
        if match["unit"] != "%" and statement[match.end():].strip() in ("", ".", ","):
            statement = statement[:match.start()]
            break
    claim = claim.model_copy(update={"statement": statement})
    ref, _ = _verify(claim, _sources(passages))
    if ref and supported(ref, passages):
        return " ".join(statement.split()), ref
    return None


def preview(prefix: str, question: str, passages: list[Passage]) -> list[tuple[str, Ref]]:
    """Only decode fully closed claim objects after an explicit positive answer.

    Other JSON field orders wait for the full response. Never guess missing fields
    or treat an unfinished string as a complete quote.
    """
    start = re.match(r'^\s*\{\s*"answered"\s*:\s*true\s*,\s*"claims"\s*:\s*\[', prefix)
    if not start:
        return []
    decoder = json.JSONDecoder()
    remaining = prefix[start.end():].lstrip()
    by_id = _sources(passages)
    checked = []
    while remaining.startswith("{"):
        try:
            data, end = decoder.raw_decode(remaining)
            claim = Claim.model_validate(data, strict=True)
        except (json.JSONDecodeError, ValidationError):
            break
        ref, _ = _verify(claim, by_id)
        if ref and supported(ref, passages):
            checked.append((" ".join(claim.statement.split()), ref))
        remaining = remaining[end:].lstrip()
        if not remaining.startswith(","):
            break
        remaining = remaining[1:].lstrip()
    return checked


def _render(kept: list[tuple[str, Ref]], withheld: int) -> tuple[str, list[Ref]]:
    refs = list(dict.fromkeys(ref for _, ref in kept))
    lines = [f"{statement} [{refs.index(ref) + 1}]" for statement, ref in kept]
    evidence = [f'{i}. PDF page {ref.page}: "{ref.quote}"' for i, ref in enumerate(refs, 1)]
    markdown = "\n\n".join(lines) + "\n\n**Evidence**\n\n" + "\n".join(evidence)
    if withheld:
        noun = "statement" if withheld == 1 else "statements"
        markdown += f"\n\n*Withheld {withheld} {noun} that failed the evidence check.*"
    return markdown, refs


def execute(plan: Plan, ctx: Context) -> Answer:
    paper = ctx.call("paper", paper_id=plan.paper_ids[0])
    passages = ctx.call("passages", paper=paper, query=plan.question)
    by_id = _sources(passages)

    kept, rejected = [], []
    # A second attempt runs only when no claim survived. With routing, that is at
    # most three model calls, which is the default budget for a run.
    for _ in range(2):
        reading = ctx.generate(_prompt(plan.question, paper.title, passages, rejected), Reading)
        rejected = []
        for claim in reading.claims if reading.answered else []:
            ref, problem = _verify(claim, by_id)
            if ref:
                kept.append((" ".join(claim.statement.split()), ref))
            else:
                rejected.append(problem)
        if kept or not rejected:
            break
    if not kept:
        # The controller turns this verdict into the "insufficient" status.
        return Answer(markdown="The retrieved passages do not support an answer.",
                      paper_ids=[paper.id], verdict="insufficient")

    markdown, refs = _render(kept, len(rejected))
    ctx.call("check_refs", refs=refs, passages=passages)
    return Answer(markdown=markdown, paper_ids=[paper.id], refs=refs)
