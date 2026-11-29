"""Reader for scanned reports: pages that are pictures, read with OCR.

Older reports often come as a fax or a scan, with no text layer. Tesseract
reads the words (see labtracker.ocr), and this reader finds the results
table by its column header, then reads each row by which column its words
fall in. Two table layouts are known:

  Quest, older printouts:  Test Name | In Range | Out of Range | Reference Range | Lab
  LabCorp:                 TESTS | RESULT | FLAG | UNITS | REFERENCE INTERVAL | LAB

Every result read here is marked as read from a scan, so a person confirms
it against the PDF before it counts. When something suggests OCR misread a
row, the result says what (Result.check): the OCR passes saw different
text, the value isn't a number, or the value sits in the wrong column for
its range. Where the first pass's reading can't be right and another
pass's can (a value, a known test name, a range), the other is used, and
the check says what the first pass read.
"""

import re
from dataclasses import dataclass
from datetime import date, datetime
from difflib import SequenceMatcher

from PIL import Image

from labtracker import ocr
from labtracker.loinc import lookup
from labtracker.parser import Report, build_result, is_no_result, read_value
from labtracker.ranges import parse_range

LAYOUT = "scan"

# Column header words, in order, for each layout.
HEADERS = {
    "quest-scan": [
        ("name", ["test", "name"]),
        ("in", ["in", "range"]),
        ("out", ["out", "of", "range"]),
        ("ref", ["reference", "range"]),
        ("lab", ["lab"]),
    ],
    "labcorp-scan": [
        ("name", ["tests"]),
        ("value", ["result"]),
        ("flag", ["flag"]),
        ("unit", ["units"]),
        ("ref", ["reference", "interval"]),
        ("lab", ["lab"]),
    ],
}
VALUE_COLUMNS = ("in", "out", "value")
COLUMN_NAMES = {"in": "In Range", "out": "Out of Range"}
NAME_MARGIN = 8  # points: a value may start a little left of its header
TOP_LEVEL = 3  # points: a test this close to its panel heading's indent isn't in the panel

VALUE = re.compile(r"^(<|>|<=|>=)?\d+(\.\d+)?$")
# Words a result can be, rather than a number. Other words in the value
# column are prose running across the table (comments, addresses).
TEXT_RESULTS = {
    "NEGATIVE", "POSITIVE", "NONE", "SEEN", "NON-REACTIVE", "NONREACTIVE", "REACTIVE",
    "DETECTED", "NOT", "NORMAL", "ABNORMAL", "TRACE", "FEW", "RARE", "MANY", "MODERATE",
    "EQUIVOCAL", "INDETERMINATE", "CLEAR", "CLOUDY", "HAZY", "YELLOW", "AMBER", "STRAW",
}
FLAGS = {"H": "H", "L": "L", "HH": "HH", "LL": "LL", "A": "A",
         "HIGH": "H", "LOW": "L", "ABNORMAL": "A", "CRITICAL": "A"}
DATE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{2}|\d{4})$")

# Misreads seen in old printouts' fonts, fixed only inside test names.
NAME_FIXES = [
    (re.compile(r"\bA[il1]c\b"), "A1c"),
    (re.compile(r",\s*8$"), ", S"),  # LabCorp's "Alkaline Phosphatase, S" (serum)
]
MAX_NAME_WORDS = 6  # longer text in the name column is a comment
# A row's value stands well apart from its name; in a comment running across
# the table, words are a space apart wherever the column edge falls.
ROW_GAP = 15  # points
# The page footer ("Page 1 - Continued on Page 2", "FINAL REPORT Page 1 of 3",
# "Page 2 End of Report", with a fax's stray marks between): nothing below it
# on the page is a result. On older Quest printouts it starts with the
# patient's name, so a footer missed would save the name as a test.
FOOTER = re.compile(r"\bPage \d+\W{0,4}(-|of\b|End\b|Continued\b)", re.I)
# A panel heading that runs onto a second line ("COMPREHENSIVE METABOLIC" /
# "PANEL W/EGFR") has the next line straight under it: less than this gap,
# in points, between one line's bottom and the next one's top.
HEADING_GAP = 6
# Units as labs print them. An OCR'd unit close to one of these is taken as it.
SAME_UNIT = 0.75
UNITS = ["mg/dL", "g/dL", "mmol/L", "U/L", "IU/L", "ng/mL", "pg/mL", "uIU/mL", "mIU/L",
         "mg/L", "pg", "fL", "%", "x10E3/uL", "x10E6/uL", "mL/min/1.73", "Thousand/uL",
         "Million/uL", "cells/uL", "mcg/dL", "nmol/L", "umol/L"]
# Units Quest prints after a range, besides UNITS (matched ignoring case).
RANGE_UNITS = ["mL/min/1.73m2", "THOUS/MCL", "MILL/MCL", "CELLS/MCL", "% of total Hgb"]
# A range's last word as OCR reads it: a number, after a sign ("<OR=114", "125-200").
RANGE_NUMBER = re.compile(r"(?:[<>=]|OR)*\d[\d.,]*(?:-\d[\d.,]*)?", re.I)
# "(calc)" after a range, as a fax's OCR reads it: "(cale)", "fcalc)".
CALC = re.compile(r"[(f]?ca[l1i][ce]\)?", re.I)
# Slashed zeros and similar read as letters between digits in a range: "Q.1", "@.80".
ZERO = re.compile(r"(?<![A-Za-z])[OoQ@©](?=[.\d])")
# A row's strip (see _line_runs): words closer than this, in points, are
# shown as printed, as words in one column are; wider gaps are narrowed.
# The strip reaches this far above the top of the line's capitals, and
# this far below it (capitals, descenders, a little space), in cap heights.
STRIP_JOIN = 10
STRIP_ABOVE = 0.45
STRIP_BELOW = 1.5
# A word OCR read this many cap heights tall, or taller, takes in more than
# its line: the dashes under a table's header, run into the row under them.
TALL = 1.6


def detects(pdf) -> bool:
    return ocr.is_scanned(pdf)


@dataclass
class Column:
    key: str
    x0: float
    x1: float


@dataclass
class Table:
    layout: str
    columns: list[Column]
    bounds: dict[str, tuple[float, float]]
    name_limit: float  # a row's name starts left of this; text further right is a comment


def read(pdf, report: Report) -> None:
    from labtracker.readers import heartlab_scan  # it reads dates and ranges as this reader does

    pages = ocr.read_pdf(pdf)
    if heartlab_scan.detects(pages):
        heartlab_scan.read(pages, report)
    else:
        _read_pages(pages, report)


def _read_pages(pages: list[ocr.OcrPage], report: Report) -> None:
    table: Table | None = None
    state: dict = {"panel": None, "panel_x0": None, "heading": None}
    for page in pages:
        if report.collected is None and (found_date := _collected(page)):
            report.collected, label, word = found_date
            _keep_date_strip(page, report, label, word)
        found = _find_header(page)
        start = 0.0
        if found:
            table, start = found
            report.layout = table.layout
        if table is None:
            continue
        if not found and (below := _continued_start(page)) is not None:
            start = below  # the page header above it isn't part of the table
        _read_rows(page, table, start, report, state)
    if table is None:
        report.layout = LAYOUT


# The label of the collection date, and how closely OCR's reading of it
# must match: closer than a header's words, as other words of a page's
# header are close to it ("COMPLETE" is 0.71 of "collected").
COLLECTED = ("collected", "collection")
SAME_LABEL = 0.8


def _collected_label(text: str) -> bool:
    text = text.lower().strip(":*")
    return any(SequenceMatcher(None, text, label).ratio() >= SAME_LABEL for label in COLLECTED)


def _same_word(a: str, b: str) -> bool:
    a = a.lower().strip(":*")
    # OCR misreads a letter or two even in a header ("Gut of Range", "Nane").
    return a == b or SequenceMatcher(None, a, b).ratio() >= 0.65


def _match_header(line: list[ocr.Word], spec) -> list[Column] | None:
    """The header's columns, in order. The narrow last "Lab" column may be missed."""
    columns: list[Column] = []
    i = 0
    for key, words in spec:
        while i < len(line) and not _same_word(line[i]["text"], words[0]):
            i += 1
        run = line[i:i + len(words)]
        matched = len(run) == len(words) and all(
            _same_word(w["text"], t) for w, t in zip(run, words, strict=True)
        )
        if not matched and key == "lab" and len(columns) == len(spec) - 1:
            break
        if not matched:
            return None
        columns.append(Column(key, run[0]["x0"], run[-1]["x1"]))
        i += len(words)
    return columns


def _find_header(page: ocr.OcrPage) -> tuple[Table, float] | None:
    for words in page.passes:  # a header in a ruled box is sometimes missed by one pass
        for line in ocr.lines(words):
            for layout, spec in HEADERS.items():
                columns = _match_header(line, spec)
                if columns:
                    return _table(layout, columns), max(w["bottom"] for w in line)
    return None


def _continued_start(page: ocr.OcrPage) -> float | None:
    """Where the table starts on a later page headed only "Test Name ... Lab".

    Older Quest printouts repeat the page header, then only those two words
    of the table's header; the columns are the ones the first page set.
    """
    for line in ocr.lines(page.words):
        texts = [w["text"] for w in line]
        if len(texts) == 3 and all(_same_word(t, w) for t, w in zip(texts, ["test", "name", "lab"], strict=True)):
            return max(w["bottom"] for w in line)
    return None


def _table(layout: str, columns: list[Column], margin: float = NAME_MARGIN) -> Table:
    bounds: dict[str, tuple[float, float]] = {}
    for i, c in enumerate(columns):
        if i == 0:
            left = 0.0
        else:
            prev = columns[i - 1]
            left = c.x0 - margin if i == 1 else (prev.x1 + c.x0) / 2
        right = float("inf")
        if i + 1 < len(columns):
            nxt = columns[i + 1]
            right = nxt.x0 - margin if i == 0 else (c.x1 + nxt.x0) / 2
        bounds[c.key] = (left, right)
    name_limit = (columns[0].x0 + columns[1].x0) / 2
    return Table(layout, columns, bounds, name_limit)


def _cells(line: list[ocr.Word], table: Table) -> dict[str, list[ocr.Word]]:
    cells: dict[str, list[ocr.Word]] = {c.key: [] for c in table.columns}
    for w in line:
        # By where the word starts: a pen tick trailing a value ("64---~")
        # shouldn't push it into the next column.
        start = w["x0"] + 2
        for key, (left, right) in table.bounds.items():
            if left <= start < right:
                cells[key].append(w)
                break
    return cells


def _text(words: list[ocr.Word]) -> str:
    return " ".join(w["text"] for w in words)


def _read_rows(page: ocr.OcrPage, table: Table, start: float, report: Report, state) -> None:
    for line in ocr.lines(page.words):
        top = min(w["top"] for w in line)
        if top <= start:
            continue
        if FOOTER.search(_text(line)):
            break
        cells = _cells(line, table)
        # Pen marks and footnote stars before a name: "* C-REACTIVE PROTEIN".
        while cells["name"] and not re.search(r"[A-Za-z0-9]", cells["name"][0]["text"]):
            cells["name"].pop(0)
        name_words = cells["name"]
        # A cell with only marks in it (the dashes under a column's header) holds no value.
        value_key = next((k for k in VALUE_COLUMNS if k in cells and re.search(r"[0-9A-Za-z<>]", _text(cells[k]))),
                         None)
        others = [k for k in cells if k != "name" and cells[k]]
        if not name_words or name_words[0]["x0"] > table.name_limit:
            continue  # a comment, or text under the table
        name = _text(name_words)
        if len(name_words) > MAX_NAME_WORDS or re.fullmatch(r"\d{3,}", name_words[0]["text"]):
            continue  # a comment, or an address ("13112 Evening Creek Dr")
        if value_key is None and not cells.get("flag") and not any(
            re.search(r"\d", _text(cells[k])) for k in others if k != "lab"
        ):
            # A line with only a name, maybe with its lab code: a panel
            # heading, if a row follows it.
            if len(re.findall(r"[A-Za-z]", name)) >= 3:
                _heading(state, name, name_words)
            continue
        if value_key is not None and (words := _long_heading(line, cells, value_key)):
            _heading(state, _text(words), words)
            continue
        missed = False
        if value_key is None:
            # A result row (it has a range) whose value this pass didn't read,
            # often because of a pen circle round it. Never drop it quietly:
            # take another pass's reading, or leave it for the person to type.
            if not re.search(r"\d", _text(cells["ref"])) or cells.get("flag"):
                continue
            value_key, missed = _other_pass_value(page, table, line, cells)
        first_other = min((w for k in others for w in cells[k]), key=lambda w: w["x0"])
        if first_other["x0"] - name_words[-1]["x1"] < ROW_GAP:
            continue  # prose running across the columns
        raw_value = _text(cells[value_key])
        if value_key == "out":
            raw_value = re.sub(r"\s+(H|L|HH|LL|A)$", "", raw_value)  # "aaa H": the flag isn't prose
        known = lookup(_fix_name(name)) is not None
        if not missed and not _looks_like_a_row(raw_value, _text(cells["ref"]), known):
            continue  # prose running across the columns
        _add_row(page, table, line, cells, value_key, name, report, state, missed)


def _long_heading(line: list[ocr.Word], cells, value_key: str) -> list[ocr.Word] | None:
    """A panel heading long enough to run into the value columns ("... REGION XIII"), if the line is one.

    Its words are one run of capitals with no digits, and what falls in the
    value column doesn't read as a result.
    """
    words = [w for w in line if not any(w is x for x in cells.get("lab", []))]
    text = _text(words)
    if re.search(r"[\da-z]", text) or readable(_text(cells[value_key])):
        return None
    if any(b["x0"] - a["x1"] >= ROW_GAP for a, b in zip(words, words[1:], strict=False)):
        return None
    return words


def _heading(state, name: str, words: list[ocr.Word]) -> None:
    """Keep a heading line, joined to the one above when it runs on from it."""
    top, bottom = min(w["top"] for w in words), max(w["bottom"] for w in words)
    x0 = words[0]["x0"]
    prev = state["heading"]
    if prev is not None and top - prev[2] < HEADING_GAP and x0 >= prev[1] - TOP_LEVEL:
        state["heading"] = (f"{prev[0]} {name}", prev[1], bottom)
    else:
        state["heading"] = (name, x0, bottom)


def _line_box(line: list[ocr.Word]) -> tuple[float, float]:
    """The band of the page a line's row is printed in, to read the other passes in.

    From its words' middle top to their middle bottom, with a little to
    spare: a word that reaches into the next row, with a speck or a pen
    mark, doesn't take that row's words in.
    """
    tops = sorted(w["top"] for w in line)
    bottoms = sorted(w["bottom"] for w in line)
    return tops[len(tops) // 2] - 2, bottoms[len(bottoms) // 2] + 2


def _other_passes(page, table, line, key: str, source: int = 0) -> list[str]:
    """What the other OCR passes read in one column of this line, which the pass source read."""
    return [text for n, text in enumerate(_every_pass(page, table, line, key)) if n != source]


def _every_pass(page, table, line, key: str) -> list[str]:
    """What each OCR pass read in one column of this line, in pass order."""
    top, bottom = _line_box(line)
    x0, x1 = table.bounds[key]
    return [ocr.cell_text(words, x0, x1, top, bottom) for words in page.passes]


def _other_pass_value(page, table, line, cells) -> tuple[str, bool]:
    """Fill the value cell from another OCR pass. Returns the cell's key, and True."""
    top, bottom = _line_box(line)
    keys = [k for k in VALUE_COLUMNS if k in table.bounds]
    for words in page.passes[1:]:
        for key in keys:
            x0, x1 = table.bounds[key]
            text = ocr.cell_text(words, x0, x1, top, bottom)
            if re.search(r"\d", text):
                cells[key] = [{"text": t, "conf": 0.0, "x0": x0, "x1": x0} for t in text.split()]
                return key, True
    return keys[0], True


def readable(value: str) -> bool:
    """A value that reads as a result: a number, maybe with < or >, or a known word."""
    words = value.split()
    return bool(VALUE.match(value)) or (bool(words) and all(t.upper() in TEXT_RESULTS for t in words))


def _looks_like_a_row(value: str, ref: str, known: bool) -> bool:
    """A result, or a value OCR mangled on a row that has a range; not prose."""
    if is_no_result(value):
        return True  # NOT APPLICABLE: kept as a note
    if len(value) > 12:
        return False
    tokens = [t for t in value.split() if re.search(r"[0-9A-Za-z<>]", t)]
    if any(re.search(r"\d", t) for t in tokens) or tokens[:1] in (["<"], [">"]):
        return True
    if tokens and all(t.upper() in TEXT_RESULTS for t in tokens):
        return True  # NEGATIVE, NONE SEEN
    # A short mangled value ("a?") on a known test's row, which has a range.
    return len(tokens) == 1 and len(value) <= 3 and bool(re.search(r"\d", ref)) and known


def _fix_name(name: str) -> str:
    for pattern, fix in NAME_FIXES:
        name = pattern.sub(fix, name)
    return name


def _num(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None


def _clean_ref(text: str) -> str | None:
    text = ZERO.sub("0", text)
    text = re.sub(r"(?<!\S)©(?!\S)", "0", text)  # a lone zero read as "©"
    text = re.sub(r"[^0-9A-Za-z<>=.%/()\- ]", "", text)
    text = re.sub(r"(?<!\S)[OoQ@]{1,2}(?!\S)", "0", text)  # a lone zero read as "Oo"
    text = re.sub(r"(\d)\s*[-~]+\s*(\d)", r"\1-\2", text)
    text = re.sub(r"(\d)\s+\d%(?=\s|$)", r"\1 %", text)  # "38.5-50.0 4%": a "%" read as "4%"
    text = re.sub(r"(\d)\s+\.(\d)", r"\1.\2", text)  # "27 .0-33.0": a gap before the point
    # "4 13 %": the dash of a range lost between two numbers.
    m = re.match(r"^(\d[\d.]*)\s+(\d[\d.]*)(?=\s|$)", text.strip())
    low, high = (_num(m[1]), _num(m[2])) if m else (None, None)
    if m and low is not None and high is not None and low < high:
        text = f"{m[1]}-{m[2]}{text.strip()[m.end():]}"
    return " ".join(text.split()) or None


def _range_checks(ref_text: str | None, unit: str | None) -> list[str]:
    """Why a range read from a scan can't be what was printed, if it can't.

    Labs print a range as low-high, or as a bound with < or >, or as words.
    A bare number means OCR lost the sign ("<0.80" read as "0.80"), which
    turns an in-range value into a flagged one. The two ends of a printed
    range carry the same decimals, so "4.90-10.5" has a misread digit.
    """
    if not ref_text or not re.search(r"\d", ref_text):
        return []
    rng = parse_range(ref_text)
    if not rng.numeric:
        rest = ref_text.removesuffix(unit).strip() if unit else ref_text
        if re.fullmatch(r"\d+(\.\d+)?(\s+[^\d\s]+)*", rest):
            return ["the range is a single number with no < or >, so a sign may be missing"]
        return ["the range doesn't read as a range"]
    m = re.match(r"^(\d+(?:\.(\d+))?)\s*-\s*(\d+(?:\.(\d+))?)", ref_text)
    if m and len(m[2] or "") != len(m[4] or ""):
        return ["the two ends of the range have different decimals, so a digit may be misread"]
    if m and float(m[1]) > float(m[3]):
        return ["the low end of the range is above the high end, so a digit may be misread"]
    return []


def _mend_unit(ref_text: str) -> tuple[str, str | None]:
    """A range with the unit after it taken as the known unit OCR's reading is close to.

    Returns the range, and the unit as read when it is too far from any
    known unit to be taken as one. A "(calc)" after the unit is mended too.
    OCR loses or swaps a letter ("mg/d", "g/d."), but a unit read with
    another first letter isn't taken as one: "ng/dl." is as close to g/dL
    as to mg/dL, a thousand times apart.
    """
    words = ref_text.split()
    calc = None
    if words and CALC.fullmatch(words[-1]):
        calc = "(CALC)" if words.pop().isupper() else "(calc)"
    last = max((i for i, w in enumerate(words) if RANGE_NUMBER.fullmatch(w)), default=None)
    unknown = None
    if last is not None and last + 1 < len(words):
        read = " ".join(words[last + 1:])
        # A unit of words with its first read as a digit, as in "4 of total Hgb", is left
        # for _range_from_other_passes, which takes the "%" from a pass that read it.
        if not any(" " in u and u.casefold().endswith(read.casefold()) for u in RANGE_UNITS):
            known = _closest_unit(read, [u for u in UNITS + RANGE_UNITS if u[0].casefold() == read[0].casefold()])
            if known is None:
                unknown = read
            elif known.casefold() != read.casefold() and " " not in known:
                words[last + 1:] = [known.upper() if read.upper() == read else known]
    return " ".join(words + ([calc] if calc else [])), unknown


def _closest_unit(text: str, units: list[str]) -> str | None:
    if not units:
        return None
    best = max(units, key=lambda u: SequenceMatcher(None, text.casefold(), u.casefold()).ratio())
    return best if SequenceMatcher(None, text.casefold(), best.casefold()).ratio() >= SAME_UNIT else None


def _unit(text: str) -> str | None:
    text = text.strip()
    if not text:
        return None
    return _closest_unit(text, UNITS) or text


def _panel(state, x0: float) -> str | None:
    """The panel a row starting at x0 is in: the heading above it, if the row is indented under it."""
    if state["heading"] is not None:
        heading, heading_x0, _ = state["heading"]
        if x0 > heading_x0 + TOP_LEVEL:
            state["panel"], state["panel_x0"] = heading, heading_x0
        state["heading"] = None
    if state["panel_x0"] is not None and x0 <= state["panel_x0"] + TOP_LEVEL:
        state["panel"] = state["panel_x0"] = None  # a test of its own, like HEMOGLOBIN A1c
    return state["panel"]


def _add_row(page, table, line, cells, value_key, name, report, state, missed=False) -> None:
    _panel(state, cells["name"][0]["x0"])
    test = _fix_name(name)

    checks: list[str] = []
    if lookup(test, state["panel"]) is None and (known := _known_name(page, table, line, state["panel"])):
        checks.append(f"the first OCR pass read the name as {test!r}")
        test = known
    if missed and cells[value_key]:
        checks.append("only one of the OCR passes read a value here")
    elif missed:
        checks.append("OCR couldn't read the value; type it in from the PDF")
    value, flag = _value_and_flag(cells, value_key, checks)
    if not missed and value and not readable(value) and not is_no_result(value):
        if number := _number_from_other_passes(page, table, line, value_key, value):
            checks.append(f"the first OCR pass read the value as {value!r}")
            value = number
    if "flag" in cells:
        flag = _flag(_text(cells["flag"]), checks)
    unit = _unit(_text(cells["unit"])) if cells.get("unit") else None
    ref_words = cells["ref"]
    if "lab" not in cells and ref_words and re.fullmatch(r"[A-Z0-9Ool]{2}", ref_words[-1]["text"]):
        ref_words = ref_words[:-1]  # the lab code, when the header's "Lab" wasn't read
    read_ref = ref_text = _clean_ref(_text(ref_words))
    if ref_text:
        ref_text, unknown_unit = _mend_unit(ref_text)
        if unknown_unit:
            checks.append(f"OCR read the unit as {unknown_unit!r}, which isn't a unit these reports print")
    if unit and ref_text:
        ref_text, read_ref = f"{ref_text} {unit}", f"{read_ref} {unit}"

    range_checks = _range_checks(ref_text, unit)
    if range_checks and (other := _range_from_other_passes(page, table, line, cells, unit, ref_text,
                                                           value, value_key)):
        checks.append(f"the first OCR pass read the range as {read_ref!r}")
        ref_text, range_checks = other, []
    checks += range_checks
    if not missed and (taken := _value_from_other_passes(page, line, cells, value_key, value, ref_text)):
        other_value, why = taken
        checks.append(f"the first OCR pass read the value as {value!r}{why}")
        value = other_value
    if not missed:
        _compare_passes(page, table, line, value_key, value, ref_text, checks)
        if any(w["conf"] < 50 for w in cells[value_key]):
            checks.append("OCR was unsure of the value")
    result = build_result(
        report, panel=state["panel"] or test, test=test, value=value,
        ref_text=ref_text, unit=unit, lab_flag=flag, page=page.number,
    )
    if result is None:
        return
    result.source = "ocr"
    if _fits_column(value, ref_text, value_key) is False:
        checks.append(f"printed under {COLUMN_NAMES[value_key]}, which doesn't match the range")
    if value and not readable(value):
        checks.insert(0, "the value isn't a number or a known word")
    result.check = "; ".join(dict.fromkeys(checks)) or None
    runs, top, bottom = _line_runs(page, table, cells, value_key, missed)
    result.box = (runs[0][0], top, runs[-1][1], bottom)
    result.strip = ocr.strip(page, runs, top, bottom)


def _known_name(page, table, line, panel: str | None) -> str | None:
    """A test name another OCR pass read on this line, when it is a known test.

    Only a name read from the page is taken: an unknown name no pass reads
    as a known test stays as the first pass read it.
    """
    for text in _other_passes(page, table, line, "name"):
        words = text.split()
        while words and not re.search(r"[A-Za-z0-9]", words[0]):
            words.pop(0)
        name = _fix_name(" ".join(words))
        if name and lookup(name, panel) is not None:
            return name
    return None


def _number_from_other_passes(page, table, line, value_key: str, value: str) -> str | None:
    """A number another OCR pass read where the first read something else.

    Taken only when it has as many characters as the first pass's reading:
    in these monospace printouts OCR swaps one glyph for another ("97" read
    as "oF"), and a reading that lost or gained one ("222" read as "22") is
    no better than none.
    """
    for text in _other_passes(page, table, line, value_key):
        text = " ".join(re.sub(r"^[^0-9A-Za-z<>]+|[^0-9A-Za-z%]+$", "", t) for t in text.split())
        if value_key == "out":
            text = re.sub(r"\s+(H|L|HH|LL|A)$", "", text)
        if VALUE.match(text) and len(text) == len(value.replace(" ", "")):
            return text
    return None


def _fits_column(value: str, ref_text: str | None, value_key: str) -> bool | None:
    """Whether a value printed under In Range or Out of Range is where its range puts it.

    None when that can't be told: no such column, no range, or no number.
    """
    if value_key not in COLUMN_NAMES or not ref_text:
        return None
    ref = parse_range(ref_text)
    num, cmp = read_value(value)
    if ref is None or num is None:
        return None
    return (ref.flag(num, cmp) is not None) == (value_key == "out")


def _value_from_other_passes(page, line, cells, value_key: str, value: str,
                             ref_text: str | None) -> tuple[str, str] | None:
    """A number other OCR passes read for the value, where it is likelier the printed one.

    Returns it, and why it was taken. Each pass's reading is the word over
    the first pass's value, so a mark read beside it doesn't count, and it
    must have as many characters (see _number_from_other_passes). It is
    taken when the first pass's reading doesn't fit its column (a platelet
    count of 475 under In Range for 140-400) and it does, or when every
    other pass read it; never when it doesn't fit its column.
    """
    if not VALUE.match(value) or len(page.passes) < 2:
        return None
    over = _words_over(page, line, cells[value_key], value)
    readings = [t for t in over if t != value and VALUE.match(t) and len(t) == len(value)
                and _fits_column(t, ref_text, value_key) is not False]
    if not readings:
        return None
    if _fits_column(value, ref_text, value_key) is False:
        fitting = [t for t in readings if _fits_column(t, ref_text, value_key)]
        if fitting and len(set(fitting)) == 1:
            return fitting[0], f", which doesn't fit its {COLUMN_NAMES[value_key]} column"
    if len(page.passes) > 2 and len(readings) == len(page.passes) - 1 and len(set(readings)) == 1:
        return readings[0], f"; the other passes read {readings[0]!r}"
    return None


def _words_over(page, line, value_words: list[ocr.Word], value: str) -> list[str]:
    """What each other OCR pass read over the first pass's value, when it is one word.

    Of each pass's words over it, the one that starts nearest where it
    starts: a pass can read the value with what follows as one wider word
    ("1672," over the "H"), and another the marks after it as words.
    """
    words = [w for w in value_words if re.sub(r"^[^0-9A-Za-z<>]+|[^0-9A-Za-z%]+$", "", w["text"]) == value]
    if len(words) != 1 or words[0]["x1"] <= words[0]["x0"]:
        return []
    x0, x1 = words[0]["x0"], words[0]["x1"]
    top, bottom = _line_box(line)
    read = []
    for other in page.passes[1:]:
        over = [(abs(w["x0"] - x0), w["text"]) for w in other
                if w["x0"] < x1 and w["x1"] > x0 and top <= (w["top"] + w["bottom"]) / 2 <= bottom]
        if over:
            read.append(re.sub(r"^[^0-9A-Za-z<>]+|[^0-9A-Za-z%]+$", "", min(over)[1]))
    return read


def _range_from_other_passes(page, table, line, cells, unit: str | None, first: str | None,
                             value: str = "", value_key: str = "") -> str | None:
    """A range another OCR pass read cleanly, where the first pass's can't be right.

    Another pass misreads too, so its reading is taken only when it is
    likely the printed one: the same digits as the first pass's with a sign
    or a space the first lost ("<200" read as "200"); the first pass's with
    one symbol different, not one digit for another (a "% of total Hgb"
    whose "%" the first read as "4"); what both other passes read; or one
    the value fits in its column where it doesn't fit the first pass's
    (49 under In Range, for "20-125" read as "420-125").
    """
    readings = []
    for text in _other_passes(page, table, line, "ref"):
        if "lab" not in cells:
            text = re.sub(r"\s+[A-Z0-9Ool]{2}$", "", text.strip())
        ref = _clean_ref(text)
        if ref:
            ref = _mend_unit(ref)[0]
        if ref and unit:
            ref = f"{ref} {unit}"
        if ref and not _range_checks(ref, unit):
            readings.append(ref)
    for ref in readings:
        if first is not None and (_digits(ref) == _digits(first) or _one_symbol(ref, first)):
            return ref
        if len(page.passes) > 2 and readings.count(ref) == len(page.passes) - 1:
            return ref
    if _fits_column(value, first, value_key) is False:
        fitting = [ref for ref in readings if _fits_column(value, ref, value_key)]
        if fitting and len(set(fitting)) == 1:
            return fitting[0]
    return None


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def _one_symbol(a: str, b: str) -> bool:
    """The same text but for one character, which isn't a digit on both sides."""
    if len(a) != len(b):
        return False
    diff = [(x, y) for x, y in zip(a, b, strict=True) if x != y]
    return len(diff) == 1 and not (diff[0][0].isdigit() and diff[0][1].isdigit())


def _line_runs(page, table, cells, value_key, missed) -> tuple[list[tuple[float, float]], float, float]:
    """The parts of a row's printed line to show in its strip, and the line's top and bottom.

    The line from its name to its range, with the wide gaps between columns
    taken out; the lab code is left out. A value OCR missed is shown from
    its whole column, so the person sees what is printed there.
    """
    spans = []
    for column in table.columns:
        if column.key == "lab":
            continue
        if column.key == value_key and missed:
            left, right = table.bounds[column.key]
            spans.append((max(left, 0.0), min(right, page.width)))
        else:
            spans += [(w["x0"], w["x1"]) for w in cells.get(column.key, [])]
    # Cut to the same height on every row, from the top of the name's
    # letters: a pen mark round the value can reach the next line.
    top, bottom = _band(page, cells["name"])
    return _joined(spans), top, bottom


def _joined(spans: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Spans of a line, left to right, with those less than STRIP_JOIN apart made one."""
    spans = sorted(spans)
    runs = [spans[0]]
    for x0, x1 in spans[1:]:
        if x0 - runs[-1][1] < STRIP_JOIN:
            runs[-1] = (runs[-1][0], max(runs[-1][1], x1))
        else:
            runs.append((x0, x1))
    return runs


def _band(page: ocr.OcrPage, words: list[ocr.Word]) -> tuple[float, float]:
    """The top and bottom of a strip, from the words on its line.

    Where OCR read the words TALL, they hold more than the line, and the
    top of the line's print is found in the scan instead.
    """
    text_top = sorted(w["top"] for w in words)[len(words) // 2]
    cap = page.cap_height
    height = sorted(w["bottom"] - w["top"] for w in words)[len(words) // 2]
    if height >= TALL * cap and (found := _print_top(page, words)) is not None:
        text_top = found
    return max(text_top - STRIP_ABOVE * cap, 0.0), min(text_top + STRIP_BELOW * cap, page.height)


def _print_top(page: ocr.OcrPage, words: list[ocr.Word]) -> float | None:
    """The top of the tallest run of print within the words' box: the line, not dashes over it."""
    if page.image is None:
        return None
    kx, ky = page.image.width / page.width, page.image.height / page.height
    box = (round(min(w["x0"] for w in words) * kx), round(min(w["top"] for w in words) * ky),
           round(max(w["x1"] for w in words) * kx), round(max(w["bottom"] for w in words) * ky))
    ink = page.image.crop(box).convert("L").point(lambda v: 255 if v < 128 else 0)
    rows = ink.resize((1, ink.height), Image.Resampling.BOX).tobytes()  # any ink on each row
    runs: list[tuple[int, int]] = []
    for y, v in enumerate(rows):
        if v and runs and runs[-1][1] == y:
            runs[-1] = (runs[-1][0], y + 1)
        elif v:
            runs.append((y, y + 1))
    if not runs:
        return None
    start, _ = max(runs, key=lambda r: r[1] - r[0])
    return (box[1] + start) / ky


def _keep_date_strip(page: ocr.OcrPage, report: Report, label: ocr.Word, word: ocr.Word) -> None:
    """Keep where the collection date is printed, and a strip of it, to check it like a value.

    The label goes in the strip when the date is beside it; under it, the date alone.
    """
    words = [word]
    if abs(label["top"] - word["top"]) < page.cap_height / 2:
        words = [label, word]
    runs = _joined([(w["x0"], w["x1"]) for w in words])
    top, bottom = _band(page, [word])
    report.collected_at = (page.number, (runs[0][0], top, runs[-1][1], bottom))
    report.collected_strip = ocr.strip(page, runs, top, bottom)


def _value_and_flag(cells, value_key: str, checks: list[str]) -> tuple[str, str | None]:
    words = [w["text"] for w in cells[value_key]]
    flag = None
    if value_key == "out" and len(words) > 1 and words[-1].upper() in FLAGS:
        flag = FLAGS[words.pop().upper()]
    elif value_key == "out":
        flag = "out"
    # Pen marks around a value (circles, ticks) come out as stray symbols
    # or short letter runs; a circled number is the one token with digits.
    kept = [t for t in words if re.search(r"[0-9A-Za-z<>]", t)]
    numeric = [t for t in kept if re.search(r"\d", t)]
    if len(numeric) == 1 and len(kept) > 1 and kept[0] not in ("<", ">", "<=", ">="):
        kept = numeric
    cleaned = [re.sub(r"^[^0-9A-Za-z<>]+|[^0-9A-Za-z%]+$", "", t) for t in kept]
    if cleaned != words:
        checks.append("marks on the page around the value")
    value = " ".join(t for t in cleaned if t)
    if read_value(value)[0] is None and re.fullmatch(r"[<>]?\s?[\d.,]+", value):
        checks.append("the value isn't a number")
    return value, flag


def _flag(text: str, checks: list[str]) -> str | None:
    words = [t.upper().strip("()_/\\|°'\"") for t in text.split()]
    found = [FLAGS[t] for t in words if t in FLAGS]
    if len(found) != len(words):
        checks.append("marks on the page beside the flag")
    return found[0] if found else None


def _compare_passes(page, table, line, value_key, value, ref_text, checks) -> None:
    top, bottom = _line_box(line)
    v0, v1 = table.bounds[value_key]
    r0, r1 = table.bounds["ref"]
    for words in page.passes[1:]:
        other = ocr.cell_text(words, v0, v1, top, bottom)
        other = " ".join(re.sub(r"^[^0-9A-Za-z<>]+|[^0-9A-Za-z%]+$", "", t) for t in other.split())
        if value_key == "out":
            other = re.sub(r"\s+(H|L|HH|LL|A)$", "", other)
        if other and not ocr.same_text(other, value):
            checks.append(f"another OCR pass read the value as {other!r}")
        read_ref = _clean_ref(ocr.cell_text(words, r0, r1, top, bottom)) or ""
        # Compared with its unit mended, so a unit read a little differently is no news.
        other_ref = _mend_unit(read_ref)[0]
        if ref_text and other_ref and not ref_text.replace(" ", "").startswith(other_ref.replace(" ", "")):
            checks.append(f"another OCR pass read the range as {read_ref!r}")


def _number(value: str) -> tuple[float, str | None]:
    num, cmp = read_value(value)
    assert num is not None
    return num, cmp


def _parse_date(text: str) -> date | None:
    text = re.sub(r"[@Ø]", "0", text)  # a slashed zero, as OCR reads it
    m = DATE.match(text)
    if not m:
        return None
    fmt = "%m/%d/%Y" if len(m[3]) == 4 else "%m/%d/%y"
    try:
        return datetime.strptime(text, fmt).date()
    except ValueError:
        return None


def _collected(page: ocr.OcrPage) -> tuple[date, ocr.Word, ocr.Word] | None:
    """The collection date: beside the word "Collected", or under it in a ruled box.

    The date most passes read; between dates read as often, the first
    pass's. Returns the date, the "Collected" word and the date's word.
    """
    found = [d for words in page.passes if (d := _collected_in(words))]
    if not found:
        return None
    dates = [d for d, _, _ in found]
    return max(found, key=lambda f: (dates.count(f[0]), -dates.index(f[0])))


def _collected_in(words: list[ocr.Word]) -> tuple[date, ocr.Word, ocr.Word] | None:
    """The collection date as one pass read it."""
    for w in words:
        if not _collected_label(w["text"]):
            continue
        mid = (w["top"] + w["bottom"]) / 2
        same_line = sorted(
            (x for x in words if x["x0"] > w["x1"] and abs((x["top"] + x["bottom"]) / 2 - mid) < 4),
            key=lambda x: x["x0"],
        )
        for x in same_line[:2]:
            if d := _parse_date(x["text"]):
                return d, w, x
        below = sorted(
            (x for x in words if 0 < x["top"] - w["bottom"] < 25 and x["x0"] < w["x1"] + 10
             and x["x1"] > w["x0"] - 80),
            key=lambda x: (x["top"], x["x0"]),
        )
        for x in below:
            if d := _parse_date(x["text"]):
                return d, w, x
    return None
