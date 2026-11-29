"""Read lab report PDFs into results.

Each lab, and each layout a lab prints, has its own reader in
labtracker/readers/. parse_report() picks the reader whose layout the PDF
matches and falls back to the Quest patient report reader.

The readers share the rules for turning what is printed into a result
(build_result below): how a value like "<10" or "SEE NOTE:" is read, and
how it is checked against the printed range.
"""

import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import BinaryIO

import pdfplumber

from labtracker.loinc import lookup
from labtracker.ocr import Strip
from labtracker.ranges import COMPARATOR, NUM, comparator, parse_range


@dataclass
class Result:
    panel: str | None
    test: str
    value: str  # as printed, e.g. "92", "<10", "NEGATIVE"
    value_num: float | None  # the number in value, also for "<10"
    unit: str | None
    ref_range: str | None
    lab_flag: str | None  # "H"/"L" if printed, or "out" if shown in red
    out_of_range: bool
    loinc: str | None
    page: int | None = None  # 1-based page the row was read from
    value_cmp: str | None = None  # "<", "<=", ">" or ">=" for a censored value like "<10"
    # Labs that grade a value in tiers (Optimal / Borderline / Increased Risk)
    # give each tier as a zone: {"label", "level", "range"}, where level is
    # "in", "borderline", "out" or None. zone is the label the value is in.
    zones: list[dict] | None = None
    zone: str | None = None
    # "ocr" when read from a scanned page: a person confirms it before it counts.
    source: str = "parser"
    check: str | None = None  # why an OCR'd row may be misread, in words
    # For a row read from a scan: where its line is on the page, as
    # (x0, top, x1, bottom) in points, and a picture of that line to check
    # the value against.
    box: tuple[float, float, float, float] | None = None
    strip: Strip | None = None


@dataclass
class SkippedTable:
    """A table on the report that the parser saw but did not read rows from."""

    page: int
    heading: str | None  # the panel name printed above it, if any
    header: str  # the table's column header line, as printed


@dataclass
class NotReported:
    """A test row printed without a result, e.g. "SEE NOTE:" or "NOT APPLICABLE"."""

    page: int | None
    panel: str | None
    test: str
    text: str  # what the lab printed in place of a value


@dataclass
class Report:
    collected: date | None
    results: list[Result] = field(default_factory=list)
    pages: int = 0
    skipped: list[SkippedTable] = field(default_factory=list)
    not_reported: list[NotReported] = field(default_factory=list)
    layout: str | None = None  # which reader read it, e.g. "quest-patient"
    # For a scan: where the collection date is printed, as (page, (x0, top,
    # x1, bottom)) in points, and a picture of it, so it is checked like a value.
    collected_at: tuple[int, tuple[float, float, float, float]] | None = None
    collected_strip: Strip | None = None
    # Ids the source gives the lab orders on this report, for sources that
    # have them (a record export). Used to skip orders already imported.
    source_ids: list[str] = field(default_factory=list)


# Printed in the value column when there is no result to report. These are
# notes about the test, not values: they are kept apart from the results so
# they don't show up as a reading on the trend.
NO_RESULT = {
    "SEE NOTE",
    "SEE NOTE:",
    "SEE BELOW",
    "SEE COMMENT",
    "SEE COMMENTS",
    "NOTE",
    "NOT APPLICABLE",
    "N/A",
    "NA",
    "NOT CALCULATED",
    "NOT REPORTED",
    "TNP",
    "TEST NOT PERFORMED",
    "QNS",
    "QUANTITY NOT SUFFICIENT",
    "CANCELLED",
    "CANCELED",
    "PENDING",
    "PEND",
    "IN PROGRESS",  # on a report issued before every test is done
    "DNR",
}

_CENSORED = re.compile(rf"^{COMPARATOR}{NUM}$", re.I)


def is_no_result(value: str) -> bool:
    return value.strip().upper() in NO_RESULT


def read_value(value: str) -> tuple[float | None, str | None]:
    """The number in a printed value, and its comparator if censored.

    "92" -> (92.0, None); "<10" -> (10.0, "<"); "< OR = 1" -> (1.0, "<=");
    "1,160" -> (1160.0, None); "NEGATIVE" -> (None, None).
    """
    text = value.strip()
    m = _CENSORED.match(text)
    if m:
        return float(m[3]), comparator(m[1], bool(m[2]))
    try:
        return float(text.replace(",", "")), None
    except ValueError:
        return None, None


def build_result(
    report: Report,
    *,
    panel: str | None,
    test: str,
    value: str,
    ref_text: str | None,
    unit: str | None = None,
    lab_flag: str | None = None,
    page: int | None = None,
) -> Result | None:
    """Make a result from one printed row, or record it as not reported.

    Returns None (and adds to report.not_reported) when the value column
    holds a note such as "SEE NOTE:" instead of a result.
    """
    value = value.strip()
    if is_no_result(value):
        report.not_reported.append(NotReported(page, panel, test, value))
        return None
    ref = parse_range(ref_text) if ref_text else None
    value_num, cmp = read_value(value)
    out = lab_flag is not None
    if value_num is not None and ref is not None:
        out = out or ref.flag(value_num, cmp) is not None
    result = Result(
        panel=panel,
        test=test,
        value=value,
        value_num=value_num,
        unit=unit or (ref.unit if ref else None),
        ref_range=ref.raw if ref else None,
        lab_flag=lab_flag,
        out_of_range=out,
        loinc=lookup(test, panel),
        page=page,
        value_cmp=cmp,
    )
    report.results.append(result)
    return result


def split_unit(ref_text: str | None) -> tuple[str | None, str | None]:
    """Split printed reference text into (range, unit).

    Some rows print only a unit where the range goes ("ng/mL", "mg/dL
    (calc)", "See Note: mg/dL"). That is a unit, not a text range like
    "NEGATIVE" that the value must match.
    """
    if not ref_text:
        return None, None
    rest = re.sub(r"^(See Note:|Reference Range)\s*", "", ref_text.strip(), flags=re.I)
    words = rest.split()
    if (
        rest
        and not re.search(r"\d", rest)
        and ("/" in rest or "%" in rest or rest[0].islower())
        and not any(re.fullmatch(r"[A-Z]{3,}", w) for w in words)  # "NONE SEEN /HPF"
    ):
        unit = re.sub(r"\(calc\)", "", rest, flags=re.I).strip()
        return None, unit or None
    return rest or None, None


def parse_report(path: str | Path | BinaryIO) -> Report:
    """Read a report from a path or an open binary file."""
    from labtracker.readers import pick_reader

    with pdfplumber.open(path) as pdf:  # type: ignore[arg-type]  # any binary file works
        reader = pick_reader(pdf)
        report = Report(collected=None, pages=len(pdf.pages), layout=reader.LAYOUT)
        reader.read(pdf, report)
    return report
