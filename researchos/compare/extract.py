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

from .rules import FILLER, normalize, normalize_unit, protocol_facts

CONDITIONS = ("dataset", "split", "metric", "protocol")
MIN_QUOTE_WORDS = 3
WORD = re.compile(r"[^\W\d_]{2,}")
# Three numbers with no word between them, such as "28.0 37.0 (+9.0)": a table row whose
# column headers were lost in extraction. Nothing shows which number is the right one.
CAPTION = re.compile(r"\s*table\s*\d+", re.I)
ABBREVIATION = re.compile(r"\(([A-Z]{2,6})\)")
# These scores lie between 0 and 1, so a value above 1 can only be a percentage.
CHANGE = re.compile(r"\b(?:gain|improvement|increase|decrease|drop|difference)\b")
PROPORTION = re.compile(r"\b(?:accuracy|exact match|em|f1|precision|recall|coverage|(?:success|solve) rate)\b")
SPLIT_NOUN = "sets?|splits?|subset|partition|data|scores?|results|accuracy|questions|examples|samples|instances"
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
    protocol: str | None = Field(description=(
        "How the test was run, for example 5-shot, zero-shot, closed-book or open-domain. Never a method or model name."))
    reported_from: str | None = Field(default=None, description=(
        "Name of the other paper when this value is copied from it. Null for the authors' own result."))


def borrowed(result: Result) -> bool:
    """True when the model says that the value comes from another paper."""
    return normalize(result.reported_from) not in ("", "null", "none", "n/a")


class Extraction(Record):
    result: Result | None = Field(default=None, description="The paper's result, or null.")


class Setting(Record):
    passage_id: str = Field(description="Label of the passage that states the setting.")
    quote: str = Field(description="Continuous excerpt of that passage that states the setting, copied exactly.")
    protocol: str = Field(description="Only the setting, for example 5-shot, zero-shot, closed-book or open-domain.")


def label_passages(evidence: list[list[Passage]]) -> list[dict[str, Passage]]:
    """Short labels such as 2-1. Small models struggle to copy full passage IDs."""
    return [{f"{side}-{i}": passage for i, passage in enumerate(found, 1)}
            for side, found in enumerate(evidence, 1)]


def build_prompt(question: str, paper: Paper, labeled: dict[str, Passage], shared: str = "",
                 problems: list[str] | None = None) -> str:
    """Prompt for one paper. `shared` describes the result already found in the other paper."""
    data = {"title": paper.title, "passages": [{"passage_id": label, "page": p.page, "text": p.text}
                                               for label, p in labeled.items()]}
    prompt = (f"Paper:\n{json.dumps(data, ensure_ascii=False, indent=1)}\n"
              f"Question: {json.dumps(question, ensure_ascii=False)}\n"
              "The question may concern two papers. Extract the one result of this paper that best answers it.")
    if shared:
        prompt += (f"\nThe result chosen in the other paper is about: {shared}. Prefer a result of this paper on the "
                   "same dataset and metric if its passages report one.")
    if problems:
        prompt += "\nA previous attempt failed these checks. Fix them or use null:\n- " + "\n- ".join(problems)
    return prompt


def abbreviations(evidence: list[list[Passage]]) -> dict[str, str]:
    """Abbreviations that a passage defines, such as "Natural Questions (NQ)" or "exact match metric (EM)"."""
    found: dict[str, set[str]] = {}
    for text in (squash(p.text) for passages in evidence for p in passages):
        for match in ABBREVIATION.finditer(text):
            short = match[1]
            words = re.findall(r"[A-Za-z]+", text[max(0, match.start() - 100):match.start()])[-len(short) - 2:]
            for i in range(len(words) - len(short), -1, -1):
                name = words[i:i + len(short)]
                if "".join(word[0] for word in name).upper() == short:
                    found.setdefault(short, set()).add(" ".join(name).casefold())
                    break
    # Two meanings for one abbreviation: use neither.
    return {short: names.pop() for short, names in found.items() if len(names) == 1}


def _full_name(text: str, names: dict[str, str]) -> str:
    for short, name in names.items():
        if name in text.casefold():
            text = text.replace(f"({short})", "").strip()  # "Exact Match (EM)"
    return re.sub(r"\b[A-Z]{2,6}\b", lambda match: names.get(match[0], match[0]), text)


def _variants(text: str, names: dict[str, str]) -> list[str]:
    """The text as proposed, then with full names, then with abbreviations: a paper may only write "NQ"."""
    full = _full_name(text.strip(), names)
    short = full
    for abbreviation, name in names.items():
        short = re.sub(rf"\b{re.escape(name)}\b", abbreviation, short, flags=re.I)
    return [text, full, short]


def _stated(text: str, passages: list[Passage]) -> bool:
    """Every word of a condition must appear in one retrieved passage of the same paper."""
    words = set(re.findall(r"\w+", normalize(text)))
    # A bare number such as "1" names no condition and matches almost any passage.
    return any(w[-1].isalpha() for w in words) and any(words <= set(re.findall(r"\w+", normalize(p.text))) for p in passages)


def find_quote(quote: str, text: str) -> str | None:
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
    quote = result.quote
    if CAPTION.match(quote) and "| " in quote:
        quote = quote[quote.index("| "):]  # The caption and the row are not always neighbors.
    quote = find_quote(quote, passage.text)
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


def _split_stated(text: str, passages: list[Passage]) -> bool:
    """The split must be used as a noun: "test set" or "test scores", never "to test the model"."""
    words = [w for w in normalize(text).split() if w not in ("set", "split")]
    if not words:
        return False
    name = r"\s+".join(map(re.escape, words))
    return any(re.search(rf"\b{name}\s+(?:{SPLIT_NOUN})\b", normalize(p.text)) for p in passages)


def _is_method(protocol: str, quote: str) -> bool:
    """True for a method name: "standard prompting", or the row name of a rebuilt table."""
    row, bar, _ = quote.partition(" | ")
    words = set(normalize(protocol).split())
    if words <= FILLER | {"standard", "direct"}:
        return True
    return bool(bar) and not protocol_facts(protocol) and words <= set(re.findall(r"\w+", normalize(row)))


def to_finding(result: Result | None, labeled: dict[str, Passage],
               names: dict[str, str] | None = None) -> tuple[Finding, list[str]]:
    """Return the supported finding, with a note on anything withheld or deduced.

    `names` gives the full form of the abbreviations that the papers define.
    """
    names = names or {}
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
        if name == "protocol" and _is_method(text, ref.quote):
            problems.append(f"protocol {text!r} is the name of the method, not how the test was run")
        elif name == "split" and not _split_stated(text, passages):
            problems.append(f"split {text!r} is not stated in the retrieved passages")
        elif any(_stated(variant, passages) for variant in _variants(text, names)):
            fields[name] = _full_name(text.strip(), names)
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
    metric = fields.get("metric")
    name = normalize(metric)
    if "unit" not in fields and 1 < result.value <= 100 and PROPORTION.search(name) and not CHANGE.search(name):
        fields["unit"] = "%"
        problems = [p for p in problems if not p.startswith("unit ")]
        problems.append(f"unit % is deduced: {metric} cannot exceed 1, so {result.value:g} is a percentage")
    return Finding(value=result.value, ref=ref, **fields), problems


def _about(quote: str, labeled: dict[str, Passage], finding: Finding, names: dict[str, str]) -> bool:
    """The setting must belong to this result: the quote names its dataset, or is the caption of its own table."""
    def compact(text: str) -> str:
        return re.sub(r"[\W_]+", "", text).casefold()

    if finding.dataset and any(compact(name) in compact(quote) for name in _variants(finding.dataset, names)):
        return True
    # Names such as TriviaQA or GSM8K: the caption then describes another dataset.
    others = [w for w in re.findall(r"\w+", quote) if sum(c.isupper() for c in w) > 1 and w != "QA"]
    table = next(p.text for p in labeled.values() if p.id == finding.ref.passage_id)
    return bool(CAPTION.match(quote)) and not others and find_quote(quote, table) is not None


def to_protocol(setting: Setting | None, labeled: dict[str, Passage], finding: Finding,
                names: dict[str, str]) -> tuple[str | None, Ref | None]:
    """Return the setting and its source only when an exact quote names it for this result."""
    passage = labeled.get(setting.passage_id) if setting else None
    if passage is None:
        return None, None
    quote = find_quote(setting.quote, passage.text)
    facts = protocol_facts(setting.protocol)
    if quote is None or len(WORD.findall(quote)) < MIN_QUOTE_WORDS or not facts:
        return None, None
    if protocol_facts(quote) != facts:
        return None, None  # The quote names no setting, or another one.
    if not _about(quote, labeled, finding, names):
        return None, None
    return setting.protocol.strip(), Ref(paper_id=passage.paper_id, passage_id=passage.id, page=passage.page, quote=quote)
