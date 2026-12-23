"""Synthetic v1 plugin examples for integration development."""

from pathlib import Path

from researchos.contracts import Answer, Comparison, Finding, Paper, Passage, Plugin, Ref, ToolError

HERE = Path(__file__).parent
PAPERS = {
    key: Paper(id=key, title=f"Fixture {key}", year=2025, abstract="Synthetic retrieval",
               source_url=f"https://example.org/{key}", pdf_path=f"{key}.pdf")
    for key in ("P01", "P02")
}


def discover(plan, ctx):
    papers = ctx.call("search", query=plan.question)
    return Answer(markdown=", ".join(p.title for p in papers) or "No matches.",
                  paper_ids=[p.id for p in papers])


def evidence(plan, ctx):
    papers = [ctx.call("paper", paper_id=key) for key in plan.paper_ids]
    passages = [ctx.call("passages", paper=p, query=plan.question)[0] for p in papers]
    refs = [Ref(paper_id=p.paper_id, passage_id=p.id, page=p.page, quote=p.text) for p in passages]
    ctx.call("check_refs", refs=refs, passages=passages)
    return refs


def read(plan, ctx):
    refs = evidence(plan, ctx)
    return Answer(markdown=refs[0].quote, paper_ids=plan.paper_ids, refs=refs)


def comparison(plan, ctx):
    refs = evidence(plan, ctx)
    findings = []
    for ref in refs:
        score, split = ref.quote.split()
        findings.append(Finding(dataset="demo", split=split, metric="accuracy",
                                protocol="fixture", value=float(score[:-1]), unit="%", ref=ref))
    result = ctx.call("compare", left=findings[0], right=findings[1])
    table = "| Paper | Accuracy | Split |\n|---|---|---|\n"
    for f in findings:
        table += f"| {f.ref.paper_id} | {f.value:g}% | {f.split} |\n"
    return Answer(markdown=table + "\n" + result.reason, paper_ids=plan.paper_ids,
                  refs=refs, verdict=result.verdict)


def plugins(*, matched=False, missing=False):
    def paper(paper_id):
        if paper_id not in PAPERS:
            raise ToolError("NOT_FOUND")
        return PAPERS[paper_id]

    def passages(paper, query, k=4):
        if missing and paper.id == "P02":
            return []
        text = "84% test" if paper.id == "P01" else ("81% test" if matched else "81% validation")
        return [Passage(id=paper.id + "-a", paper_id=paper.id, page=1, text=text)]

    def compare(left, right):
        same = left.split == right.split
        return Comparison(left=left, right=right, verdict="comparable" if same else "incompatible",
                          reason=(f"Difference of {abs(left.value-right.value):g} percentage points."
                                  if same else "Different splits prevent ranking."))

    def check_refs(refs, passages):
        return all(any((r.paper_id, r.passage_id, r.page, r.quote) ==
                       (p.paper_id, p.id, p.page, p.text) for p in passages) for r in refs)

    path = HERE / "SKILL.md"
    return [
        Plugin("discover", path, {"paper": paper, "search": lambda query, limit=5:
                                  list(PAPERS.values())[:limit]}, discover),
        Plugin("read", path, {"passages": passages, "check_refs": check_refs}, read),
        Plugin("compare", path, {"compare": compare}, comparison),
    ]
