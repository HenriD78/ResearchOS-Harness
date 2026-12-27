"""Fixed comparison workflow: resolve, retrieve, extract, verify, compare."""

from researchos.contracts import Answer, Context, Finding, Paper, Passage, Plan, Ref

from .extract import Extraction, abbreviations, build_prompt, label_passages, to_finding
from .rules import missing_fields

ROWS = ("dataset", "split", "metric", "protocol")
SIDES = ("First", "Second")
PASSAGES_PER_PAPER = 6


def _shared(finding: Finding) -> str:
    return ", ".join(text for text in (finding.dataset, finding.metric) if text)


def _extract(question: str, papers: list[Paper], sources: list[dict[str, Passage]], ctx: Context):
    """One model call per paper, plus one correction for the first rejected result."""
    names = abbreviations([list(labeled.values()) for labeled in sources])
    findings, problems, rejected = [], [], []
    for i, (paper, labeled) in enumerate(zip(papers, sources, strict=True)):
        shared = _shared(findings[0]) if findings else ""
        result = ctx.generate(build_prompt(question, paper, labeled, shared), Extraction).result
        finding, found = to_finding(result, labeled, names)
        findings.append(finding)
        problems.append(found)
        if result is not None and finding.ref is None:
            rejected.append(i)
    if rejected:
        i = rejected[0]
        prompt = build_prompt(question, papers[i], sources[i], _shared(findings[1 - i]), problems[i])
        # Optional: skipped when the remaining calls or time do not allow it.
        repaired = ctx.generate(prompt, Extraction, optional=True)
        if repaired is not None:
            finding, found = to_finding(repaired.result, sources[i], names)
            if finding.ref is not None:
                findings[i], problems[i] = finding, found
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
        parts.append("**Notes**\n\n" + "\n".join(notes))
    if refs:
        # Keep this section last. The terminal turns it into clickable citations.
        titles = {paper.id: paper.title for paper in papers}
        parts.append("**Evidence**\n\n" + "\n".join(
            f'{i}. {titles[ref.paper_id]}, PDF page {ref.page}: "{ref.quote}"' for i, ref in enumerate(refs, 1)))
    return "\n\n".join(parts)


def execute(plan: Plan, ctx: Context) -> Answer:
    papers = [ctx.call("paper", paper_id=paper_id) for paper_id in plan.paper_ids]
    # The question alone favours passages that describe the topic. The other queries
    # look for the sections that report scores and for how the test was run.
    evidence = [ctx.call("passages", paper=paper, query=plan.question, k=PASSAGES_PER_PAPER,
                         queries=[f"{plan.question} results",
                                  f"{plan.question} evaluation metric few-shot prompts"]) for paper in papers]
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
