"""Quest Diagnostics patient report, the PDF Quest sends to patients.

Layout it expects, per panel:

    PANEL NAME                                   (bold, larger)
    Analyte                          Value       (table header)
    TEST NAME                          93   Reference Range: 65-99 mg/dL
    TEST NAME                       138 H   mg/dL (calc)
    Reference range: <100                        (range on its own line)
    comment lines in a monospace font...

Some comments are small dashed tables, a header line over a line of dashes:

    Units Value       Interpretation        (under tTG IgA: its range)
    -----------       --------------
    <15.0             Antibody not detected
    > or = 15.0       Antibody detected

Values are right-aligned under "Value". The lab colors them green when in
range and red when out of range. We read that color and also check the
value against the reference range ourselves.
"""

import re
from datetime import date, datetime
from typing import Any

from labtracker.parser import Report, SkippedTable, build_result
from labtracker.ranges import parse_range
from labtracker.readers.pdfwords import is_bold, is_red, lines, text

LAYOUT = "quest-patient"

VALUE_ALIGN_SLACK = 4  # points; how far a value's right edge may sit from "Value"
NAME_VALUE_GAP = 12  # points; a gap this wide separates test name from value
WRAP_GAP = 13  # points; a bold line this close under a row continues its name
RANGE_BELOW = 60  # points; how far under a row its "Reference range:" line may be

TABLE_HEADER = "Analyte Value"
HEADER_FIRST_WORDS = {"Analyte", "Test", "Component"}
HEADER_VALUE_WORDS = {"Value", "Result", "Results"}

# Rows that only make sense with the row above them, e.g. the index printed
# under "HEPATITIS C ANTIBODY". They are named after that row.
SUB_ROWS = {"INDEX", "SIGNAL TO CUT-OFF", "S/CO RATIO"}

DASHES = re.compile(r"^-{3,}(\s+-{3,})*$")
TABLE_RANGE = r"(?:[<>]\s*(?:or\s*=\s*)?\d+(?:\.\d+)?|\d+(?:\.\d+)?\s*-\s*\d+(?:\.\d+)?)"
INTERPRETATION_STEP = re.compile(rf"^({TABLE_RANGE})\s+(\S.*)$", re.I)
# An interpretation table gives a range only when it has one negative row
# and one positive row, so which side is in range is printed, not guessed.
NEGATIVE = re.compile(r"\b(not detected|negative|non-?reactive|absent)\b", re.I)
POSITIVE = re.compile(r"\b(detected|positive|reactive|present)\b", re.I)


def detects(pdf) -> bool:
    return True  # the fallback reader


def read(pdf, report: Report) -> None:
    state: dict[str, Any] = {
        "panel": None, "value_right": None, "table": None, "row": None, "last": None,
        "dashed": None,
    }
    for number, page in enumerate(pdf.pages, start=1):
        if report.collected is None:
            report.collected = collected_date(page.extract_text() or "")
        state["page"] = number
        _read_page(page, report, state)
        _close_dashed(state)
        _finish_row(report, state)
    _close_table(report, state)


def collected_date(text: str) -> date | None:
    m = re.search(r"Collected:\s*(\d{2}/\d{2}/\d{4})", text)
    return datetime.strptime(m[1], "%m/%d/%Y").date() if m else None


def _is_table_header(line) -> bool:
    """A bold column-header line, like "Analyte Value" or "Test Result Units"."""
    words = [w["text"] for w in line]
    return (
        all(is_bold(w) for w in line)
        and words[0] in HEADER_FIRST_WORDS
        and any(w in HEADER_VALUE_WORDS for w in words)
    )


def _read_page(page, report: Report, state: dict) -> None:
    prev = None
    for line in lines(page):
        _watch_dashed(line, prev, state)
        if _is_table_header(line):
            _finish_row(report, state)
            table = state["table"]
            readable = text(line) == TABLE_HEADER
            # The line above the table header is the panel name. At the top
            # of a page, it is the bold line left at the bottom of the last one.
            heading = text(prev) if prev is not None else state.get("pending_heading")
            state["pending_heading"] = None
            if heading is None and readable and table and table["readable"]:
                # The header repeated at the top of a page: same table goes on.
                state["value_right"] = line[-1]["x1"]
                prev = line
                continue
            _close_table(report, state)
            state["table"] = {
                "page": state["page"],
                "heading": heading,
                "header": text(line),
                "readable": readable,
                "rows": 0,
            }
            if readable:
                if heading is not None:
                    state["panel"] = heading
                state["value_right"] = line[-1]["x1"]
            else:
                # Don't read this table's rows as part of the one before it.
                state["value_right"] = None
        elif state["value_right"] is not None and _continues_row(line, state):
            pass
        else:
            row = _parse_row(line, state) if state["value_right"] is not None else None
            if row:
                _finish_row(report, state)
                state["row"] = row
                state["table"]["rows"] += 1
                state["pending_heading"] = None
            elif all(is_bold(w) for w in line):
                _finish_row(report, state)
                state["pending_heading"] = text(line)
            # Otherwise a comment: the row stays open, as its range may be below.
        prev = line


def _close_table(report: Report, state: dict) -> None:
    """Record the table just finished if no rows were read from it."""
    table = state.get("table")
    if table and (not table["readable"] or table["rows"] == 0):
        report.skipped.append(SkippedTable(table["page"], table["heading"], table["header"]))
    state["table"] = None


def _continues_row(line, state) -> bool:
    """Add a wrapped name or a range on its own line to the row above."""
    row = state["row"]
    if row is None:
        return False
    words = [w["text"] for w in line]

    # "Reference range: <100" under a row that had no range beside it, on
    # the next line or a few comment lines further down.
    if (
        row["ref_text"] is None
        and line[0]["top"] - row["top"] < RANGE_BELOW
        and len(words) >= 2
        and words[0].lower() == "reference"
        and words[1].lower() in ("range", "range:")
        and not any(is_bold(w) for w in line)
    ):
        row["ref_text"] = " ".join(words[2:]) or None
        return True

    # A bold line just under the name, with nothing in the value column.
    if (
        all(is_bold(w) for w in line)
        and line[0]["top"] - row["top"] < WRAP_GAP
        and abs(line[0]["x0"] - row["name_x0"]) < 15
        and line[-1]["x1"] < state["value_right"] - 60
    ):
        row["test"] += " " + text(line)
        row["top"] = line[0]["top"]
        return True
    return False


def _finish_row(report: Report, state: dict) -> None:
    row = state["row"]
    if row is None:
        return
    state["row"] = None
    test = row["test"]
    last = state["last"]
    if test in SUB_ROWS and last and last.panel == row["panel"]:
        test = f"{last.test} {test}"
    result = build_result(
        report,
        panel=row["panel"],
        test=test,
        value=row["value"],
        ref_text=row["ref_text"],
        unit=row["unit"],
        lab_flag=row["flag"],
        page=row["page"],
    )
    if result:
        state["last"] = result
        if row.get("zones"):
            result.zones = row["zones"]
            result.zone = _zone_of(result, row["zones"])


def _watch_dashed(line, prev, state: dict) -> None:
    """Collect the lines of a dashed table, which are otherwise comments."""
    words = text(line)
    dashed = state["dashed"]
    if dashed is not None:
        if not any(is_bold(w) for w in line) and line[0]["top"] - dashed["bottom"] < 12:
            dashed["rows"].append(words)
            dashed["bottom"] = line[0]["top"]
            return
        _close_dashed(state)
    if DASHES.match(words) and prev is not None and not any(is_bold(w) for w in prev):
        state["dashed"] = {
            "header": text(prev), "rows": [], "bottom": line[0]["top"],
            "row": state["row"], "table": state["table"],
        }


def _close_dashed(state: dict) -> None:
    dashed, state["dashed"] = state["dashed"], None
    if dashed is None or not dashed["rows"]:
        return
    row = dashed["row"]
    if row is None or row["ref_text"] is not None or not re.search(r"Interpretation", dashed["header"], re.I):
        return
    found = [INTERPRETATION_STEP.match(r) for r in dashed["rows"]]
    if len(found) != 2 or not all(found):
        return
    zones = []
    for m in found:
        assert m is not None
        label = m[2]
        level = "in" if NEGATIVE.search(label) else "out" if POSITIVE.search(label) else None
        zones.append({"label": label, "level": level, "range": m[1]})
    if sorted(str(z["level"]) for z in zones) != ["in", "out"]:
        return
    row["ref_text"] = next(z["range"] for z in zones if z["level"] == "in")
    row["zones"] = zones


def _zone_of(result, zones: list[dict]) -> str | None:
    """The label of the zone the value is in, if it is in one for sure."""
    if result.value_num is None:
        return None
    for z in zones:
        if parse_range(z["range"]).surely_contains(result.value_num, result.value_cmp):
            return z["label"]
    return None


def _parse_row(line, state) -> dict | None:
    # Split off "Reference Range: ..." if present.
    ref_text = None
    for i, w in enumerate(line):
        if w["text"] == "Reference" and i + 1 < len(line) and line[i + 1]["text"] == "Range:":
            ref_text = text(line[i + 2 :]) or None
            line = line[:i]
            break

    # Name and value end under the "Value" header; a unit may follow.
    limit = state["value_right"] + VALUE_ALIGN_SLACK
    left = [w for w in line if w["x1"] <= limit]
    after = [w for w in line if w["x1"] > limit]

    # Result rows are bold (name and value). Comments and footers are not.
    if not left or not all(is_bold(w) for w in left):
        return None
    if abs(left[-1]["x1"] - state["value_right"]) > VALUE_ALIGN_SLACK:
        return None
    split = None
    for i in range(len(left) - 1, 0, -1):
        if left[i]["x0"] - left[i - 1]["x1"] >= NAME_VALUE_GAP:
            split = i
            break
    if split is None:
        return None

    name_words, value_words = left[:split], left[split:]
    value, flag = _value_and_flag(text(value_words))
    if any(is_red(w) for w in value_words) and flag is None:
        flag = "out"

    unit = _unit(text(after)) if after else None
    if ref_text:
        # "Reference Range: Reference Range mg/dL": no range, only a unit.
        ref_text = re.sub(r"^Reference Range\s*", "", ref_text)
        if _looks_like_unit(ref_text):
            unit, ref_text = unit or _unit(ref_text), None
        ref_text = ref_text or None

    return {
        "panel": state["panel"],
        "test": text(name_words),
        "name_x0": name_words[0]["x0"],
        "value": value,
        "flag": flag,
        "unit": unit,
        "ref_text": ref_text,
        "top": line[0]["top"],
        "page": state["page"],
    }


def _value_and_flag(raw: str) -> tuple[str, str | None]:
    parts = raw.split()
    if len(parts) > 1 and parts[-1] in ("H", "L", "HH", "LL"):
        return " ".join(parts[:-1]), parts[-1]
    return raw, None


def _unit(raw: str) -> str | None:
    raw = re.sub(r"\(calc\)", "", raw, flags=re.I).strip()
    return raw or None


def _looks_like_unit(raw: str) -> bool:
    """"mg/dL" is a unit; "NEGATIVE" and "<1.00" are ranges."""
    return bool(raw) and not re.search(r"\d", raw) and bool(re.search(r"[a-z]", raw))
