"""Ruled tables in a picture of a page: where their rows and columns are.

Some labs print results in a grid of ruled cells (Berkeley HeartLab).
OCR over the whole page reads such a grid poorly: the rules run into the
letters, and a shaded cell's dots hide its value. The rules themselves are
easy to find, and give each cell's box, so a reader can read each cell on
its own (see ocr.read_cells) and know a value's column from the rules
rather than from where OCR placed its words.

A rule is a run of ink at least MIN_RULE pixels long and at most THICK
pixels thick; a filled block is thicker, and a shaded cell's dots are
short. A table is a stack of horizontal rules with the same two ends, each
joined to the next by a vertical rule at its left end. Its columns are
found row by row: the vertical rules that cross the row.
"""

import re
from dataclasses import dataclass

from PIL import Image

MIN_RULE = 40  # pixels
THICK = 6  # pixels
GAP = 4  # pixels: pieces of a rule this close (broken by a speck) are one rule
END = 8  # pixels: rules whose ends are this close are a table's same edges
CLEAR = 1  # pixels: a cell's box keeps this far inside its rules' edges


@dataclass
class Rule:
    at: float  # the middle of the rule across its thickness: y for a horizontal rule, x for a vertical one
    start: float  # where it starts and ends along its length
    end: float
    half: float = 0.5  # half its thickness


@dataclass
class Row:
    top: Rule  # the rule above it
    bottom: Rule
    columns: list[Rule]  # the vertical rules that cross the row, left to right

    def cells(self) -> list[tuple[int, int, int, int]]:
        """The box inside each cell of the row, left to right, as (x0, top, x1, bottom) in pixels."""
        top = _inside(self.top, 1)
        bottom = _inside(self.bottom, -1)
        return [(_inside(a, 1), top, _inside(b, -1), bottom)
                for a, b in zip(self.columns, self.columns[1:], strict=False)]


def _inside(rule: Rule, side: int) -> int:
    """The first pixel clear of a rule, after it (side 1) or before it (side -1), as a box edge."""
    if side > 0:
        return int(rule.at + rule.half) + 1 + CLEAR
    return int(rule.at - rule.half) - CLEAR  # a box's right and bottom edges are exclusive


@dataclass
class Table:
    rows: list[Row]

    @property
    def top(self) -> float:
        return self.rows[0].top.at

    @property
    def bottom(self) -> float:
        return self.rows[-1].bottom.at

    @property
    def left(self) -> float:
        return min(r.columns[0].at for r in self.rows)

    @property
    def right(self) -> float:
        return max(r.columns[-1].at for r in self.rows)


def tables(image: Image.Image) -> list[Table]:
    """The ruled tables on the page, top to bottom; a box with no rules inside is a table of one cell."""
    ink = image.convert("L").point(lambda v: 0 if v < 128 else 255)
    across = _joined(_rules(ink))
    down = _joined(_rules(ink.transpose(Image.Transpose.TRANSPOSE)))
    across.sort(key=lambda r: r.at)
    used: set[int] = set()
    found = []
    for i, first in enumerate(across):
        if i in used:
            continue
        rows = []
        above = first
        for j in range(i + 1, len(across)):
            below = across[j]
            if j in used or abs(below.start - above.start) > END or abs(below.end - above.end) > END:
                continue
            crossing = [v for v in down if v.start <= above.at + GAP and v.end >= below.at - GAP
                        and above.start - END <= v.at <= above.end + END]
            if not any(abs(v.at - above.start) <= END for v in crossing):
                break  # the next rule with these ends isn't joined to this one: another table
            rows.append(Row(above, below, _apart(sorted(crossing, key=lambda v: v.at))))
            used.add(j)
            above = below
        if rows:
            found.append(Table(rows))
    return sorted(found, key=lambda t: (t.top, t.left))


def _apart(columns: list[Rule]) -> list[Rule]:
    """Column rules with a second rule beside one left out: two boxes printed side by side share an edge."""
    out: list[Rule] = []
    for v in columns:
        if not out or v.at - out[-1].at > END:
            out.append(v)
    return out


def _rules(ink: Image.Image) -> list[Rule]:
    """The horizontal rules in a black and white picture: long runs of ink on a few adjacent rows."""
    data, width = ink.tobytes(), ink.width
    run = re.compile(rb"\x00{%d,}" % MIN_RULE)
    rules: list[list[int]] = []  # first row, last row, start, end
    open_: list[list[int]] = []
    for y in range(ink.height):
        for m in run.finditer(data, y * width, (y + 1) * width):
            x0, x1 = m.start() - y * width, m.end() - y * width
            rule = next((r for r in open_ if r[2] < x1 and x0 < r[3]), None)
            if rule is None:
                rule = [y, y, x0, x1]
                rules.append(rule)
                open_.append(rule)
            rule[1], rule[2], rule[3] = y, min(rule[2], x0), max(rule[3], x1)
        open_ = [r for r in open_ if r[1] == y]
    return [Rule((r[0] + r[1]) / 2, r[2], r[3] - 1, (r[1] - r[0] + 1) / 2) for r in rules if r[1] - r[0] < THICK]


def _joined(rules: list[Rule]) -> list[Rule]:
    """Pieces of one rule, broken where something crosses it, made one."""
    out: list[Rule] = []
    for r in sorted(rules, key=lambda r: (r.start, r.at)):
        same = next((o for o in out if abs(o.at - r.at) <= 3 and r.start <= o.end + GAP), None)
        if same is None:
            out.append(Rule(r.at, r.start, r.end, r.half))
        else:
            same.end = max(same.end, r.end)
            same.half = max(same.half, r.half)
    return out
