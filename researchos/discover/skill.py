"""Fixed discovery workflow: one catalog search, rendered with matched terms."""

from researchos.contracts import Answer, Context, Plan

from .search import matched_terms

EMPTY = "No matching papers were found in the local catalog."


def _cell(text: str) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")


def execute(plan: Plan, ctx: Context) -> Answer:
    papers = ctx.call("search", query=plan.question, limit=5)
    if not papers:
        return Answer(markdown=EMPTY, paper_ids=[])
    rows = ["| ID | Title | Year | Matched terms |", "|---|---|---|---|"]
    for paper in papers:
        terms = ", ".join(matched_terms(paper, plan.question))
        rows.append(f"| {_cell(paper.id)} | {_cell(paper.title)} | {paper.year} | {_cell(terms)} |")
    return Answer(markdown="\n".join(rows), paper_ids=[paper.id for paper in papers])
