"""Rebuild table rows with their column names from the position of each word.

Plain extraction keeps the numbers of a table but loses its columns. This module matches
each number with the header above it. It gives up whenever a column is not clear, because
a missing row is safer than a score under the wrong name.
"""

import re
from collections import Counter
from dataclasses import dataclass

from researchos.core import deadline

CAPTION = re.compile(r"table\s*\d+\s*[:.|]", re.I)
LETTERS = re.compile(r"[^\W\d_]{2,}")
NUMBER = re.compile(r"\d")
# Digits and symbols only, optionally with a footnote letter as in "57.4b".
VALUE = re.compile(r"[^a-zA-Z]*\d(?:[a-z]|[^a-zA-Z]*)")
SCORE = re.compile(r"\d+\.\d")
EMPTY = {"-", "\u2013", "\u2014", "\u2212", "--", "/"}
MAX_CAPTION = 400
MAX_HEADER_LINES = 3
CAPTION_DISTANCE = 45  # points between a table and its caption
LABEL_SHIFT = 60       # a single label this far to the left is not part of the table
COLUMN_GAP = 90        # a number further right belongs to a figure or to another table


@dataclass
class Cell:
    x0: float
    x1: float
    text: str

    @property
    def numeric(self) -> bool:
        return self.text in EMPTY or bool(VALUE.fullmatch(self.text))

    @property
    def middle(self) -> float:
        return (self.x0 + self.x1) / 2

    def over(self, other) -> bool:
        return min(self.x1, other.x1) - max(self.x0, other.x0) > 0.5


@dataclass
class Line:
    y0: float
    y1: float
    cells: list[Cell]


@dataclass
class Row:
    y0: float
    y1: float
    label: list[Cell]
    values: list[Cell]


def _lines(words) -> list[Line]:
    """Group words that share a baseline, then split each line at gaps wider than a space."""
    grouped: list[list] = []
    for word in sorted(words, key=lambda w: (w[3], w[0])):
        if grouped and abs(word[3] - grouped[-1][0][3]) <= 0.3 * (word[3] - word[1]):
            grouped[-1].append(word)
        else:
            grouped.append([word])
    lines = []
    for group in grouped:
        cells = []
        for x0, y0, x1, y1, text, *_ in sorted(group):
            if cells and x0 - cells[-1].x1 <= 0.4 * (y1 - y0):
                cells[-1] = Cell(cells[-1].x0, max(cells[-1].x1, x1), f"{cells[-1].text} {text}")
            else:
                cells.append(Cell(x0, x1, text))
        lines.append(Line(min(w[1] for w in group), max(w[3] for w in group), cells))
    return lines


def _rows(line: Line) -> list[Row]:
    """Text followed by numbers. Tables printed side by side give several rows per line."""
    rows, label, values = [], [], []
    for cell in [*line.cells, None]:
        if cell is not None and cell.numeric:
            values.append(cell)
            continue
        if values:
            # A score inside the label means that a column could not be separated.
            if (label and LETTERS.search(" ".join(c.text for c in label))
                    and not any(SCORE.match(c.text) for c in label)) and any(NUMBER.search(c.text) for c in values):
                rows.append(Row(line.y0, line.y1, label, values))
            label, values = [], []
        if cell is not None:
            label.append(cell)
    return rows


def _near(values: list[Cell], known: list[Cell]) -> list[Cell]:
    """Drop numbers far to the right, unless they continue a known column."""
    kept = values[:1]
    for cell in values[1:]:
        if cell.x0 - kept[-1].x1 < COLUMN_GAP or any(cell.over(k) for k in known):
            kept.append(cell)
    return kept


def _columns(rows: list[Row]) -> list[Cell] | None:
    """Merge values that overlap vertically. None when one row has two numbers in a column."""
    columns: list[Cell] = []
    for cell in sorted((c for r in rows for c in r.values), key=lambda c: c.x0):
        if columns and cell.over(columns[-1]):
            columns[-1] = Cell(columns[-1].x0, max(columns[-1].x1, cell.x1), "")
        else:
            columns.append(Cell(cell.x0, cell.x1, ""))
    for row in rows:
        for column in columns:
            inside = [c.text for c in row.values if c.over(column)]
            if sum(bool(NUMBER.search(t)) and "/" not in t for t in inside) > 1:
                return None
    return columns


def _names(headers: list[Line], columns: list[Cell], left: float, right: float) -> list[str]:
    """Column names, nearest header line last. An empty name means that it is unclear."""
    names = [""] * len(columns)
    extents = [Cell(c.x0, c.x1, "") for c in columns]
    for line in headers:  # from the line just above the values, upwards
        cells = [c for c in line.cells if c.x1 > left and c.x0 < right]
        if not cells:
            continue
        hits = [[i for i, e in enumerate(extents) if c.over(e)] for c in cells]
        owned = Counter(i for hit in hits for i in hit)
        if all(len(hit) <= 1 for hit in hits) and all(n == 1 for n in owned.values()) and len(owned) == len(columns):
            groups = hits
        else:
            groups = _spans(cells, extents)
            if groups is None:
                break
        for cell, group in zip(cells, groups):
            for i in group:
                names[i] = f"{cell.text} {names[i]}".strip()
                if len(group) == 1:
                    extents[i] = Cell(min(extents[i].x0, cell.x0), max(extents[i].x1, cell.x1), "")
    return names


def _spans(cells: list[Cell], columns: list[Cell]) -> list[list[int]] | None:
    """Assign each header to the neighboring columns it is centered on."""
    groups: list[list[int]] = [[] for _ in cells]
    for i, column in enumerate(columns):
        nearest = min(range(len(cells)), key=lambda j: abs(cells[j].middle - column.middle))
        groups[nearest].append(i)
    for cell, group in zip(cells, groups):
        if group:
            x0, x1 = columns[group[0]].x0, columns[group[-1]].x1
            if abs(cell.middle - (x0 + x1) / 2) > max(6, 0.12 * (x1 - x0)):
                return None
    return groups


def _captions(words) -> list[tuple[Cell, float, float]]:
    """Each caption with its vertical position. It may share a text block with its table."""
    found, blocks = [], {}
    for word in words:
        blocks.setdefault(word[5], []).append(word)
    for block in blocks.values():
        for i, word in enumerate(block):
            if word[7] == 0 and CAPTION.match(" ".join(w[4] for w in block[i:i + 3])):
                text = " ".join(w[4] for w in block[i:])
                found.append((Cell(min(w[0] for w in block[i:]), max(w[2] for w in block[i:]), text[:MAX_CAPTION]),
                              word[1], block[-1][3]))
                break
    return found


def _tables(lines: list[Line]):
    """Runs of rows whose values line up, each with the lines above it."""
    open_tables, done = [], []
    for number, line in enumerate(lines):
        height = line.y1 - line.y0
        rows = _rows(line)
        kept = []
        for table in open_tables:
            last = table["rows"][-1]
            x0, x1 = table["x0"], table["x1"]
            match = next((r for r in rows if r.values[0].x0 < x1 and r.values[-1].x1 > x0 and r.label[0].x0 < x1
                          and 2 * sum(any(v.over(w) for w in table["seen"]) for v in r.values) >= len(r.values)), None)
            if line.y0 - last.y1 > 2.2 * height:
                done.append(table)
            elif match:
                rows.remove(match)
                match.values = _near(match.values, table["seen"])
                table["rows"].append(match)
                table["seen"] += match.values
                table["x0"], table["x1"] = min(x0, match.values[0].x0), max(x1, match.values[-1].x1)
                kept.append(table)
            elif sum(c.x1 > x0 and c.x0 < x1 for c in line.cells) >= 1:
                done.append(table)  # New headers or a paragraph below the values.
            else:
                kept.append(table)
        open_tables = kept
        for row in rows:
            row.values = _near(row.values, [])
            open_tables.append({"rows": [row], "seen": list(row.values), "first": number,
                                "x0": row.values[0].x0, "x1": row.values[-1].x1})
    return done + open_tables


def _distance(caption, top: float, bottom: float, x0: float, x1: float) -> float | None:
    """Vertical gap between a caption and a table that share a column of the page."""
    cell, y0, y1 = caption
    if cell.x0 >= x1 or cell.x1 <= x0:
        return None
    gap = top - y1 if y0 < top else y0 - bottom
    return abs(gap) if -10 < gap < CAPTION_DISTANCE else None


def rebuild(words, max_chars: int) -> list[str]:
    """Text of each table that could be rebuilt: its caption, then one line per row.

    `words` is the output of PyMuPDF's page.get_text("words").
    """
    captions = _captions(words)
    if not captions:
        return []
    blocks: dict[int, list[str]] = {}
    for word in words:
        blocks.setdefault(word[5], []).append(word[4])
    prose = {number for number, block in blocks.items()
             if (sum(map(len, block)) >= 120 or CAPTION.match(" ".join(block[:3])))
             and sum(bool(VALUE.fullmatch(w)) for w in block) < 0.15 * len(block)}
    lines = _lines([w for w in words if w[5] not in prose and "\ufffd" not in w[4]])
    found = []
    for table in _tables(lines):
        deadline.remaining()
        rows = table["rows"]
        columns = _columns(rows) if len(rows) > 1 else None
        if not columns:
            continue
        left, right = min(max(r.label[-1].x1 for r in rows), columns[0].x0) - 1, columns[-1].x1 + 15
        headers, top = [], rows[0].y0
        for line in reversed(lines[:table["first"]]):
            if len(headers) == MAX_HEADER_LINES or top - line.y1 > 1.2 * (line.y1 - line.y0):
                break
            if any(CAPTION.match(c.text) for c in line.cells) or _rows(line):
                break
            if any(c.x1 > rows[0].label[0].x0 and c.x0 < right for c in line.cells):
                top = line.y0
            if any(c.x1 > left and c.x0 < right for c in line.cells):
                headers.append(line)
        names = _names(headers, columns, left, right)
        found.append((rows, columns, names, top))

    # A caption describes one table: the closest. A table without a caption is left out.
    pairs = sorted((gap, t, c) for t, (rows, columns, _, top) in enumerate(found) for c, caption in enumerate(captions)
                   if (gap := _distance(caption, top, rows[-1].y1, min(r.label[0].x0 for r in rows),
                                        columns[-1].x1)) is not None)
    owner: dict[int, int] = {}
    for _, t, c in pairs:
        if t not in owner and c not in owner.values():
            owner[t] = c

    texts = []
    for t, (rows, columns, names, _) in enumerate(found):
        repeated = Counter(names)
        clear = [i for i, name in enumerate(names) if LETTERS.search(name) and repeated[name] == 1]
        if not clear or t not in owner:
            continue
        labels = Counter(" ".join(c.text for c in r.label) for r in rows)
        starts = sorted(r.label[0].x0 for r in rows)
        body = []
        for row in rows:
            label = " ".join(c.text for c in row.label)
            if row.label[0].x0 == starts[0] and starts[1] - starts[0] > LABEL_SHIFT:
                continue  # Text of the neighboring page column.
            cells = []
            for i in clear:
                value = " ".join(c.text for c in row.values if c.over(columns[i]))
                if NUMBER.search(value):
                    cells.append(f"{names[i]}: {value}")
            if labels[label] == 1 and cells:
                # The outer bars keep a number at a line end apart from the next row's name.
                body.append(f"| {' | '.join([label, *cells])} |")
        if not body:
            continue
        caption = current = captions[owner[t]][0].text
        for line in body:
            if len(current) + len(line) + 1 > max_chars and current != caption:
                texts.append(current)
                current = caption
            current += "\n" + line
        texts.append(current)
    return texts
