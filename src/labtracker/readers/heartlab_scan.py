"""Berkeley HeartLab reports, faxed: results printed in ruled grids, read cell by cell.

Each section of the report is a ruled grid under a header:

    NCEP ATP III  |               | Normal | Inter-  | At   | Last  | Alert | ATP III | Reference |
    Lipid Tests   |               |        | mediate | Risk | Visit | Value | Goal    | Range*    |
                  | Total         |        |   238   |      |       | >=200 |  <200   | 136 - 225 |
                  | Cholesterol   |        |         |      |       |       |         |           |
                  | (mg/dL)       |        |         |      |       |       |         |           |

A test's value is printed in the column of the category it falls in:
Normal, Intermediate or At Risk, or, for the other chemistries, Normal or
Abnormal. Its cell is shaded light gray, or dark gray with the value in
white when it is at risk or abnormal. The unit is printed in the name's
cell. Last Visit holds the value on the patient's previous report, which
is not a result of this one. The LDL peak is printed in the column of its
pattern (A, I or B), with each pattern's range in the header over it. The
lipid subclass page lists each subclass's share of LDL or HDL in a grid of
two columns with no header.

OCR over the whole page reads such a grid poorly: the rules run into the
print, and the shading's dots hide the values. So the grid's rules are
found in the scan (labtracker.grid) and each cell is read on its own
(ocr.read_cells), in several passes. The cells of numbers are read as
holding only digits and signs. A reading the passes disagree on is taken
by vote among the readings that can be right (a number; a range whose
ends agree), and the row says what the other passes read. The column
headers are read from the page's own OCR, just above the grid.

The tests are known by name. OCR misreads this report's small print
("Ia+b (%)" for "IIIa+b (%)", "Insulin Quu/ml)"), so a name read close to
one the report prints is taken as that name, with its unit. A name not
close to one is kept as read, and the row says so. Every row still needs a person to
check it against the scan, as for any scanned report.
"""

import re
from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher

from labtracker import grid, ocr
from labtracker.parser import Report, Result, SkippedTable, build_result, read_value
from labtracker.ranges import parse_range
from labtracker.readers.scan import VALUE, _collected, _keep_date_strip, _range_checks

LAYOUT = "berkeley-heartlab-scan"

# What a column holds, by its header (letters only, lower case).
CATEGORIES = {  # a value printed under it falls in this category: its label and level
    "normal": ("Normal", "in"),
    "intermediate": ("Intermediate", "borderline"),
    "atrisk": ("At Risk", "out"),
    "abnormal": ("Abnormal", "out"),
    "patterna": ("Pattern A", None),  # LDL peak size: no pattern is in or out of range
    "patterni": ("Pattern I", None),
    "patternb": ("Pattern B", None),
}
COLUMNS = {
    "value": "value",
    "lastvisit": "previous",  # the previous report's value
    "alertvalue": "alert",  # the bound past which a value is at risk: ">=200", "<40"
    "referencerange": "range",
    "atpiiigoal": "goal",
    "bhlgoal": "goal",
}
HEADER = 34  # points: a grid's header is printed in this band above it
SAME_HEADER = 0.8  # how close OCR's reading of a header must be to the word
HEADER_LINE = 12  # points: a header of one line is printed level with either line of a header of two
# The grids this report prints: what each column after the name holds (a
# category, or a role of COLUMNS). A column whose header OCR can't read
# (the bold headers of two narrow columns run together: "NormalAbnormal")
# is known by its place, when the columns that are read fit the layout.
LAYOUTS = [
    ("normal", "intermediate", "atrisk", "previous", "alert", "goal", "range"),
    ("normal", "abnormal", "previous", "range"),
    ("value", "previous", "range"),
    ("patterna", "patterni", "patternb"),
]

# The tests this report prints, by name, with the unit printed after each.
TESTS = {
    "Total Cholesterol": "mg/dL",
    "LDL-C": "mg/dL",
    "HDL-C": "mg/dL",
    "Triglycerides": "mg/dL",
    "IIIa+b": "%",
    "LDL IIIa+b": "%",
    "LDL IVb": "%",
    "HDL2b": "%",
    "Apo B": "mg/dL",
    "Lp(a), Extended Range": "mg/dL",
    "Homocysteine": "µmol/L",
    "CRP (hs)": "mg/L",
    "Fibrinogen": "mg/dL",
    "Insulin": "µU/ml",
    "ALT": "U/L",
    "AST": "U/L",
    "Alkaline Phosphotase": "U/L",  # sic
    "Bilirubin; Total": "mg/dL",
    "Bilirubin; Direct": "mg/dL",
    "Total Protein": "g/dL",
    "Urea Nitrogen": "mg/dL",
    "Creatinine": "mg/dL",
    "Albumin": "g/dL",
    "Calcium": "mg/dL",
    "Phosphorus, inorganic": "mg/dL",
    "Sodium": "mmol/L",
    "Potassium": "mmol/L",
    "Chloride": "mmol/L",
    "Carbon Dioxide": "mmol/L",
    "Q-LDL IIIa+b": "mg/dL",
    "Q-LDL IVb": "mg/dL",
    "LDL Peak 1": "Å",
    "LDL Peak 2": "Å",
}
SAME_NAME = 0.75  # how close a name as read must be to one of TESTS, with its unit, to be taken as it
# The subclass grids with no header list these, in this order, each a share in %.
# Their roman numerals are this print's hardest for OCR ("LDL Ia" for
# LDL IIa), so a grid is known by its rows as a whole, and each row by its place.
SUBCLASSES = [
    ["LDL I", "LDL IIa", "LDL IIb", "LDL IIIa", "LDL IIIb", "LDL IVa", "LDL IVb"],
    ["HDL2b", "HDL2a", "HDL3a", "HDL3b", "HDL3c"],
]
SAME_SUBCLASSES = 0.7
# Section names, printed left of a grid or above its header.
SECTIONS = [
    "NCEP ATP III Lipid Tests",
    "Advanced Cardiovascular Risk Markers",
    "Other Chemistries",
    "Atherogenic Subclass Quantitation",
    "Lipid Subclass Detail",
]
SAME_SECTION = 0.7
LABEL_ROWS = 3  # a section's name, left of its grid, is printed beside its first rows
SECTION_LEFT = 60  # points: a name printed over a grid may start this far left of it
FOOTNOTE = re.compile(r"\*+$")  # "13.6 - 43.0*": the population the range is from


def detects(pages: list[ocr.OcrPage]) -> bool:
    """A grid header as this lab prints it: Normal, then Intermediate or Abnormal, then Reference.

    Its headers are of one line or two, so OCR may read them as two lines:
    the words are looked for level with "Normal", give or take a line.
    """
    for page in pages:
        for words in page.passes:
            for w in words:
                if _letters(w["text"]) != "normal":
                    continue
                level = (w["top"] + w["bottom"]) / 2
                rest = [_letters(x["text"]) for x in sorted(words, key=lambda x: x["x0"])
                        if x["x0"] > w["x1"] and abs((x["top"] + x["bottom"]) / 2 - level) <= HEADER_LINE]
                middle = next((i for i, t in enumerate(rest) if _close(t, "abnormal") or _close(t, "inter")), None)
                if middle is not None and any(_close(t, "reference") for t in rest[middle + 1:]):
                    return True
    return False


def read(pages: list[ocr.OcrPage], report: Report) -> None:
    report.layout = LAYOUT
    for page in pages:
        if report.collected is None and (found := _collected(page)):
            report.collected, label, word = found
            _keep_date_strip(page, report, label, word)
        _read_page(page, report)
    _drop_repeats(report)


@dataclass
class Column:
    header: str  # as read
    role: str | None  # "name", "category", or one of COLUMNS' values
    category: tuple[str, str | None] | None = None  # label and level
    range: str | None = None  # a category's range, printed in its header
    score: float = 0.0  # how close the header as read is to the one known


@dataclass
class Grid:
    table: grid.Table
    kind: str  # "graded" (categories), "plain" (one value column), "subclasses"
    columns: list[Column]
    section: str | None
    names: list[str] | None = None  # for subclasses: each row's name


def _read_page(page: ocr.OcrPage, report: Report) -> None:
    if page.image is None:
        return
    k = page.image.width / page.width  # pixels per point
    tables = [t for t in grid.tables(page.image) if max(len(r.columns) for r in t.rows) > 2]
    grids: list[Grid] = []
    for t in tables:
        columns = _columns(page, t, tables, k)
        roles = {c.role for c in columns}
        if "category" in roles:
            kind = "graded"
        elif "value" in roles:
            kind = "plain"
        elif roles == {"name", None} and len(columns) == 2:
            kind = "subclasses"
        else:
            if len(t.rows) > 1:  # a one-row grid of boxes is the page's header: name, ID, dates
                heading = _section(page, t, tables, k, None)
                report.skipped.append(SkippedTable(page.number, heading, " | ".join(c.header for c in columns[1:])))
            continue
        grids.append(Grid(t, kind, columns, None))
    if not grids:
        return
    # Every cell at once: the names (and the section names left of the
    # grids) as text, the rest as numbers.
    text_boxes, number_boxes = [], []
    for g in grids:
        text_boxes.append(_label_box(g.table))
        for row in g.table.rows:
            cells = row.cells()
            if len(cells) == len(g.columns):
                text_boxes.append(cells[0])
                number_boxes += [box for j, box in enumerate(cells) if _holds_number(g, j)]
    texts = _by_box(text_boxes, ocr.read_cells(page.image, [b for b in text_boxes if b]))
    numbers = _by_box(number_boxes, ocr.read_cells(page.image, number_boxes, numbers=True))
    for g in grids:
        g.section = _section(page, g.table, tables, k, _pick_section(texts.get(_label_box(g.table))))
        if g.kind == "subclasses":
            g.names = _subclasses(g.table, texts)
            if g.names is None:
                report.skipped.append(SkippedTable(page.number, g.section, "(no header)"))
                continue
        for i, row in enumerate(g.table.rows):
            if len(row.cells()) == len(g.columns):
                _read_row(page, g, i, row, texts, numbers, report, k)


def _holds_number(g: Grid, j: int) -> bool:
    """Whether column j may hold a value, a range or a bound, which are read as numbers.

    A column whose header wasn't read may hold the value, so it is read too.
    """
    return j > 0 and (g.columns[j].role in ("category", "value", "range", "alert", None))


def _by_box(boxes, reads) -> dict:
    """What each pass read in each box, keyed by the box: [pass] -> text or None."""
    boxes = [b for b in boxes if b]
    return {box: [ocr.text_of(r[i]) for r in reads] for i, box in enumerate(boxes)}


def _columns(page: ocr.OcrPage, t: grid.Table, tables: list[grid.Table], k: float) -> list[Column]:
    """What each column of the grid holds, from its header: the words printed over it."""
    rules = t.rows[0].columns
    bottom = t.top / k
    top = max([bottom - HEADER] + [o.bottom / k for o in tables
                                    if o.bottom < t.top and o.left < rules[-1].at and o.right > rules[0].at])
    columns = [Column("", "name")]
    for a, b in zip(rules[1:], rules[2:], strict=False):
        found = []
        for words in page.passes:
            inside = [w for w in words if a.at / k <= (w["x0"] + w["x1"]) / 2 <= b.at / k
                      and top <= (w["top"] + w["bottom"]) / 2 <= bottom]
            found.append(_column(" ".join(w["text"] for line in ocr.lines(inside) for w in line)))
        columns.append(max(found, key=lambda c: c.score))  # the pass that reads the header closest
    return _fill(columns)


def _fill(columns: list[Column]) -> list[Column]:
    """The columns, with those whose header wasn't read known by their place in one of LAYOUTS.

    Only when at least half the columns were read, and each is what the
    layout has in its place.
    """
    for layout in LAYOUTS:
        if len(layout) != len(columns) - 1:
            continue
        read = [(_holds(c), want) for c, want in zip(columns[1:], layout, strict=True) if c.role is not None]
        if 2 * len(read) >= len(layout) and all(got == want for got, want in read):
            return columns[:1] + [c if c.role is not None else _known(c.header, want)
                                  for c, want in zip(columns[1:], layout, strict=True)]
    return columns


def _holds(c: Column) -> str | None:
    """What a column holds, as LAYOUTS names it: its category's header, or its role."""
    return next((key for key, category in CATEGORIES.items() if category == c.category), c.role)


def _column(header: str) -> Column:
    """What a column holds, from its header as read: the known header read closest within it.

    Within, because the band over a grid can take in a word of the page
    above the header.
    """
    letters = _letters(header)
    best, score = None, SAME_HEADER
    for key in list(CATEGORIES) + list(COLUMNS):
        ratio = max((SequenceMatcher(None, letters[i:i + len(key)], key).ratio()
                     for i in range(max(len(letters) - len(key), 0) + 1)), default=0.0) if letters else 0.0
        # Between two read as closely ("Abnormal" holds "normal"), the longer.
        if ratio > score or (ratio == score and best is not None and len(key) > len(best)):
            best, score = key, ratio
    if best is None:
        return Column(header, None)
    return _known(header, COLUMNS.get(best, best), score)


def _known(header: str, holds: str, score: float = 0.0) -> Column:
    """A column known to hold a category (a key of CATEGORIES) or a role; a category's range is in its header."""
    if holds not in CATEGORIES:
        return Column(header, holds, score=score)
    m = re.search(r"\d+(\.\d+)?\s*-\s*\d+(\.\d+)?", header)
    return Column(header, "category", CATEGORIES[holds], re.sub(r"\s+", "", m[0]) if m else None, score)


def _label_box(t: grid.Table) -> tuple[int, int, int, int] | None:
    """Where a section's name is printed, left of the grid's first rows; None if there is no room."""
    right = round(t.left) - 4
    if right < 40:
        return None
    rows = t.rows[:LABEL_ROWS]
    return (2, round(rows[0].top.at) + 2, right, round(rows[-1].bottom.at) - 2)


def _pick_section(readings: list[str | None] | None) -> str | None:
    """The section whose name the passes read closest, if one is read close enough."""
    best, score = None, SAME_SECTION
    for text in readings or []:
        for name in SECTIONS:
            ratio = _similar(text or "", name)
            if ratio >= score:
                best, score = name, ratio
    return best


def _section(page, t: grid.Table, tables, k: float, beside: str | None) -> str | None:
    """The grid's section: its name printed beside it, or the nearest printed above it.

    Above, a name is looked for over the grid, back to the grid above it,
    and then as the page's own title.
    """
    if beside:
        return beside
    above = max([0.0] + [o.bottom / k for o in tables
                         if o.bottom < t.top and o.left < t.right and o.right > t.left])
    near, title = [], []
    for line in ocr.lines(page.words):
        middle = sorted((w["top"] + w["bottom"]) / 2 for w in line)[len(line) // 2]
        if not above < middle < t.top / k:
            continue
        over = [w for w in line if t.left / k - SECTION_LEFT <= (w["x0"] + w["x1"]) / 2 <= t.right / k]
        if name := _pick_section([" ".join(w["text"] for w in over)]):
            near.append((middle, name))
    if near:
        return max(near)[1]
    for line in ocr.lines(page.words):
        middle = sorted((w["top"] + w["bottom"]) / 2 for w in line)[len(line) // 2]
        if middle < t.top / k and (name := _pick_section([" ".join(w["text"] for w in line)])):
            title.append((middle, name))
    return min(title)[1] if title else None


def _subclasses(t: grid.Table, texts) -> list[str] | None:
    """The names of a subclass grid's rows, if its rows read as one of SUBCLASSES, in order."""
    read = [texts.get(row.cells()[0]) or [None] for row in t.rows]
    for names in SUBCLASSES:
        if len(names) != len(read):
            continue
        score = sum(max(_similar(r or "", f"{n} (%)") for r in readings) for n, readings in zip(names, read, strict=True))
        if score / len(names) >= SAME_SUBCLASSES:
            return names
    return None


def _read_row(page, g: Grid, i: int, row: grid.Row, texts, numbers, report: Report, k: float) -> None:
    cells = row.cells()
    checks: list[str] = []
    name: str | None
    unit: str | None
    if g.kind == "subclasses":
        assert g.names is not None
        name, unit = g.names[i], "%"
        readings = [t for t in texts.get(cells[0]) or [] if t]
        if readings and max(_similar(t, f"{name} (%)") for t in readings) < SAME_NAME:
            checks.append(f"OCR read the name as {readings[0]!r}")
    else:
        name, unit, read = _name(texts.get(cells[0]) or [])
        if name is None:
            return  # a blank row
        if read is not None:
            checks.append(f"the name isn't one this report prints; OCR read it as {read!r}")

    def printed(roles):
        return [j for j, c in enumerate(g.columns) if j and c.role in roles
                and any(t is not None for t in numbers.get(cells[j], []))]

    holders = printed(("category", "value", None) if g.kind == "subclasses" else ("category", "value"))
    if not holders and (holders := printed((None,))):
        # Printed under a header OCR couldn't read: the value is kept, but its category isn't known.
        checks.append("OCR couldn't read the header of the value's column")
    if not holders:
        return  # no value printed: LDL Peak 2, when there is one peak
    if len(holders) > 1:
        checks.append("something is printed in more than one of the value's columns")
    j = holders[0]
    value, others = _vote(numbers[cells[j]], lambda t: bool(VALUE.match(t)))
    if value is None:
        value = next((t.replace(" ", "") for t in numbers[cells[j]] if t), "")
        checks.append("the value isn't a number" if value else "OCR couldn't read the value; type it in from the PDF")
    elif others:
        checks.append("another OCR pass read the value as " + " or ".join(repr(o) for o in others))

    ref_text = None
    spans = [cells[0], cells[j]]
    if (r := _role_index(g, "range")) is not None:
        spans.append(cells[r])
        readings = [FOOTNOTE.sub("", t) if t else t for t in numbers.get(cells[r], [])]
        ref, others = _vote(readings, lambda t: parse_range(t).numeric and not _range_checks(t, None))
        if ref is None:  # no reading looks right: take the one most passes read, and say why it may be wrong
            ref, others = _vote(readings, lambda t: True)
            checks += (_range_checks(ref, None) or ["the range doesn't read as a range"]) if ref else []
        if others:
            checks.append("another OCR pass read the range as " + " or ".join(repr(o) for o in others))
        if ref:
            ref_text = f"{ref} {unit}" if unit else ref

    column = g.columns[j]
    alert = None
    if (a := _role_index(g, "alert")) is not None and cells[a] in numbers:
        alert, _ = _vote(numbers.get(cells[a], []), lambda t: bool(re.fullmatch(r"[<>]=?\d+(\.\d+)?", t)))
    flag = _flag(column, value, ref_text, alert)
    result = build_result(report, panel=g.section, test=name, value=value, ref_text=ref_text, unit=unit,
                          lab_flag=flag, page=page.number)
    if result is None:
        return
    result.source = "ocr"
    categories = [c.category for c in g.columns if c.category]
    if column.category and categories:
        result.zones = [{"label": label, "level": level,
                         "range": next(c.range for c in g.columns if c.category == (label, level))}
                        for label, level in categories]
        result.zone = column.category[0]
    result.check = "; ".join(dict.fromkeys(checks)) or None
    top, bottom = (row.top.at + row.top.half) / k, (row.bottom.at - row.bottom.half) / k
    runs = [(box[0] / k, box[2] / k) for box in spans]
    result.box = (runs[0][0], top, runs[-1][1], bottom)
    result.strip = ocr.strip(page, sorted(runs), top, bottom)


def _role_index(g: Grid, role: str) -> int | None:
    return next((j for j, c in enumerate(g.columns) if c.role == role), None)


def _name(readings: list[str | None]) -> tuple[str | None, str | None, str | None]:
    """The test named in a name cell, and its unit: a name of TESTS the passes read closest.

    Returns the name, its unit, and, when it isn't one of TESTS, what was
    read (the first pass's reading, its unit taken from the brackets at
    its end). (None, None, None) for a blank cell.
    """
    best, score = None, SAME_NAME
    for text in readings:
        for name, unit in TESTS.items():
            ratio = _similar(text or "", f"{name} ({unit})")
            if ratio >= score:
                best, score = name, ratio
    if best is not None:
        return best, TESTS[best], None
    read = next((t for t in readings if t), None)
    if read is None:
        return None, None, None
    m = re.match(r"^(.*\S)\s*\(([^()]*)\)$", read)
    if m and re.search(r"[/%]", m[2]):
        return m[1], m[2].replace(" ", ""), read
    return read, None, read


def _vote(readings: list[str | None], fits) -> tuple[str | None, list[str]]:
    """The reading most passes agree on, of those that fit, and the other readings.

    OCR drops a decimal point more often than it adds one, so between
    readings as common, the longer is taken.
    """
    texts = [t.replace(" ", "") for t in readings if t]
    good = [t for t in texts if fits(t)]
    if not good:
        return None, list(dict.fromkeys(texts))
    counts = Counter(good)
    best = max(counts, key=lambda t: (counts[t], len(t), -good.index(t)))
    return best, [t for t in dict.fromkeys(texts) if t != best]


def _flag(column: Column, value: str, ref_text: str | None, alert: str | None) -> str | None:
    """The lab's flag, from the category it printed the value in.

    At Risk or Abnormal is H or L: which side of the range the value is
    on, or else which way the alert value points (">=200", "<40"), or A if
    neither says.
    """
    if not column.category or column.category[1] != "out":
        return None
    num, cmp = read_value(value)
    ref = parse_range(ref_text) if ref_text else None
    if num is not None and ref is not None and (side := ref.flag(num, cmp)):
        return side
    if alert:
        return "H" if alert.startswith(">") else "L"
    return "A"


def _drop_repeats(report: Report) -> None:
    """Keep one of each result printed twice: the subclass page repeats some under its charts."""
    kept: list[Result] = []
    for r in report.results:
        if not any(_same_result(r, k) for k in kept):
            kept.append(r)
    report.results[:] = kept


def _same_result(a: Result, b: Result) -> bool:
    """The same reading: the same value and unit, under one name or one ending the other ("LDL IIIa+b", "IIIa+b")."""
    x, y = a.test.replace(" ", ""), b.test.replace(" ", "")
    return (a.value_num == b.value_num and a.unit == b.unit and a.value_num is not None
            and (x.endswith(y) or y.endswith(x)))


def _letters(text: str) -> str:
    return re.sub(r"[^a-z]", "", text.lower())


def _close(text: str, word: str) -> bool:
    return SequenceMatcher(None, text, word).ratio() >= SAME_HEADER


def _similar(a: str, b: str) -> float:
    """How alike two printed texts are, ignoring case and spacing."""
    return SequenceMatcher(None, re.sub(r"\s+", "", a.lower()), re.sub(r"\s+", "", b.lower())).ratio()
