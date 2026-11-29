"""A made-up history of six reports, for tests and the public demo.

Every value here is invented. The test names, ranges and units follow the
style of a Quest patient report so the screens look realistic.
"""

from datetime import date

from labtracker.loinc import lookup
from labtracker.parser import Report, Result
from labtracker.ranges import parse_range

DATES = [
    date(2024, 3, 14),
    date(2024, 9, 20),
    date(2025, 3, 11),
    date(2025, 8, 29),
    date(2026, 2, 17),
    date(2026, 11, 12),
]

LIPID = "LIPID PANEL, STANDARD"
CMP = "COMPREHENSIVE METABOLIC PANEL"
CBC = "CBC (H/H, RBC, INDICES, WBC, PLT)"

# (panel, test, ranges by report index, values by report index; None = not run)
# A range given as a dict changes at the report index it is keyed by.
TESTS: list[tuple[str, str, str | dict[int, str], list[float | str | None]]] = [
    (LIPID, "CHOLESTEROL, TOTAL", "<200 mg/dL", [182, 188, 204, 199, 193, 214]),
    (LIPID, "HDL CHOLESTEROL", "> OR = 40 mg/dL", [52, 49, 47, 45, 44, 46]),
    (LIPID, "TRIGLYCERIDES", "<150 mg/dL", [110, 132, 168, 141, 125, 152]),
    (LIPID, "LDL-CHOLESTEROL", "<100 mg/dL (calc)", [96, 99, 112, 118, 113, 131]),
    (LIPID, "CHOL/HDLC RATIO", "<5.0 (calc)", [3.5, 3.8, 4.3, 4.4, 4.4, 4.7]),
    (CMP, "GLUCOSE", "65-99 mg/dL", [91, 94, 97, 101, 96, 104]),
    (CMP, "UREA NITROGEN (BUN)", "7-25 mg/dL", [14, 16, 15, 18, 13, 17]),
    (CMP, "CREATININE", {0: "0.70-1.33 mg/dL", 2: "0.60-1.29 mg/dL"}, [1.02, 1.08, 1.11, 1.05, 1.12, 1.09]),
    (CMP, "EGFR", "> OR = 60 mL/min/1.73m2", [92, 88, 85, 90, 84, 87]),
    (CMP, "SODIUM", "135-146 mmol/L", [140, 139, 141, 138, 142, 140]),
    (CMP, "POTASSIUM", "3.5-5.3 mmol/L", [4.3, 4.6, 4.1, 4.4, 4.2, 4.5]),
    (CMP, "CALCIUM", "8.6-10.3 mg/dL", [9.6, 9.4, 9.8, 9.5, 9.7, 9.5]),
    (CMP, "ALT", "9-46 U/L", [22, 25, 48, 31, 27, 29]),
    (CMP, "AST", "10-40 U/L", [21, 23, 39, 26, 24, 25]),
    (CBC, "WHITE BLOOD CELL COUNT", "3.8-10.8 Thousand/uL", [6.1, 5.4, 7.2, 6.6, 5.9, 6.3]),
    (CBC, "HEMOGLOBIN", "13.2-17.1 g/dL", [15.1, 14.8, 15.3, 15.0, 14.6, 14.9]),
    (CBC, "PLATELET COUNT", "140-400 Thousand/uL", [245, 231, 262, 250, 238, 244]),
    ("HEMOGLOBIN A1c", "HEMOGLOBIN A1c", "<5.7 %", [5.3, None, 5.5, 5.6, None, 5.7]),
    ("TSH", "TSH", "0.40-4.50 mIU/L", [1.82, None, 1.95, None, 2.21, 2.67]),
    ("T4, FREE", "T4, FREE", "0.8-1.8 ng/dL", [1.2, None, 1.3, None, 1.2, 1.1]),
    ("VITAMIN D,25-OH,TOTAL,IA", "VITAMIN D,25-OH,TOTAL,IA", "30-100 ng/mL", [34, 28, 31, 41, 29, 24]),
    ("URINALYSIS, COMPLETE", "GLUCOSE, URINE", "NEGATIVE", ["NEGATIVE"] * 6),
]

# Out-of-range values the lab did not flag, to show that our check is separate.
NO_LAB_FLAG = {("TRIGLYCERIDES", 5)}


def _range_at(ranges: str | dict[int, str], i: int) -> str:
    if isinstance(ranges, str):
        return ranges
    return ranges[max(k for k in ranges if k <= i)]


def reports() -> list[Report]:
    out = []
    for i, collected in enumerate(DATES):
        results = []
        for panel, test, ranges, values in TESTS:
            v = values[i]
            if v is None:
                continue
            text = str(v) if isinstance(v, str) else (f"{v:.2f}" if test == "CREATININE" else str(v))
            num = None if isinstance(v, str) else float(v)
            ref = parse_range(_range_at(ranges, i))
            out_of_range = num is not None and ref.numeric and not ref.contains(num)
            lab_flag = None
            if num is not None and out_of_range and (test, i) not in NO_LAB_FLAG:
                lab_flag = "H" if ref.high is not None and num >= ref.high else "L"
            results.append(
                Result(
                    panel=panel, test=test, value=text, value_num=num, unit=ref.unit,
                    ref_range=ref.raw, lab_flag=lab_flag, out_of_range=out_of_range,
                    loinc=lookup(test, panel), page=1,
                )
            )
        out.append(Report(collected=collected, results=results, pages=2))
    return out


def load(conn) -> list[int]:
    """Save the made-up reports. Returns their ids, oldest first."""
    from labtracker import db

    return [
        db.save_report(conn, r, f"sample-{r.collected}") for r in reports()
    ]
