"""Fixed comparison workflow: resolve, retrieve, extract, verify, compare."""

from researchos.contracts import Answer, Context, Finding, Paper, Passage, Plan, Ref

from .extract import Extraction, build_prompt, label_passages, to_finding
from .rules import missing_fields

ROWS = ("dataset", "split", "metric", "protocol")
SIDES = ("First", "Second")
PASSAGES_PER_PAPER = 6


def _check(extraction: Extraction, sources: list[dict[str, Passage]]):
    checked = [to_finding(result, labeled)
               for result, labeled in zip((extraction.first, extraction.second), sources, strict=True)]
    return [finding for finding, _ in checked], [problems for _, problems in checked]


def _extract(question: str, papers: list[Paper], sources: list[dict[str, Passage]], ctx: Context):
    """One model call for both papers, plus one correction if a proposed result was rejected."""
    extraction = ctx.generate(build_prompt(question, papers, sources), Extraction)
    findings, problems = _check(extraction, sources)
    proposed = (extraction.first, extraction.second)
    rejected = [f"{side} paper: {problem}"
                for side, result, finding, found in zip(SIDES, proposed, findings, problems)
                if result is not None and finding.ref is None for problem in found]
    if rejected:
        # Optional: skipped when the remaining calls or time do not allow it.
        repaired = ctx.generate(build_prompt(question, papers, sources, rejected), Extraction, optional=True)
        if repaired is not None:
            new_findings, new_problems = _check(repaired, sources)
            for i, finding in enumerate(findings):
                # A correction never replaces a result that already passed the checks.
                if finding.ref is None and new_findings[i].ref is not None:
                    findings[i], problems[i] = new_findings[i], new_problems[i]
    return findings, problems


def _cell(text: str | None) -> str:
    return " ".join((text or "not stated").split()).replace("|", "\\|")


def _score(finding: Finding, refs: list[Ref]) -> str:
    if finding.value is None or finding.ref is None:
        return "not found"
    unit = finding.unit or ""
    return f"{finding.value:.10g}{'' if unit == '%' else ' '}{unit}".strip() + f" [{refs.index(finding.ref) + 1}]"


def _render(papers: list[Paper], findings: list[Finding], problems: list[list[str]], refs: list[Ref],
            verdict: str, reason: str) -> str:
    table = [f"| | {_cell(papers[0].title)} | {_cell(papers[1].title)} |", "|---|---|---|",
             "| Result | " + " | ".join(_cell(_score(f, refs)) for f in findings) + " |"]
    for name in ROWS:
        table.append(f"| {name.capitalize()} | " + " | ".join(_cell(getattr(f, name)) for f in findings) + " |")
    parts = ["\n".join(table), f"**Verdict: {verdict}.** {reason}"]
    notes = [f"- {side} paper: {problem}" for side, found in zip(SIDES, problems) for problem in found]
    if notes:
        parts.append("**Not used**\n\n" + "\n".join(notes))
    if refs:
        # Keep this section last. The terminal turns it into clickable citations.
        titles = {paper.id: paper.title for paper in papers}
        parts.append("**Evidence**\n\n" + "\n".join(
            f'{i}. {titles[ref.paper_id]}, PDF page {ref.page}: "{ref.quote}"' for i, ref in enumerate(refs, 1)))
    return "\n\n".join(parts)


def execute(plan: Plan, ctx: Context) -> Answer:
    papers = [ctx.call("paper", paper_id=paper_id) for paper_id in plan.paper_ids]
    # The question alone favours passages that describe the topic. The second query also
    # looks for the sections that report scores.
    evidence = [ctx.call("passages", paper=paper, query=plan.question, k=PASSAGES_PER_PAPER,
                         queries=[f"{plan.question} results"]) for paper in papers]
    findings, problems = _extract(plan.question, papers, label_passages(evidence), ctx)

    refs = [finding.ref for finding in findings if finding.ref is not None]
    if refs:
        ctx.call("check_refs", refs=refs, passages=[p for found in evidence for p in found])
    if len(refs) == 2:
        result = ctx.call("compare", left=findings[0], right=findings[1])
        verdict, reason = result.verdict, result.reason
    else:
        # The controller only accepts comparisons of two verified results.
        gaps = [side.lower() for side, finding in zip(SIDES, findings) if "reference" in missing_fields(finding)]
        verdict = "insufficient"
        reason = f"No verified result for the {' and '.join(gaps)} paper."
    return Answer(markdown=_render(papers, findings, problems, refs, verdict, reason),
                  paper_ids=plan.paper_ids, refs=refs, verdict=verdict)
