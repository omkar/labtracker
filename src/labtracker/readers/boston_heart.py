"""Boston Heart Diagnostics report.

Results are listed under a "Test Name" header whose columns are risk tiers
rather than one range:

    Test Name    Optimal  Borderline  Increased Risk  Footnotes Previous Results
    Total Cholesterol            243                     9
                 <200     200-240     >240 mg/dL

The value sits in the column of its tier, and that tier's range is printed
in bold. Some sections use "Low Normal High", and fatty acids "Low Mid
High" (thirds of the lab's population, so no tier there is out of range).
Pages can hold two such tables side by side, and a header can start a new
table partway down a page.

Each result keeps every tier as a zone (label, level, range text), the zone
the value is in, and, as ref_range, the Optimal or Normal zone.

The Cholesterol Balance table is drawn differently. Each marker has a bar
in three parts, split at two printed numbers, with the part its value is in
filled (green, yellow or red), and two values beside it:

    Normalized Value (µmol x 100/mmol of Total Cholesterol)
    Absolute Value (mg/L)                         Normalized  Absolute
    Lathosterol   [      |      |██████]             199        4.8
                         85     125

The normalized value is the one the bar grades. Its zones are the bar's
three parts, with the two printed numbers as their ends and the report's
own words for the colors (Optimal, Borderline, High); the zone it is in
is the filled part, not worked out from the value. The absolute value is
a result of its own, named with its column ("Lathosterol, Absolute
Value"), with no range. The score under the markers has no range either:
the numbers under its scale only mark the scale.

Pages 5-6 repeat the values in a plain summary table; that table has no
ranges and is not read. Any other table with two values per test is
reported as skipped.
"""

import re
from datetime import date, datetime
from typing import Any

from labtracker.parser import Report, SkippedTable, build_result
from labtracker.ranges import parse_range
from labtracker.readers.pdfwords import is_bold, lines

LAYOUT = "boston-heart"

TIERS = {
    # tier label: level of a value in it
    "Optimal": "in", "Borderline": "borderline", "Increased": "out",
    "Low": "out", "Normal": "in", "High": "out",
    "Mid": None,  # with "Mid", Low/Mid/High are population thirds: no level
}
VALUE_SIZE = 9.6  # values and test names are printed larger than ranges
HEADING_SIZE = 11
NEAR = 9  # points; a wrapped name line this close belongs to the value line
RANGE_BELOW = 45  # points; range lines are within this distance under their row
SUPERSCRIPTS = str.maketrans("", "", "¹²³⁴⁵⁶⁷⁸⁹⁰")
# The Cholesterol Balance table: the parts of a marker's bar, low to high,
# and how far under a marker's line, in points, the numbers at its splits are.
BAR_PARTS = ("Optimal", "Borderline", "High")
SPLITS_BELOW = 12
NUMBER = re.compile(r"[<>]?\d[\d.,]*")


def detects(pdf) -> bool:
    """A "Test Name" header with risk tiers for columns."""
    for line in lines(pdf.pages[0]):
        words = [w["text"] for w in line]
        for i in range(len(words) - 4):
            if words[i : i + 5] == ["Test", "Name", "Optimal", "Borderline", "Increased"]:
                return True
    return False


def read(pdf, report: Report) -> None:
    report.collected = _collected(pdf.pages[0].extract_text() or "")
    panels: dict[str, dict[str, Any]] = {}  # the section heading in force on each side of the page
    for number, page in enumerate(pdf.pages, start=1):
        _read_page(page, number, report, panels)
    # Some tests are printed in two sections (glucose): keep the first.
    seen, kept = set(), []
    for r in report.results:
        if (r.test, r.value) not in seen:
            seen.add((r.test, r.value))
            kept.append(r)
    report.results[:] = kept


def _collected(text: str) -> date | None:
    m = re.search(r"Collection Date & Time:\s*(\d{2})\.(\d{2})\.(\d{4})", text)
    return datetime(int(m[3]), int(m[1]), int(m[2])).date() if m else None


class Table:
    """One "Test Name" table: its tiers and the rows read under it."""

    def __init__(self, words, x_end):
        self.x0 = words[0]["x0"]
        self.x_end = x_end
        labels = [w for w in words if w["text"] in TIERS]
        self.tiers = [(w["text"], (w["x0"] + w["x1"]) / 2) for w in labels]
        self.neutral = any(t == "Mid" for t, _ in self.tiers)
        footnotes = next((w["x0"] for w in words if w["text"].startswith("Footnotes")), x_end)
        last = max(w["x1"] for w in words if w["text"] in TIERS or w["text"] == "Risk")
        self.name_right = labels[0]["x0"] - 4 if labels else self.x0
        self.tier_end = min(footnotes - 2, last + 5)
        self.row = None
        self.names: list[tuple[float, str]] = []  # bold name lines not yet used
        self.skipped_rows = 0
        # In the Cholesterol Balance table: its two units, and the marker being read.
        self.balance: dict[str, str | None] | None = None
        self.marker: dict[str, Any] | None = None
        self.bars: list[dict] = []  # the page's filled, colored boxes

    def tier_of(self, x: float) -> str:
        return min(self.tiers, key=lambda t: abs(t[1] - x))[0]


def _read_page(page, number: int, report: Report, panels: dict) -> None:
    tables: list[Table] = []
    bars = [r for r in page.rects if r.get("fill") and _colored(r.get("non_stroking_color"))]

    def panel_for(t: Table) -> dict:
        return panels.setdefault("right" if t.x0 > page.width / 2 else "left", {"name": None})

    for line in lines(page):
        starts = [i for i, w in enumerate(line) if w["text"] == "Test" and i + 1 < len(line)
                  and line[i + 1]["text"] == "Name" and is_bold(w)]
        if starts and any(w["text"] in TIERS for w in line):
            for k, i in enumerate(starts):
                end = starts[k + 1] if k + 1 < len(starts) else len(line)
                x_end = line[end]["x0"] - 5 if end < len(line) else page.width
                new = Table(line[i:end], x_end)
                new.bars = bars
                for old in [t for t in tables if abs(t.x0 - new.x0) < 15]:
                    _finish(old, report, panel_for(old), number)
                    tables.remove(old)
                tables.append(new)
            tables.sort(key=lambda t: t.x0)
            for a, b in zip(tables, tables[1:], strict=False):
                a.x_end = b.x0 - 5
            continue
        if text_of(line).startswith("Test Name"):
            # A header with dates, not tiers: the summary table. Stop here.
            for t in tables:
                _finish(t, report, panel_for(t), number)
            tables = []
            continue
        for t in tables:
            words = [w for w in line if t.x0 - 5 <= w["x0"] < t.x_end]
            if words:
                _read_line(t, words, report, panel_for(t), number)
    for t in tables:
        _finish(t, report, panel_for(t), number)


def text_of(words) -> str:
    return " ".join(w["text"] for w in words)


def _join(words) -> str:
    """Join words, without a space where the PDF prints them touching."""
    out = ""
    for i, w in enumerate(words):
        if i and w["x0"] - words[i - 1]["x1"] > 0.8:
            out += " "
        out += w["text"]
    return out


def _clean_heading(s: str) -> str:
    s = s.translate(SUPERSCRIPTS).replace("®", " ").replace("™", " ")
    s = re.sub(r"\s*TM\b", "", s)
    s = re.sub(r"(Test)[\d,]+$", r"\1", s)
    return re.sub(r"\s+", " ", s).strip()


def _read_line(t: Table, words, report: Report, panel: dict, page: int) -> None:
    top = words[0]["top"]
    big = [w for w in words if w["size"] >= VALUE_SIZE]

    # A section heading, like "Lipids and Apolipoproteins".
    if big and all(is_bold(w) for w in words) and max(w["size"] for w in words) >= HEADING_SIZE:
        _finish(t, report, panel, page)
        panel["name"] = _clean_heading(_join(words))
        t.names = []
        t.balance = None
        return

    if m := re.match(r"Normalized Value \((.+)\)$", _join(words)):
        _finish(t, report, panel, page)
        t.balance = {"normalized": m[1], "absolute": None}
        return
    if t.balance is not None:
        _read_balance_line(t, words, report, panel, page)
        return

    # A tier header with no "Test Name", like "Low Mid High": the rows below
    # are graded in these tiers instead.
    if len(words) >= 3 and all(w["text"] in TIERS for w in words):
        _finish(t, report, panel, page)
        t.tiers = [(w["text"], (w["x0"] + w["x1"]) / 2) for w in words]
        t.neutral = any(w["text"] == "Mid" for w in words)
        return

    # A subscript, like the 2 in CO2.
    if all(w["size"] < 8 and w["text"].isdigit() for w in words):
        target = t.row["name_words"] if t.row else None
        if target:
            for s in words:
                for nw in target:
                    if abs(nw["x1"] - s["x0"]) < 1.5:
                        nw["text"] += s["text"]
                        nw["x1"] = s["x1"]
        return

    names = [w for w in big if w["x1"] <= t.name_right and is_bold(w)]
    values = [w for w in big if t.name_right < w["x0"] < t.tier_end and is_bold(w)]
    small = [w for w in words if 8 <= w["size"] < VALUE_SIZE and t.name_right - 10 < w["x0"] < t.tier_end]

    bold_names = [w for w in words if is_bold(w) and w["x1"] <= t.name_right and w["size"] >= 8.5]
    numbers = [w for w in words if is_bold(w) and w["x0"] > t.name_right
               and re.fullmatch(r"[<>]?\d[\d.,]*", w["text"])]
    if bold_names and len(numbers) >= 2:
        # Two numbers for one test (the Cholesterol Balance markers' normalized
        # and absolute values): a table this reader doesn't know.
        _finish(t, report, panel, page)
        t.skipped_rows += 1
        t.names = []
        return

    if values and (names or t.names):
        _finish(t, report, panel, page)
        above = [n for top_, n in t.names if top - top_ <= NEAR]
        t.names = []
        t.row = {
            "name_words": list(names),
            "name_above": above,
            "name_below": [],
            "value": _join(values),
            "value_x": (values[0]["x0"] + values[-1]["x1"]) / 2,
            "top": top,
            "ranges": {},
            "bold_tier": None,
            "unit": [],
        }
        return

    if names and not values and not small:
        row = t.row
        if row and not row["ranges"] and 0 < top - row["top"] <= NEAR:
            row["name_below"].append(_join(names))  # the name goes on below the value
        else:
            t.names.append((top, _join(names)))
        return

    if t.row and (small or values) and top - t.row["top"] <= RANGE_BELOW:
        # Range lines under the row: each piece goes to the tier it sits under.
        pieces = _merge_touching(small + values)
        if not all(_is_range_piece(w["text"]) or _is_unit(w["text"]) for w in pieces):
            return  # interpretation text or a footer, not ranges
        for w in pieces:
            if _is_range_piece(w["text"]):
                tier = t.tier_of((w["x0"] + w["x1"]) / 2)
                t.row["ranges"].setdefault(tier, []).append(w["text"])
                if is_bold(w) and w["text"] != "or":
                    t.row["bold_tier"] = tier
            else:
                t.row["unit"].append(w)


def _colored(color) -> bool:
    """A fill that is a color: not black, white or gray."""
    return isinstance(color, (tuple, list)) and len(color) == 3 and max(color) - min(color) > 0.2


def _read_balance_line(t: Table, words, report: Report, panel: dict, page: int) -> None:
    """A line of the Cholesterol Balance table (see the module's docstring)."""
    assert t.balance is not None
    if m := re.match(r"Absolute Value \(([^)]+)\)", _join(words)):
        t.balance["absolute"] = m[1]
        return
    bold = [w for w in words if is_bold(w) and w["size"] >= 8.5]
    numbers = [w for w in bold if NUMBER.fullmatch(w["text"])]
    names = [w for w in bold if not NUMBER.fullmatch(w["text"])]
    if names and 1 <= len(numbers) <= 2 and all(n["x1"] <= numbers[0]["x0"] for n in names):
        _finish(t, report, panel, page)
        name = _join(names).translate(SUPERSCRIPTS).strip()
        if len(numbers) == 2:
            t.marker = {"name": name, "values": [w["text"] for w in numbers], "splits": None,
                        "top": min(w["top"] for w in bold), "bottom": max(w["bottom"] for w in bold)}
        else:  # the score: one value, and no range
            build_result(report, panel=panel["name"], test=name, value=numbers[0]["text"],
                         ref_text=None, page=page)
        return
    plain = [w for w in words if not is_bold(w)]
    if (t.marker and t.marker["splits"] is None and len(plain) == len(words) == 2
            and all(re.fullmatch(r"\d[\d.]*", w["text"]) for w in plain)
            and 0 < plain[0]["top"] - t.marker["top"] <= SPLITS_BELOW):
        t.marker["splits"] = plain


def _finish_marker(t: Table, report: Report, panel: dict, page: int) -> None:
    marker, t.marker = t.marker, None
    if marker is None or t.balance is None:
        return
    zones = zone = ref_text = lab_flag = None
    unit = t.balance["normalized"]
    if marker["splits"]:
        low, high = (w["text"] for w in marker["splits"])
        ranges = (f"<{low}", f"{low}-{high}", f">{high}")
        zones = [{"label": label, "level": TIERS[label], "range": r}
                 for label, r in zip(BAR_PARTS, ranges, strict=True)]
        ref_text = f"{ranges[0]} {unit}"
        # The filled part of the bar, on the marker's line: where it sits among the splits.
        filled = [b for b in t.bars if t.x0 <= b["x0"] < t.x_end
                  and b["top"] < marker["bottom"] and b["bottom"] > marker["top"]]
        if len(filled) == 1:
            middle = (filled[0]["x0"] + filled[0]["x1"]) / 2
            zone = BAR_PARTS[sum(middle > (w["x0"] + w["x1"]) / 2 for w in marker["splits"])]
            lab_flag = "H" if TIERS[zone] == "out" else None
    result = build_result(report, panel=panel["name"], test=marker["name"], value=marker["values"][0],
                          ref_text=ref_text, unit=unit, lab_flag=lab_flag, page=page)
    if result and zones:
        result.zones, result.zone = zones, zone
    build_result(report, panel=panel["name"], test=f"{marker['name']}, Absolute Value",
                 value=marker["values"][1], ref_text=None, unit=t.balance["absolute"], page=page)


def _merge_touching(words):
    """Join pieces printed touching, like "≥" "225"; the words are from one line."""
    out = []
    for w in sorted(words, key=lambda w: w["x0"]):
        if out and -0.5 < w["x0"] - out[-1]["x1"] < 0.8:
            out[-1] = {**out[-1], "text": out[-1]["text"] + w["text"], "x1": w["x1"],
                       "fontname": out[-1]["fontname"] if is_bold(out[-1]) else w["fontname"]}
        else:
            out.append(dict(w))
    return out


def _is_unit(s: str) -> bool:
    return bool(re.search(r"[/%µ²]", s))


def _is_range_piece(s: str) -> bool:
    return s == "or" or bool(re.match(r"^([<>≤≥]=?\s*\d|\d[\d.]*\s*[-–]\s*\d|\d[\d.]*$)", s))


def _finish(t: Table, report: Report, panel: dict, page: int) -> None:
    _finish_marker(t, report, panel, page)
    if t.skipped_rows:
        skipped = SkippedTable(page, panel["name"], "Test Name (two values per test)")
        if skipped not in report.skipped:
            report.skipped.append(skipped)
        t.skipped_rows = 0
    row, t.row = t.row, None
    if row is None:
        return
    on_line = [_join(row["name_words"])] if row["name_words"] else []
    name = " ".join(row["name_above"] + on_line + row["name_below"])
    name = name.translate(SUPERSCRIPTS).strip()
    unit = _join(_merge_touching(row["unit"])).replace("mL/min/1.73 m²", "mL/min/1.73m²") or None

    zones = []
    for label, _ in t.tiers:
        pieces = row["ranges"].get(label)
        level = None if t.neutral else TIERS[label]
        zones.append({"label": label, "level": level, "range": " ".join(pieces) if pieces else None})
    zone = row["bold_tier"] or t.tier_of(row["value_x"])

    reference = next((z for z in zones if z["level"] == "in" and z["range"]), None)
    ref_text = f"{reference['range']} {unit}" if reference and unit else (reference or {}).get("range")

    lab_flag = None
    level = None if t.neutral else TIERS[zone]
    if level == "out":
        lab_flag = "L" if zone == "Low" else "H"
        if zone == "Increased" and reference:
            ref = parse_range(reference["range"])
            if ref.low is not None and ref.high is None:
                lab_flag = "L"  # "Increased" risk below a ">50" optimum

    result = build_result(
        report,
        panel=panel["name"],
        test=name,
        value=row["value"],
        ref_text=ref_text,
        unit=unit,
        lab_flag=lab_flag,
        page=page,
    )
    if result:
        result.zones = zones
        result.zone = zone
