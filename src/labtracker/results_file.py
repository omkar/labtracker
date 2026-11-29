"""A results file: results written out by hand, for a draw with no report the parser can read.

Some draws have no PDF to import: the report is lost, or it is a one-off
layout not worth a reader. Their results can be written in a CSV file, one
result per line, and imported like a report:

    date,test,value,unit,range,flag,panel
    2025-04-09,Sodium,138,mmol/L,136 - 144,,Chemistry
    2025-04-09,Vitamin D,24.5,ng/mL,30 - 100,L,Chemistry
    2005-09-13,Glucose,88,mg/dL,,,

The first line names the columns. date, test and value are needed; unit,
range, flag and panel may be left out or left empty. flag is the lab's own
mark beside the value: H, L, HH, LL or A. A file may hold several draws:
each date becomes its own import, checked before it is saved.

Nothing is filled in that the file doesn't say: a line with no range has
none, so its value is never flagged unless the file gives the lab's flag.
A line with no panel is filed under the panel the test already has on a
saved report, so it joins that test's row instead of starting a new group.

Every result from a file is marked as entered by hand ("manual"), so it
can be told apart from one read from a lab's own report.
"""

import csv
import hashlib
import io
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime

from labtracker.loinc import lookup
from labtracker.parser import Report, build_result

LAYOUT = "results-file"
SOURCE = "manual"
MAX_BYTES = 1024 * 1024
MAX_ROWS = 2000
NEEDED = ("date", "test", "value")
OPTIONAL = ("unit", "range", "flag", "panel")
FLAGS = ("H", "L", "HH", "LL", "A")
# The longest each column may be: a name or a range, not a paragraph.
LIMITS = {"test": 120, "value": 40, "unit": 30, "range": 80, "panel": 80}
DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y")


class Rejected(Exception):
    """The file can't be read as results. The message is safe to show: it names lines, not values."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class Line:
    number: int  # in the file, from 1
    day: date
    test: str
    value: str
    unit: str
    range: str
    panel: str
    flag: str = ""


def _header(line: str) -> list[str]:
    delimiter = "\t" if "\t" in line else ","
    return [cell.strip().strip('"').lower() for cell in line.split(delimiter)]


def detects(data: bytes) -> bool:
    """Whether a file starts with a results file's column names."""
    head = data[:2048].decode("utf-8-sig", errors="replace").lstrip()
    first = head.splitlines()[0] if head else ""
    return all(name in _header(first) for name in NEEDED)


def _date(text: str) -> date | None:
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def lines(data: bytes, today: date | None = None) -> list[Line]:
    """The results in a file, in its order, or Rejected saying which line is wrong and why."""
    if len(data) > MAX_BYTES:
        raise Rejected("That results file is over 1 MB.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise Rejected("The results file isn't plain text (UTF-8). Save it as CSV and try again.") from None
    first = text.lstrip().splitlines()[0] if text.strip() else ""
    names = _header(first)
    missing = [name for name in NEEDED if name not in names]
    if missing:
        raise Rejected(
            "A results file starts with a line naming its columns: date, test, value, and "
            f"optionally unit, range, flag and panel. This one has no {' or '.join(missing)} column."
        )
    reader = csv.reader(io.StringIO(text, newline=""), delimiter="\t" if "\t" in first else ",")
    today = today or date.today()
    out: list[Line] = []
    headed = False
    while True:
        try:
            row = next(reader)
        except StopIteration:
            break
        except csv.Error:
            raise Rejected(f"Line {reader.line_num} can't be read as CSV.") from None
        number = reader.line_num
        cells = {name: row[i].strip() for i, name in enumerate(names) if i < len(row) and name}
        if not any(cell.strip() for cell in row):
            continue
        if not headed:
            headed = True  # the first line with anything on it names the columns
            continue
        if not any(cells.values()):
            continue
        if len(out) >= MAX_ROWS:
            raise Rejected(f"A results file can hold up to {MAX_ROWS} results.")
        for name in NEEDED:
            if not cells.get(name):
                raise Rejected(f"Line {number} has no {name}.")
        day = _date(cells["date"])
        if day is None:
            raise Rejected(f"Line {number}: the date isn't one. Write it as 2025-04-09 or 4/9/2025.")
        if day > today:
            raise Rejected(f"Line {number}: the date is in the future.")
        for name, limit in LIMITS.items():
            if len(cells.get(name, "")) > limit:
                raise Rejected(f"Line {number}: the {name} is longer than {limit} characters.")
        flag = cells.get("flag", "").upper()
        if flag and flag not in FLAGS:
            raise Rejected(
                f"Line {number}: the flag isn't one. Write {', '.join(FLAGS[:-1])} or {FLAGS[-1]}, "
                "or leave it empty."
            )
        out.append(Line(number, day, cells["test"], cells["value"], cells.get("unit", ""),
                        cells.get("range", ""), cells.get("panel", ""), flag))
    if not out:
        raise Rejected("The results file has its column names but no results under them.")
    return out


def reports(found: list[Line], panels: Mapping[str, str | None] | None = None) -> list[Report]:
    """One report per date in the file, oldest first, its results in the file's order.

    panels gives the panel a test already has on a saved report, by LOINC
    code or else by name, for a line that names none.
    """
    panels = panels or {}
    by_day: dict[date, Report] = {}
    for line in found:
        report = by_day.setdefault(line.day, Report(collected=line.day, layout=LAYOUT))
        panel = line.panel or panels.get(lookup(line.test) or line.test)
        result = build_result(
            report, panel=panel, test=line.test, value=line.value,
            ref_text=line.range or None, unit=line.unit or None, lab_flag=line.flag or None,
        )
        if result is not None:
            result.source = SOURCE
    return [by_day[day] for day in sorted(by_day)]


def key(report: Report) -> str:
    """What stands in for a file's hash: the same draw written out again is the same import."""
    rows = [[r.test, r.value, r.unit, r.ref_range, r.lab_flag] for r in report.results]
    rows += [[n.test, n.text, None, None, None] for n in report.not_reported]
    digest = hashlib.sha256(json.dumps([str(report.collected), rows]).encode()).hexdigest()
    return f"manual:{digest}"
