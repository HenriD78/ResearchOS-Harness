"""Choose an explanation strategy without spending a model call."""

import re

from researchos.evidence.retrieval import PAGE


OBJECTIVES = {
    "guide": r"\b(teach me|reading guide|overview|summari[sz]e|walk me through|full course)\b",
    "equation": r"\b(equations?|formula|deriv\w*|mathematics|mathematical)\b",
    "critique": r"\b(critic\w*|limitations?|weakness\w*|trade.?offs?|assumptions?)\b",
    "motivation": r"\b(why|motiv\w*|revolutionary|breakthrough|advantages?)\b",
    "architecture": r"\b(architecture|information flow|how does|how do|mechanism)\b",
    "experiment": r"\b(experiments?|methodology|experimental evidence|what supports|how was .* evaluated)\b",
    "concept": r"\b(what is|what are|explain|intuition|concept|understand)\b",
}
FACTUAL = re.compile(r"\b(how many|how much|which|what (?:was|is) the (?:accuracy|score|success rate|dataset|metric|value|size|number))\b")
FACETS = {
    "guide": ("abstract introduction motivation", "method architecture", "experiments results", "limitations discussion"),
    "equation": ("equation mathematical formulation variables", "mechanism computation", "motivation assumptions"),
    "critique": ("limitations assumptions discussion", "evaluation results", "method complexity tradeoffs"),
    "motivation": ("introduction previous approaches limitations", "advantages complexity parallelization", "experiments results"),
    "architecture": ("architecture components", "mechanism information flow", "mathematical formulation"),
    "experiment": ("dataset evaluation protocol", "results metrics", "limitations discussion"),
    "concept": ("definition mechanism", "mathematical formulation", "motivation previous approaches", "results limitations"),
}

GUIDANCE = {
    "guide": "Cover the research problem, method, main results, limitations and a learning takeaway.",
    "equation": "Include the formula, define each variable and dimension, explain each operation and give a worked numerical example.",
    "critique": "Quote the relevant claim; examine assumptions, limitations, alternatives and implications.",
    "motivation": "Explain prior approaches, the paper's specific breakthrough, advantages, experimental support and remaining trade-offs. Include a critical_analysis block tied to a relevant verified claim. Identify any missing evidence.",
    "architecture": "Explain components and information flow step by step, with a concrete example.",
    "experiment": "Identify datasets, methodology, metrics, results and what the evidence actually establishes.",
    "concept": "Define the concept, build intuition, explain the mechanism step by step. For mathematical concepts include the formula, variable definitions and a worked numerical example with consistent dimensions and checked intermediate calculations.",
    "factual": "Give a short direct answer and its citation. If unavailable, explain the evidence gap.",
}


def learning(question: str) -> tuple[list[str], list[str]]:
    text = question.lower()
    objectives = [name for name, pattern in OBJECTIVES.items() if re.search(pattern, text)]
    if not objectives or (objectives == ["concept"] and FACTUAL.search(text)):
        return ["factual"], []
    if PAGE.search(question):
        return objectives, []
    topic = re.match(r"what (?:is|are) (.+?)(?:\?|$)", text)
    topic = topic[1] if topic else question
    facets = list(dict.fromkeys(facet for objective in objectives for facet in FACETS[objective]))
    if "concept" in objectives and "motivation" in objectives:
        facets = ["definition mechanism", "mathematical formulation variables",
                  "advantages computational complexity sequential operations recurrent limitations",
                  "experimental results reported score improvement benchmark performance"]
    return objectives, [f"{topic} {facet}" for facet in facets[:4]]
