"""Fixed reading workflow: resolve, retrieve, generate, verify."""

import json
import re
from typing import Literal

from pydantic import Field, ValidationError
from pydantic_core import from_json

from researchos.contracts import Answer, Context, Identifier, Passage, Plan, Record, Ref
from researchos.core.diagnostics import record
from researchos.evidence import locate, supported
from researchos.evidence.citations import QUANTITY, quantities
from researchos.evidence.pdf import SENTENCE, squash
from .learning import GUIDANCE, learning

MIN_QUOTE_WORDS = 3
# Three bare values in a row: a table line whose column headers were lost in extraction.
TABLE_ROW = re.compile(r"(?<!\S)(?:\d+(?:[.,]\d+)*%?\s+){2}\d+(?:[.,]\d+)*%?(?!\S)")
# Asymptotic notation in an interpretation is mathematical reasoning, not a measured score.
ASYMPTOTIC = re.compile(r"\b[OΘΩ]\([a-zA-Z0-9_+*/^²³\s-]+\)")


class Claim(Record):
    passage_id: str
    quote: str
    statement: str


class TeachingBlock(Record):
    kind: Literal["background", "intuition", "walkthrough", "worked_example", "critical_analysis"]
    text: Identifier
    claim_index: int | None = Field(default=None, ge=1, description="One-based index of the supporting claim, required for critical analysis.")


class Reading(Record):
    answered: bool = Field(description="True when any passage supports an answer or part of an answer.")
    claims: list[Claim] = Field(default_factory=list)
    teaching: list[TeachingBlock] = Field(default_factory=list)


def _source_id(passage: Passage) -> str:
    # Workspace IDs contain file-version hashes that small models struggle to copy.
    label = re.sub(r"@[0-9a-f]{32}$", "", passage.id)
    if passage.paper_id.startswith("pdf:"):
        return label.removeprefix(passage.paper_id + "-")
    return label


def _sources(passages: list[Passage]) -> dict[str, Passage]:
    return {_source_id(p): p for p in passages}


def _prompt(question: str, title: str, passages: list[Passage], rejected: list[str]) -> str:
    excerpts = [{"passage_id": _source_id(p), "page": p.page, "section": p.section, "text": p.text}
                for p in passages]
    objectives, _ = learning(question)
    guidance = "\n".join(GUIDANCE[objective] for objective in objectives)
    if objectives != ["factual"]:
        guidance += "\nDevelop several thorough sections. Use Unicode, inline code or fenced plain text for formulas, without LaTeX delimiters."
    prompt = (f"Paper: {json.dumps(title, ensure_ascii=False)}\n"
              f"Passages:\n{json.dumps(excerpts, ensure_ascii=False, indent=1)}\n"
              f"Question: {json.dumps(question, ensure_ascii=False)}\n"
              f"Learning objectives: {', '.join(objectives)}.\n"
              f"Required coverage:\n{guidance}\n"
              "Adapt the answer to these objectives. Give verified paper claims and useful teaching blocks. "
              "A supported partial answer counts as answered. If evidence is missing, use clearly labeled "
              "general background knowledge and hypothetical examples. Do not attribute them to the paper.")
    if rejected:
        prompt += ("\nA previous attempt failed verification. Fix these problems, or set "
                   "answered to false:\n- " + "\n- ".join(rejected))
    return prompt


def _reference(claim: Claim, by_id: dict[str, Passage]) -> tuple[Ref | None, str]:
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
    return Ref(paper_id=passage.paper_id, passage_id=passage.id, page=passage.page, quote=quote), ""


def _verify(claim: Claim, by_id: dict[str, Passage]) -> tuple[Ref | None, str]:
    """Return a reference in the source's own words, or the reason to withhold the claim."""
    ref, problem = _reference(claim, by_id)
    if ref is None:
        return None, problem
    # Check the quote, not the passage: a value from another table row is a wrong answer.
    missing = set(quantities(claim.statement)) - set(quantities(ref.quote))
    if missing:
        values = ", ".join("".join(parts) for parts in sorted(missing))
        return None, f"The quote does not contain these quantities: {values}."
    return ref, ""


def _quoted_evidence(claim: Claim, by_id: dict[str, Passage]) -> Ref | None:
    """A verified direct quotation can replace a rejected paraphrase in a tutorial."""
    ref, _ = _reference(claim, by_id)
    if ref is None:
        return None
    passage = by_id[claim.passage_id]
    for sentence in SENTENCE.split(squash(passage.text)):
        if ref.quote in sentence and not TABLE_ROW.search(sentence):
            quote = locate(sentence, passage.text)
            if quote:
                return ref.model_copy(update={"quote": quote})
    return ref


def _check(reading: Reading, by_id: dict[str, Passage], *, quote_fallback=False):
    kept, rejected, by_index = [], [], {}
    for index, claim in enumerate(reading.claims if reading.answered else [], 1):
        ref, problem = _verify(claim, by_id)
        if ref:
            kept.append((" ".join(claim.statement.split()), ref))
            by_index[index] = ref
        else:
            rejected.append(problem)
            if quote_fallback and (ref := _quoted_evidence(claim, by_id)):
                kept.append((f'The paper states “{ref.quote}”.', ref))
                by_index[index] = ref
    return kept, rejected, by_index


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


LABELS = {"background": "Background knowledge", "intuition": "Intuition (illustration)",
          "walkthrough": "Conceptual walkthrough", "worked_example": "Worked example (hypothetical)",
          "critical_analysis": "Critical analysis (interpretation)"}


def _valid_block(block: TeachingBlock, by_index: dict[int, Ref]) -> bool:
    ref = by_index.get(block.claim_index)
    if block.claim_index is not None and ref is None:
        return False
    if block.kind == "critical_analysis":
        return bool(ref) and not (set(quantities(ASYMPTOTIC.sub("", block.text))) - set(quantities(ref.quote)))
    return True


def _render(kept: list[tuple[str, Ref]], withheld: int, teaching: list[TeachingBlock] | None = None,
            by_index: dict[int, Ref] | None = None, *, missing_critique=False) -> tuple[str, list[Ref]]:
    refs = list(dict.fromkeys(ref for _, ref in kept))
    lines = [f"{statement} [{refs.index(ref) + 1}]" for statement, ref in kept]
    evidence = [f'{i}. PDF page {ref.page}: "{ref.quote}"' for i, ref in enumerate(refs, 1)]
    by_index = by_index or {}
    sections = []
    for block in teaching or []:
        if not _valid_block(block, by_index):
            continue
        if block.kind == "critical_analysis":
            ref = by_index[block.claim_index]
            source = f'> "{ref.quote}" — PDF page {ref.page} [{refs.index(ref) + 1}]\n\n'
        else:
            source = ""
        sections.append(f"### {LABELS[block.kind]}\n\n{source}{block.text.strip()}")
    if not kept:
        notice = "**Grounding notice:** The model could not produce a verified answer from the retrieved passages."
        if sections:
            notice += " The selected paper does not ground the following general explanation."
        lines = [notice]
    markdown = "\n\n".join(lines + sections)
    if evidence:
        markdown += "\n\n**Evidence**\n\n" + "\n".join(evidence)
    if missing_critique:
        markdown += "\n\n*The retrieved evidence did not yield a verified paper-specific critical interpretation.*"
    if withheld:
        noun = "statement" if withheld == 1 else "statements"
        markdown += f"\n\n*Withheld {withheld} {noun} that failed the evidence check.*"
    return markdown, refs


def execute(plan: Plan, ctx: Context) -> Answer:
    paper = ctx.call("paper", paper_id=plan.paper_ids[0])
    objectives, queries = learning(plan.question)
    tutorial = objectives != ["factual"]
    passages = ctx.call("passages", paper=paper, query=plan.question, k=6, queries=queries) if queries else ctx.call(
        "passages", paper=paper, query=plan.question)
    by_id = _sources(passages)

    reading = ctx.generate(_prompt(plan.question, paper.title, passages, []), Reading)
    kept, rejected, by_index = _check(reading, by_id, quote_fallback=tutorial)
    teaching = list(reading.teaching)
    needs_critique = bool(set(objectives) & {"critique", "motivation", "guide"})
    has_critique = any(b.kind == "critical_analysis" and _valid_block(b, by_index) for b in teaching)
    # One optional correction can improve coverage without discarding a usable draft.
    if not kept and rejected and passages:
        fallback = any(_valid_block(b, by_index) for b in teaching)
        repaired = ctx.generate(_prompt(plan.question, paper.title, passages, rejected), Reading, optional=fallback)
        if repaired is not None:
            kept, rejected, by_index = _check(repaired, by_id, quote_fallback=tutorial)
            teaching = list(repaired.teaching) or [b for b in teaching if b.claim_index is None and b.kind != "critical_analysis"]
    elif kept and needs_critique and not has_critique:
        accepted = [claim.model_dump() | {"quote": by_index[i].quote,
                    "statement": next(statement for statement, ref in kept if ref == by_index[i])}
                    for i, claim in enumerate(reading.claims, 1) if i in by_index]
        prompt = (_prompt(plan.question, paper.title, passages, rejected)
                  + "\nThe initial answer already contains a teaching explanation. Supply only missing scientific "
                  "claims, particularly the breakthrough, experimental support or limitations, and one critical_analysis "
                  "block. Use complete source statements verbatim when necessary. Repeat an accepted claim as an "
                  "anchor if useful. Do not repeat the general explanation or worked example. Accepted claims:\n"
                  + json.dumps(accepted, ensure_ascii=False))
        extra = ctx.generate(prompt, Reading, optional=True)
        if extra is not None:
            more, failures, links = _check(extra, by_id, quote_fallback=tutorial)
            offset = len(reading.claims)
            kept = list(dict.fromkeys(kept + more))
            rejected.extend(failures)
            by_index.update({offset + index: ref for index, ref in links.items()})
            teaching.extend(b.model_copy(update={"claim_index": offset + b.claim_index})
                            for b in extra.teaching if b.kind == "critical_analysis" and b.claim_index is not None)
    missing_critique = bool(kept) and needs_critique and not any(
        b.kind == "critical_analysis" and _valid_block(b, by_index) for b in teaching)
    markdown, refs = _render(kept, len(rejected), teaching, by_index, missing_critique=missing_critique)
    record("validation", objectives=objectives, references=refs, rejected=rejected,
           rejected_teaching=[b.kind for b in teaching if not _valid_block(b, by_index)], markdown=markdown)
    if refs:
        ctx.call("check_refs", refs=refs, passages=passages)
    return Answer(markdown=markdown, paper_ids=[paper.id], refs=refs,
                  verdict=None if refs else "insufficient")
