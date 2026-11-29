"""Quest results printed from a records portal (Health Gorilla).

Each page repeats a column header, and tests are listed under a bold
panel line that carries the collection time:

    Test      In Range   Out Of Range   Reference Range  [Previous Result  Date]  Lab
    LIPID PANEL, STANDARD Collected: 09/17/2025 02:26 PM UTC Received: ...
    CHOLESTEROL,   127                  <200 mg/dL                                EN
    TOTAL                                                       (name wrapped)
    ALT                     52 H        9-46 U/L          86.0 H  03/21/2025      EN
        comment lines, indented...

A value sits in "In Range" or "Out Of Range"; which one is the lab's flag.
"Previous Result" and "Date" repeat an earlier report and are not read.

The printout often ends with the lab's own report attached ("Appendix 1
[Enhanced PDF Report ...]"), which has the same columns under "Test Name".
Its rows repeat the ones above, so a row there is kept only if it is not
already read from the printout. Its collection date is local time, while
the printout's is UTC, so that date is preferred when it is there.
"""

import re
from datetime import date, datetime
from typing import Any

from labtracker.parser import Report, build_result, split_unit
from labtracker.readers.pdfwords import is_bold, lines, text

LAYOUT = "quest-portal"

WRAP_GAP = 13  # points; a line this close under a row continues it
COMMENT_INDENT = 28  # points past the "Test" header; lines this far in are comments
# Lines that end the tables on a page.
END_MARKERS = (
    "Range Flags Legend",
    "Enhanced PDF Report",
    "CLIENT SERVICES:",
    "Quest, Quest Diagnostics",
    "Printed from Health Gorilla",
)
FLAGS = {"H", "L", "HH", "LL", "A", "AA"}


def _header_columns(line) -> dict | None:
    """Column positions from a "Test In Range Out Of Range ..." header line."""
    words = [w["text"] for w in line]
    joined = " ".join(words)
    if not (words and words[0] == "Test" and "In Range Out Of Range Reference Range" in joined):
        return None
    if not all(is_bold(w) for w in line):
        return None

    def find(*seq):
        for i in range(len(words) - len(seq) + 1):
            if tuple(words[i : i + len(seq)]) == seq:
                return line[i], line[i + len(seq) - 1]
        return None

    cols = {
        "appendix": len(words) > 1 and words[1] == "Name",
        "test_x0": line[0]["x0"],
        "in": find("In", "Range"),
        "out": find("Out", "Of", "Range"),
        "ref": find("Reference", "Range"),
        "prev": find("Previous", "Result"),
        "lab": find("Lab"),
    }
    return cols


def detects(pdf) -> bool:
    for page in pdf.pages[:2]:
        for line in lines(page):
            if _header_columns(line) and line[1]["text"] != "Name":
                return True
    return False


def read(pdf, report: Report) -> None:
    printout: list[dict] = []
    appendix: list[dict] = []
    printout_date = appendix_date = None
    states: dict[bool, dict[str, Any]] = {False: {}, True: {}}  # the panel carries over page breaks
    for number, page in enumerate(pdf.pages, start=1):
        page_text = page.extract_text() or ""
        in_appendix = "Enhanced PDF Report" in page_text
        when = _collected(page_text)
        if in_appendix:
            appendix_date = appendix_date or when
        else:
            printout_date = printout_date or when
        (appendix if in_appendix else printout).extend(_read_page(page, number, states[in_appendix]))

    report.collected = appendix_date or printout_date
    seen = [r for r in printout]
    for row in appendix:
        if not any(_same_row(row, r) for r in seen):
            seen.append(row)
    for row in seen:
        ref, unit = split_unit(row["ref"])
        if ref is None:
            ref = row["comment_ref"]
        build_result(
            report,
            panel=row["panel"],
            test=row["test"],
            value=row["value"],
            ref_text=ref,
            unit=unit,
            lab_flag=row["flag"],
            page=row["page"],
        )


def _collected(page_text: str) -> date | None:
    m = re.search(r"Collected:\s*(\d{2}/\d{2}/\d{4})", page_text)
    return datetime.strptime(m[1], "%m/%d/%Y").date() if m else None


def _norm(name: str) -> str:
    return re.sub(r"[^A-Z0-9]+", " ", name.upper()).strip()


def _same_row(a: dict, b: dict) -> bool:
    if a["value"] != b["value"]:
        return False
    return _norm(a["test"]) == _norm(b["test"]) or (a["ref"] and a["ref"] == b["ref"])


def _read_page(page, number: int, state: dict) -> list[dict]:
    rows: list[dict] = []
    cols = None
    panel = state.get("panel")
    row = None  # the last row read, which wrapped lines add to
    for line in lines(page):
        found = _header_columns(line)
        if found:
            cols = found
            continue
        if cols is None:
            continue  # page header block: patient and lab details

        first = line[0]
        words = [w["text"] for w in line]

        # The bold panel line: "LIPID PANEL, STANDARD Collected: ...".
        if text(line).startswith(END_MARKERS):
            cols = row = None  # legends and footers after the last table
            continue
        if is_bold(first) and "Collected:" in words:
            panel = " ".join(words[: words.index("Collected:")])
            row = None
            continue

        indent = first["x0"] - cols["test_x0"]
        if indent >= COMMENT_INDENT and first["x0"] < cols["ref"][0]["x0"] - 2:
            # A comment under a row, or the page footer. Some rows give their
            # range only here: "Reference Range < or = 18.4".
            m = re.match(r"Reference Range:?\s*(.*\d.*)$", text(line), flags=re.I)
            if m and rows and rows[-1]["comment_ref"] is None:
                rows[-1]["comment_ref"] = m[1]
            continue

        parts = _columns(line, cols)
        has_value = bool(parts["in"] or parts["out"])

        if has_value and parts["name"] and _is_row(parts, cols, indent):
            value, flag = _value_and_flag(parts["in"] or parts["out"])
            if parts["out"] and flag is None:
                flag = "out"  # printed in the Out Of Range column with no letter
            row_panel = panel
            if cols["appendix"]:
                # Unindented rows are tests on their own; indented ones belong
                # to the heading above them.
                row_panel = text(parts["name"]) if indent < 5 else panel
            row = {
                "panel": row_panel,
                "test": text(parts["name"]),
                "value": value,
                "flag": flag,
                "ref": text(parts["ref"]) or None,
                "comment_ref": None,
                "top": first["top"],
                "page": number,
                "name_x0": first["x0"],
            }
            rows.append(row)
            continue

        if row is not None and first["top"] - row["top"] < WRAP_GAP and not parts["lab"]:
            # A wrapped test name and/or a wrapped reference range.
            if parts["name"] and abs(parts["name"][0]["x0"] - row["name_x0"]) < 4:
                row["test"] += " " + text(parts["name"])
            if parts["ref"]:
                row["ref"] = _join(row["ref"], _join_all(parts["ref"]) or "")
            row["top"] = first["top"]
            continue

        if cols["appendix"] and parts["name"] and indent < 5 and not parts["lab"]:
            panel = text(parts["name"])  # an appendix panel heading
        row = None
    state["panel"] = panel
    return rows


def _columns(line, cols) -> dict:
    """Sort a line's words into the table's columns."""
    in_x0, in_x1 = cols["in"][0]["x0"], cols["in"][1]["x1"]
    out_x0, out_x1 = cols["out"][0]["x0"], cols["out"][1]["x1"]
    ref_x0 = cols["ref"][0]["x0"]
    ref_end = (cols["prev"] or cols["lab"])[0]["x0"]
    lab_x0 = cols["lab"][0]["x0"]
    parts: dict[str, list[dict[str, Any]]] = {"name": [], "in": [], "out": [], "ref": [], "lab": []}
    for w in line:
        if w["x0"] >= ref_x0 - 2:
            if w["x0"] < ref_end - 2:
                parts["ref"].append(w)
            elif w["x0"] >= lab_x0 - 10:
                parts["lab"].append(w)
            # else: previous result or its date, not read
        elif cols["appendix"]:
            # Values are left-aligned under their header.
            if w["x0"] < in_x0 - 2:
                parts["name"].append(w)
            elif w["x0"] < out_x0 - 2:
                parts["in"].append(w)
            else:
                parts["out"].append(w)
        # On the printout, values are right-aligned under their header.
        elif w["x1"] <= in_x0:
            parts["name"].append(w)
        elif w["x1"] <= in_x1 + 10:
            parts["in"].append(w)
        elif w["x1"] > out_x0 and w["x1"] <= out_x1 + 20:
            parts["out"].append(w)
        else:
            parts["name"].append(w)
    # A value can start left of its column ("RH(D) POSITIVE"): take name
    # words that run on into the value without a gap.
    for col in ("in", "out"):
        while parts[col] and parts["name"] and parts[col][0]["x0"] - parts["name"][-1]["x1"] < 8:
            parts[col].insert(0, parts["name"].pop())
    # A long value can run on from "In Range" into "Out Of Range".
    if parts["in"] and parts["out"] and parts["out"][0]["x0"] - parts["in"][-1]["x1"] < 8:
        parts["in"] += parts["out"]
        parts["out"] = []
    return parts


def _is_row(parts, cols, indent: float) -> bool:
    """Tell a result row from a comment or heading that reaches the value columns."""
    value = text(parts["in"] or parts["out"])
    if re.search(r"[a-z]{2}", value):
        return False  # results are printed in capitals; comments are not
    if cols["appendix"]:
        # Unindented lines are panel headings unless they carry a lab code.
        return indent >= 5 or bool(parts["lab"])
    return bool(parts["lab"])  # printout rows end with the performing lab's code


def _value_and_flag(words) -> tuple[str, str | None]:
    parts = [w["text"] for w in words]
    if len(parts) > 1 and parts[-1] in FLAGS:
        return " ".join(parts[:-1]), parts[-1]
    return " ".join(parts), None


def _join_all(words) -> str | None:
    out = None
    for w in words:
        out = _join(out, w["text"])
    return out


def _join(a: str | None, b: str) -> str:
    if not a:
        return b
    if a.endswith("/") or b.startswith("/") or re.search(r"/\d+\.$", a):
        return a + b
    return f"{a} {b}"
