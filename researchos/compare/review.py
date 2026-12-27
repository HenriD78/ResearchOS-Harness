"""Critical review: what each paper did, where they agree or contradict each other, and why that may be.

One optional model call covers both papers. It also looks for a protocol that the extraction
did not find. Every quote is checked. Text that cannot be checked is labelled as interpretation.
"""

import json
import re

from pydantic import Field

from researchos.contracts import Finding, Paper, Passage, Record, Ref
from researchos.evidence import locate

from .extract import MIN_QUOTE_WORDS, WORD, Setting, find_quote

ASPECTS = ("goal", "setup", "baselines", "limitations")
MAX_POINTS = 3
# The authors must speak about their own work: "a limitation of our work", "we only test English".
OWN_WORK = re.compile(r"\b(?:our|we|this (?:work|study|paper|approach)|limitations?)\b", re.I)
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")


class Source(Record):
    passage_id: str = Field(description="Label of the passage that contains the quote.")
    quote: str = Field(description="Short continuous excerpt of that passage, copied exactly.")


class Aspect(Source):
    summary: str = Field(description="What the quote says, in at most 20 words.")


class Side(Record):
    goal: Aspect | None = Field(description="What the authors want to show or build, or null.")
    setup: Aspect | None = Field(description="Models, data and procedure of the experiments, or null.")
    baselines: Aspect | None = Field(description="What the authors compare their method with, or null.")
    limitations: Aspect | None = Field(description="A limitation that the authors state themselves, or null.")
    setting: Setting | None = Field(description="How the verified result was obtained, or null.")


class Point(Record):
    contradiction: bool = Field(description="True for a contradiction, false for an agreement.")
    statement: str = Field(description="One sentence that says what both papers claim about the same topic.")
    first: Source = Field(description="Evidence from the first paper.")
    second: Source = Field(description="Evidence from the second paper.")


class Review(Record):
    first: Side
    second: Side
    points: list[Point] = Field(description="At most 3 agreements or contradictions. Empty when none is supported.")
    explanation: str | None = Field(description="Why the papers may differ, given their setups. Null if unclear.")
    experiment: str | None = Field(description="One simple experiment that would settle the question, or null.")


class Quote(Record):
    """A checked quote. `ref` is null for a quote from the abstract, which is not a retrieved passage."""
    side: int
    text: str
    ref: Ref | None = None


class Checked(Record):
    aspects: list[dict[str, tuple[str, Quote]]]
    points: list[tuple[bool, str, Quote, Quote]]
    explanation: str | None = None
    experiment: str | None = None


def review_prompt(question: str, papers: list[Paper], sources: list[dict[str, Passage]],
                  findings: list[Finding]) -> str:
    data = []
    for i, (side, paper, labeled, finding) in enumerate(zip(("first", "second"), papers, sources, findings,
                                                            strict=True), 1):
        passages = [{"passage_id": label, "text": p.text} for label, p in labeled.items()]
        if paper.abstract.strip():
            passages.insert(0, {"passage_id": f"{i}-abstract", "text": paper.abstract})
        result = None
        if finding.ref is not None:
            result = {"value": finding.value, "dataset": finding.dataset, "metric": finding.metric,
                      "protocol": finding.protocol, "quote": finding.ref.quote}
        data.append({"paper": side, "title": paper.title, "verified_result": result, "passages": passages})
    return (f"Papers:\n{json.dumps(data, ensure_ascii=False, indent=1)}\n"
            f"Question: {json.dumps(question, ensure_ascii=False)}\n"
            "This is the critical review step. Follow the section `Critical review` of the instructions.")


def check_quote(source: Source, side: int, paper: Paper, labeled: dict[str, Passage]) -> Quote | None:
    if len(WORD.findall(source.quote)) < MIN_QUOTE_WORDS:
        return None
    if source.passage_id == f"{side + 1}-abstract":
        text = locate(source.quote, paper.abstract)
        return Quote(side=side, text=text) if text else None
    passage = labeled.get(source.passage_id)
    text = find_quote(source.quote, passage.text) if passage else None
    if text is None:
        return None
    return Quote(side=side, text=text, ref=Ref(paper_id=passage.paper_id, passage_id=passage.id,
                                               page=passage.page, quote=text))


def _numbers_supported(text: str, quotes: list[str]) -> bool:
    known = {n for quote in quotes for n in NUMBER.findall(quote)}
    return set(NUMBER.findall(text)) <= known


def check_review(review: Review, papers: list[Paper], sources: list[dict[str, Passage]]) -> Checked:
    """Keep the parts whose quotes are exact and whose numbers appear in those quotes."""
    aspects: list[dict[str, tuple[str, Quote]]] = []
    for side, proposed in enumerate((review.first, review.second)):
        kept = {}
        for name in ASPECTS:
            aspect = getattr(proposed, name)
            quote = check_quote(aspect, side, papers[side], sources[side]) if aspect else None
            if quote and name == "limitations" and not OWN_WORK.search(quote.text):
                quote = None  # Often a weakness of earlier methods.
            if quote and aspect.summary.strip() and _numbers_supported(aspect.summary, [quote.text]):
                kept[name] = (aspect.summary.strip(), quote)
        aspects.append(kept)
    points = []
    for point in review.points[:MAX_POINTS]:
        first = check_quote(point.first, 0, papers[0], sources[0])
        second = check_quote(point.second, 1, papers[1], sources[1])
        if first and second and _numbers_supported(point.statement, [first.text, second.text]):
            points.append((point.contradiction, point.statement.strip(), first, second))
    quotes = [q.text for kept in aspects for _, q in kept.values()]
    quotes += [q.text for _, _, first, second in points for q in (first, second)]
    # An explanation needs something to explain. Its numbers must come from the checked quotes.
    def free(text: str | None) -> str | None:
        return text.strip() if text and text.strip() and quotes and _numbers_supported(text, quotes) else None

    return Checked(aspects=aspects, points=points, explanation=free(review.explanation) if points else None,
                   experiment=free(review.experiment))


def review_refs(checked: Checked) -> list[Ref]:
    quotes = [q for name in ASPECTS for kept in checked.aspects if name in kept for q in (kept[name][1],)]
    quotes += [q for _, _, first, second in checked.points for q in (first, second)]
    return [q.ref for q in quotes if q.ref is not None]


def render_review(checked: Checked, papers: list[Paper], refs: list[Ref], cell) -> list[str]:
    def cite(quote: Quote) -> str:
        return f"[{refs.index(quote.ref) + 1}]" if quote.ref else "(abstract)"

    parts = []
    if any(checked.aspects):
        rows = [f"| | {cell(papers[0].title)} | {cell(papers[1].title)} |", "|---|---|---|"]
        for name in ASPECTS:
            cells = [f"{cell(kept[name][0])} {cite(kept[name][1])}" if name in kept else "not found in the passages"
                     for kept in checked.aspects]
            rows.append(f"| {name.capitalize()} | " + " | ".join(cells) + " |")
        parts.append("**Side-by-side analysis**\n\n" + "\n".join(rows))
    if checked.points:
        parts.append("**Agreements and contradictions**\n\n" + "\n".join(
            f"- {'Contradiction' if contradiction else 'Agreement'}: {' '.join(text.split())} {cite(a)} {cite(b)}"
            for contradiction, text, a, b in checked.points))
    if checked.explanation:
        parts.append("**Possible explanation** (interpretation by the model, not verified)\n\n"
                     + " ".join(checked.explanation.split()))
    if checked.experiment:
        parts.append("**Suggested experiment** (a suggestion, not a result)\n\n" + " ".join(checked.experiment.split()))
    return parts
