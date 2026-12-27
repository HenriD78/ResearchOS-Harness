"""Decide whether two reported results can be compared directly. No model is involved."""

from decimal import Decimal

from researchos.contracts import Comparison, Finding

# Every condition that must match before two values can be compared.
CONDITIONS = ("dataset", "split", "metric", "protocol", "unit")
PERCENT = {"%", "percent", "per cent", "percentage"}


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
    3. A condition is not stated: nothing proves that the values can be compared.
    4. Everything matches: report the difference.
    """
    missing = {"first": missing_fields(left), "second": missing_fields(right)}
    gaps = "; ".join(f"{side} result: {', '.join(names)}" for side, names in missing.items() if names)
    no_result = any(name in names for names in missing.values() for name in ("value", "reference"))
    different = [f"{name} ({getattr(left, name).strip()} vs {getattr(right, name).strip()})"
                 for name in CONDITIONS
                 if _condition(left, name) and _condition(right, name)
                 and _condition(left, name) != _condition(right, name)]
    if different and not no_result:
        verdict = "incompatible"
        reason = f"Different conditions prevent ranking: {', '.join(different)}."
        if gaps:
            reason += f" Also not stated. {gaps}."
    elif gaps:
        verdict, reason = "insufficient", f"Missing information. {gaps}."
    else:
        verdict = "comparable"
        # Higher is not always better, and one pair of scores proves no significance.
        reason = f"All conditions match. {_difference(left, right)} This does not show statistical significance."
    return Comparison(verdict=verdict, reason=reason, left=left, right=right)
