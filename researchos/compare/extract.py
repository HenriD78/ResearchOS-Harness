"""Turn a model's proposed results into findings. Keep only what the papers support.

The model proposes one result per paper. Python then checks the quotation, the value and
each condition against the retrieved passages. Unsupported fields become null.
"""

import json
import re

from pydantic import Field

from researchos.contracts import Finding, Paper, Passage, Record, Ref
from researchos.evidence import locate
from researchos.evidence.citations import quantities
from researchos.evidence.pdf import squash

from .rules import normalize, normalize_unit

CONDITIONS = ("dataset", "split", "metric", "protocol")
MIN_QUOTE_WORDS = 3
WORD = re.compile(r"[^\W\d_]{2,}")
# Three numbers with no word between them, such as "28.0 37.0 (+9.0)": a table row whose
# column headers were lost in extraction. Nothing shows which number is the right one.
TABLE_ROW = re.compile(r"\d[\d.,]*+(?:[^\w]+\d[\d.,]*+){2}")


class Result(Record):
    """One result as proposed by the model, before any check.

    Nullable fields have no default, so a small model cannot silently skip them.
    """
    passage_id: str = Field(description="Label of the passage that contains the quote.")
    quote: str = Field(description="Continuous text copied from that passage, including the value.")
    value: float | None = Field(description="The reported score, as written in the quote.")
    unit: str | None = Field(description="Unit of the value, for example %.")
    metric: str | None = Field(description="What the value measures, for example accuracy.")
    dataset: str | None = Field(description="Dataset or benchmark of this result.")
    split: str | None = Field(description="Evaluation split, for example test.")
    protocol: str | None = Field(description="Evaluation setting, for example 5-shot.")
    reported_from: str | None = Field(default=None, description=(
        "Name of the other paper when this value is copied from it. Null for the authors' own result."))


def borrowed(result: Result) -> bool:
    """True when the model says that the value comes from another paper."""
    return normalize(result.reported_from) not in ("", "null", "none", "n/a")


class Extraction(Record):
    first: Result | None = Field(default=None, description="Result of the first paper, or null.")
    second: Result | None = Field(default=None, description="Result of the second paper, or null.")


def label_passages(evidence: list[list[Passage]]) -> list[dict[str, Passage]]:
    """Short labels such as 2-1. Small models struggle to copy full passage IDs."""
    return [{f"{side}-{i}": passage for i, passage in enumerate(found, 1)}
            for side, found in enumerate(evidence, 1)]


def build_prompt(question: str, papers: list[Paper], sources: list[dict[str, Passage]],
                 problems: list[str] | None = None) -> str:
    data = [{"paper": name, "title": paper.title,
             "passages": [{"passage_id": label, "page": p.page, "text": p.text}
                          for label, p in labeled.items()]}
            for name, paper, labeled in zip(("first", "second"), papers, sources, strict=True)]
    prompt = (f"Papers:\n{json.dumps(data, ensure_ascii=False, indent=1)}\n"
              f"Question: {json.dumps(question, ensure_ascii=False)}\n"
              "Extract the one result of each paper that best answers the question.")
    if problems:
        prompt += "\nA previous attempt failed these checks. Fix them or use null:\n- " + "\n- ".join(problems)
    return prompt


def _stated(text: str, passages: list[Passage]) -> bool:
    """Every word of a condition must appear in one retrieved passage of the same paper."""
    words = set(re.findall(r"\w+", normalize(text)))
    # A bare number such as "1" names no condition and matches almost any passage.
    return any(w[-1].isalpha() for w in words) and any(words <= set(re.findall(r"\w+", normalize(p.text))) for p in passages)


def _locate(quote: str, text: str) -> str | None:
    """Find the quote. Add a neighboring word when the shared check needs it.

    locate() refuses a cut between a number and the next word, which may be its unit.
    In a table, "61.1 Standard Prompting 1 81.8 Self-Correct" has such a cut on both sides.
    """
    found = locate(quote, text)
    if found:
        return found
    quote, text = squash(quote), squash(text)
    before, match, after = text.partition(quote)
    # Only extend a verbatim quote made of whole words. This never completes a number.
    if not match or (before and before[-1] != " ") or (after and after[0] != " "):
        return None
    previous, following = before.split()[-1:], after.split()[:1]
    for words in ([quote, *following], [*previous, quote], [*previous, quote, *following]):
        if found := locate(" ".join(words), text):
            return found
    return None


def _row(quote: str, text: str) -> str:
    """Start a quote from a rebuilt table at the row name, and end it with a whole cell."""
    inner = quote.strip("| ")
    for line in map(squash, text.split("\n")):
        at = line.find(inner)
        if at >= 0 and line.startswith("| "):
            end = line.find(" |", at + len(inner))
            return line[2:end] if end >= 0 else line[2:].removesuffix(" |")
    return quote


def _quote(result: Result, labeled: dict[str, Passage]) -> tuple[Ref | None, str]:
    passage = labeled.get(result.passage_id)
    if passage is None:
        return None, f"unknown passage_id {result.passage_id!r}, choose from {', '.join(labeled)}"
    quote = _locate(result.quote, passage.text)
    if quote is None:
        return None, f"the quote is not in passage {result.passage_id}"
    quote = _row(quote, passage.text)
    if len(WORD.findall(quote)) < MIN_QUOTE_WORDS:
        return None, "the quote is too short to identify the result"
    if TABLE_ROW.search(quote):
        return None, "the quote is a table row without column names"
    return Ref(paper_id=passage.paper_id, passage_id=passage.id, page=passage.page, quote=quote), ""


def _units(value: float, quote: str) -> list[str] | None:
    """Units written after this value in the quote, or None when the value is absent."""
    found = []
    for sign, number, unit in quantities(quote):
        digits = number.lstrip("$€£¥").replace(",", "")
        try:
            same = float(("-" if sign == "-" else "") + digits) == value
        except ValueError:
            continue
        if same:
            found.append(normalize_unit(unit))
    return found or None


def to_finding(result: Result | None, labeled: dict[str, Passage]) -> tuple[Finding, list[str]]:
    """Return the supported finding and the reasons for anything withheld."""
    if result is None:
        return Finding(), ["no result was extracted"]
    if result.value is None:
        return Finding(), ["the result has no value"]
    if borrowed(result):
        return Finding(), [f"the value is copied from another source ({result.reported_from.strip()})"]
    ref, problem = _quote(result, labeled)
    if ref is None:
        return Finding(), [problem]
    units = _units(result.value, ref.quote)
    if units is None:
        return Finding(), [f"the quote does not contain the value {result.value:g}"]

    fields, problems = {}, []
    passages = list(labeled.values())
    for name in CONDITIONS:
        text = getattr(result, name)
        if not text or not text.strip():
            continue
        if _stated(text, passages):
            fields[name] = text.strip()
        else:
            problems.append(f"{name} {text!r} is not stated in the retrieved passages")

    unit = normalize_unit(result.unit)
    written = {u for u in units if u in ("%", "percentage points")}
    if written:
        # The source gives the unit. A gain of 3 percentage points is not a score of 3%.
        if unit and unit not in written:
            return Finding(), [f"the quote gives the value in {' or '.join(sorted(written))}, not {result.unit}"]
        if unit or len(written) == 1:
            fields["unit"] = unit or written.pop()
    elif unit:
        source = labeled[result.passage_id]
        if unit in units or ("%" in source.text if unit == "%" else _stated(unit, [source])):
            fields["unit"] = result.unit.strip()
        else:
            problems.append(f"unit {result.unit!r} is not stated in the cited passage")
    return Finding(value=result.value, ref=ref, **fields), problems
