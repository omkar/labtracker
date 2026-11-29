"""What the import review screen shows: each row, and why it needs a look."""

from dataclasses import dataclass, field

from labtracker import units
from labtracker.db import StoredResult
from labtracker.readers.scan import readable

FLAG_WORDS = {"H": "High", "L": "Low", "A": "Abnormal"}
MISREAD = "May be misread"
FROM_A_SCAN = "Read from a scan"


@dataclass
class Issue:
    label: str  # short, shown in the pill
    detail: str  # plain sentence, shown as the pill's title and on phones


@dataclass
class ReviewRow:
    result: StoredResult
    issues: list[Issue] = field(default_factory=list)

    @property
    def flag(self) -> str | None:
        return flag_letter(self.result)

    @property
    def readable(self) -> bool:
        """For a row read from a scan: whether its value reads as a result and can be ticked."""
        return readable(self.result.value)

    @property
    def other_issues(self) -> list[Issue]:
        """The issues besides being read from a scan, which the scan check shows on its own."""
        return [i for i in self.issues if i.label not in (MISREAD, FROM_A_SCAN)]


def flag_letter(r: StoredResult) -> str | None:
    """One letter for display: our flag first, else the lab's."""
    if r.computed_flag:
        return r.computed_flag
    if r.lab_flag:
        return {"H": "H", "HH": "H", "L": "L", "LL": "L"}.get(r.lab_flag, "A")
    return None


def flag_word(letter: str | None) -> str:
    return FLAG_WORDS.get(letter or "", "In range")


def row_issues(
    r: StoredResult, previous_unit: str | None, known_unit: str | None = None
) -> list[Issue]:
    """Why a row needs a look. known_unit is the unit the test's saved readings are in."""
    issues = []
    if r.source == "manual" and not r.unit and known_unit:
        issues.append(
            Issue(
                "No unit given",
                f"The file gives no unit for this value. This test's other readings are in {known_unit}; "
                "a value with no unit is charted beside them as written.",
            )
        )
    if r.source == "ocr":
        detail = "Read with OCR from a scanned page. Check the value against the PDF."
        if r.ocr_check:
            issues.append(Issue(MISREAD, f"{detail} Why it may be wrong: {r.ocr_check}."))
        else:
            issues.append(Issue(FROM_A_SCAN, detail))
    if r.computed_flag and not r.lab_flag:
        issues.append(
            Issue(
                "No lab flag; outside printed range",
                "The file gives no lab flag for this, but it falls outside the range beside it."
                if r.source == "manual"
                else "The lab did not flag this, but it falls outside the range printed beside it.",
            )
        )
    # A spelling of the same unit, or one the trend converts exactly, is not a change.
    if previous_unit and r.unit and units.shift(r.unit, previous_unit, r.loinc) is None:
        issues.append(
            Issue(
                f"Unit changed from {previous_unit}",
                f"The last saved report gave this test in {previous_unit}. "
                "Values in different units are not comparable on one trend.",
            )
        )
    if not r.loinc:
        issues.append(
            Issue(
                "No LOINC code",
                "New test with no LOINC code yet. Saved without one; it can be mapped later.",
            )
        )
    return issues


def review_rows(
    results: list[StoredResult], previous_units: dict[str, str],
    known_units: dict[str, str] | None = None,
) -> list[ReviewRow]:
    """Rows with issues first, then the rest, each group in printed order."""
    known = known_units or {}
    rows = [
        ReviewRow(
            r, row_issues(r, previous_units.get(r.loinc or r.test), known.get(r.loinc or r.test))
        )
        for r in results
    ]
    return [r for r in rows if r.issues] + [r for r in rows if not r.issues]


def scan_rows(results: list[StoredResult], previous_units: dict[str, str]) -> list[ReviewRow]:
    """For a scanned report: every row in printed order, so the ticks run down the page."""
    return [ReviewRow(r, row_issues(r, previous_units.get(r.loinc or r.test))) for r in results]
