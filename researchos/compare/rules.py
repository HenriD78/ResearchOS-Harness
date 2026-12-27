"""Decide whether two reported results can be compared directly. No model is involved."""

import re
from decimal import Decimal

from researchos.contracts import Comparison, Finding

# Every condition that must match before two values can be compared.
CONDITIONS = ("dataset", "split", "metric", "protocol", "unit")
PERCENT = {"%", "percent", "per cent", "percentage"}
SHOTS = re.compile(r"\b(zero|one|few|\d+) shot\b")
BOOK = re.compile(r"\b(open|closed) book\b")
DOMAIN = re.compile(r"\b(open|closed) domain\b")
# Words that do not change an evaluation setting: "5-shot" and "5-shot prompting" are the same.
FILLER = {"a", "the", "with", "prompt", "prompts", "prompting", "setting", "setup", "evaluation", "example",
          "examples", "exemplars", "qa", "question", "answering"}


def normalize(text: str | None) -> str:
    """Ignore case, spacing, hyphens and underscores. Never guess that two names are synonyms."""
    return " ".join((text or "").casefold().replace("-", " ").replace("_", " ").split())


def normalize_unit(unit: str | None) -> str:
    """Accept spellings of percent. Never convert between units, such as 0.84 and 84%."""
    name = normalize(unit)
    return "%" if name in PERCENT else name


def _condition(finding: Finding, name: str) -> str:
    value = getattr(finding, name)
    return normalize_unit(value) if name == "unit" else normalize(value)


def protocol_facts(text: str | None) -> dict[str, str]:
    """The parts of a protocol that can be compared for certain: number of shots, open or closed book or domain."""
    name = normalize(text)
    facts = {}
    if match := SHOTS.search(name):
        facts["shots"] = {"zero": "0", "one": "1"}.get(match[1], match[1])
    if match := BOOK.search(name):
        facts["book"] = match[1]
    if match := DOMAIN.search(name):
        facts["domain"] = match[1]
    return facts


def _same_protocol(left: str, right: str) -> bool | None:
    first, second = protocol_facts(left), protocol_facts(right)
    for name in first.keys() & second.keys():
        values = {first[name], second[name]}
        # "few-shot" may well be "5-shot", but never "zero-shot".
        if len(values) == 2 and ("few" not in values or "0" in values):
            return False
    return True if set(left.split()) - FILLER == set(right.split()) - FILLER else None


def _metric(finding: Finding) -> str:
    """The metric without the dataset name: "GSM8K accuracy" is accuracy."""
    name, dataset = normalize(finding.metric), normalize(finding.dataset)
    rest = re.sub(rf"\b{re.escape(dataset)}\b", " ", name) if dataset else name
    return " ".join(w for w in rest.split() if w not in ("on", "in")) or name


def same(name: str, left: Finding, right: Finding) -> bool | None:
    """True or False when it is certain. None when two names may or may not mean the same thing."""
    a, b = (_metric(left), _metric(right)) if name == "metric" else (_condition(left, name), _condition(right, name))
    if a.replace(" ", "") == b.replace(" ", ""):
        return True
    if name == "unit":
        return False
    if name == "protocol":
        return _same_protocol(a, b)
    first, second = a.split(), b.split()
    if name == "split" and set(first) - {"set", "split"} == set(second) - {"set", "split"}:
        return True  # "test" and "test set"
    if set(first) < set(second) or set(second) < set(first):
        return None  # "accuracy" and "exact match accuracy"
    short, long = sorted((first, second), key=len)
    if len(short) == 1 and len(long) > 1 and short[0] == "".join(word[0] for word in long):
        return None  # "NQ" and "Natural Questions", when no passage confirms the abbreviation
    return False


def missing_fields(finding: Finding) -> list[str]:
    """A blank condition is missing. A score of zero is a real value."""
    missing = [name for name in CONDITIONS if not _condition(finding, name)]
    if finding.value is None:
        missing.append("value")
    if finding.ref is None:
        missing.append("reference")
    return missing


def _difference(left: Finding, right: Finding) -> str:
    # Decimal avoids float noise such as 84.3 - 81.2 = 3.0999999999999943.
    gap = Decimal(str(left.value)) - Decimal(str(right.value))
    if not gap:
        return "Both papers report the same value."
    unit = "percentage points" if normalize_unit(left.unit) == "%" else left.unit.strip()
    direction = "higher" if gap > 0 else "lower"
    return f"The first value is {abs(gap).normalize():f} {unit} {direction} than the second."


def compare(left: Finding, right: Finding) -> Comparison:
    """Return the verdict. One known difference is enough to block a ranking.

    1. No value or no reference: there is no result to compare.
    2. A condition stated by both papers differs: incompatible, even if another is unknown.
    3. A condition is not stated, or its two names may not mean the same thing: insufficient.
    4. Everything matches: report the difference.
    """
    missing = {"first": missing_fields(left), "second": missing_fields(right)}
    gaps = "; ".join(f"{side} result: {', '.join(names)}" for side, names in missing.items() if names)
    no_result = any(name in names for names in missing.values() for name in ("value", "reference"))
    different, unclear, matching = [], [], []
    for name in CONDITIONS:
        if _condition(left, name) and _condition(right, name):
            match = same(name, left, right)
            if match:
                matching.append(name)
            else:
                pair = f"{name} ({getattr(left, name).strip()} vs {getattr(right, name).strip()})"
                (unclear if match is None else different).append(pair)
    if different and not no_result:
        verdict = "incompatible"
        reason = f"Different conditions prevent ranking: {', '.join(different)}."
        if gaps:
            reason += f" Also not stated. {gaps}."
    elif gaps or unclear:
        verdict, reason = "insufficient", f"Missing information. {gaps}." if gaps else ""
        if unclear:
            reason = f"{reason} Not clear whether these are the same: {', '.join(unclear)}.".strip()
        if matching and not no_result:
            reason += f" Already matching: {', '.join(matching)}. The values are shown side by side, not ranked."
    else:
        verdict = "comparable"
        # Higher is not always better, and one pair of scores proves no significance.
        reason = f"All conditions match. {_difference(left, right)} This does not show statistical significance."
    return Comparison(verdict=verdict, reason=reason, left=left, right=right)
