"""Build a made-up lab report PDF for tests.

The page layout follows a Quest Diagnostics patient report: a header block,
then one section per panel with an "Analyte / Value" table, values
right-aligned and colored (green in range, red out of range), the reference
range printed after each value, and lab comments in a monospace font.

Every name, number and label here is invented. No real data, no branding.

Run from the repo root:
    python tests/fixtures/make_fixture.py

It writes two files: sample_report.pdf, and report_with_skipped_tables.pdf,
which adds two tables the parser can't read (a different column layout,
and a table whose only line is a comment).
"""

from pathlib import Path

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

OUT = Path(__file__).parent / "sample_report.pdf"
OUT_SKIPPED = Path(__file__).parent / "report_with_skipped_tables.pdf"

LEFT = 54
NAME_X = 57
VALUE_RIGHT = 352
REF_X = 364
PAGE_TOP = 738
PAGE_BOTTOM = 110
ROW = 16.8

GREEN = (0.18, 0.69, 0.21)
RED = (0.83, 0.18, 0.18)
BLACK = (0, 0, 0)

PATIENT_LINE = "TESTCASE,JANE Q (XX000000A)"

# Each panel: (title, rows). A row is (analyte, value, out_of_range, range, comment).
PANELS = [
    ("LIPID PANEL, STANDARD", [
        ("CHOLESTEROL, TOTAL", "212", True, "<200 mg/dL", None),
        ("HDL CHOLESTEROL", "38", True, "> OR = 40 mg/dL", None),
        ("TRIGLYCERIDES", "121", False, "<150 mg/dL", None),
        ("LDL-CHOLESTEROL", "148", True, "<100 mg/dL (calc)",
         "Desirable range <100 mg/dL for primary prevention."),
        ("CHOL/HDLC RATIO", "5.6", True, "<5.0 (calc)", None),
    ]),
    ("COMPREHENSIVE METABOLIC PANEL", [
        ("GLUCOSE", "92", False, "65-99 mg/dL", "Fasting reference interval"),
        ("UREA NITROGEN (BUN)", "16", False, "7-25 mg/dL", None),
        ("CREATININE", "0.94", False, "0.60-1.29 mg/dL", None),
        ("EGFR", "96", False, "> OR = 60 mL/min/1.73m2", None),
        ("BUN/CREATININE RATIO", "SEE NOTE:", False, "6-22 (calc)",
         "Not Reported: BUN and Creatinine are within\nreference range."),
        ("SODIUM", "139", False, "135-146 mmol/L", None),
        ("POTASSIUM", "5.6", True, "3.5-5.3 mmol/L", None),
        ("CALCIUM", "9.4", False, "8.6-10.3 mg/dL", None),
        ("ALBUMIN", "4.4", False, "3.6-5.1 g/dL", None),
        ("AST", "22", False, "10-40 U/L", None),
        ("ALT", "51", True, "9-46 U/L", None),
    ]),
    ("CBC (H/H, RBC, INDICES, WBC, PLT)", [
        ("WHITE BLOOD CELL COUNT", "6.2", False, "3.8-10.8 Thousand/uL", None),
        ("HEMOGLOBIN", "12.6", True, "13.2-17.1 g/dL", None),
        ("HEMATOCRIT", "41.0", False, "39.4-51.1 %", None),
        ("MCV", "88.1", False, "81.4-101.7 fL", None),
        ("MCH", "29.5", False, "27.0-33.0 pg", None),
        ("MCHC", "33.0", False, "31.6-35.4 g/dL", None),
        ("RDW", "16.2", True, "11.0-15.0 %", None),
        ("PLATELET COUNT", "251", False, "140-400 Thousand/uL", None),
    ]),
    ("HEMOGLOBIN A1c", [
        ("HEMOGLOBIN A1c", "5.8", True, "<5.7 %",
         "For the purpose of screening for the presence of\ndiabetes:\n"
         "<5.7% Consistent with the absence of diabetes\n"
         "5.7-6.4% Consistent with increased risk for diabetes"),
    ]),
    ("TSH", [
        ("TSH", "2.10", False, "0.40-4.50 mIU/L", None),
    ]),
    ("THYROID PEROXIDASE ANTIBODIES", [
        ("THYROID PEROXIDASE ANTIBODIES", "<1", False, "<9 IU/mL", None),
    ]),
]


class Writer:
    def __init__(self, path: Path):
        self.c = canvas.Canvas(str(path), pagesize=letter)
        self.c.setTitle("Sample lab report (made-up data)")
        self.page = 1
        self.y = PAGE_TOP

    def text(self, x, s, font="Helvetica", size=7.8, color=BLACK, right=False):
        self.c.setFont(font, size)
        self.c.setFillColorRGB(*color)
        # reportlab uses bottom-left origin; y counts down from the top here.
        if right:
            self.c.drawRightString(x, 792 - self.y, s)
        else:
            self.c.drawString(x, 792 - self.y, s)

    def need(self, h):
        if self.y + h > 792 - PAGE_BOTTOM:
            self.footer()
            self.c.showPage()
            self.page += 1
            self.y = 792 - PAGE_TOP

    def footer(self):
        save = self.y
        self.y = 792 - 60
        self.text(LEFT, f"{PATIENT_LINE} {self.page} / 2 01/01/25", size=6.0)
        self.y = save

    def save(self):
        self.footer()
        self.c.save()


# Tables the parser should report as skipped rather than read.
# A table in another column layout: Analyte / Result / Units / Reference Range.
MICROSCOPIC = ("URINALYSIS, MICROSCOPIC", [
    ("WBC", "0-5", "/HPF", "< OR = 5"),
    ("RBC", "NONE SEEN", "/HPF", "< OR = 2"),
    ("SQUAMOUS EPITHELIAL CELLS", "NONE SEEN", "/HPF", "< OR = 5"),
])
# A normal table header with no result row under it, only a comment.
CULTURE = ("CULTURE, URINE", "No growth at 48 hours. Result to follow.")


def _wide_table(w: Writer, title, rows):
    w.need(60 + ROW * len(rows))
    w.text(LEFT, title, font="Helvetica-Bold", size=9.6)
    w.y += 20.5
    cols = [(NAME_X, "Analyte"), (250, "Result"), (330, "Units"), (400, "Reference Range")]
    for x, label in cols:
        w.text(x, label, font="Helvetica-Bold")
    w.y += ROW
    for row in rows:
        for (x, _), cell in zip(cols, row, strict=True):
            w.text(x, cell, font="Helvetica-Bold" if x == NAME_X else "Helvetica")
        w.y += ROW
    w.y += 12


def _comment_only_table(w: Writer, title, comment):
    w.need(60)
    w.text(LEFT, title, font="Helvetica-Bold", size=9.6)
    w.y += 20.5
    w.text(NAME_X, "Analyte", font="Helvetica-Bold")
    w.text(VALUE_RIGHT, "Value", font="Helvetica-Bold", right=True)
    w.y += ROW
    w.text(NAME_X, comment, font="Courier", size=7.2)
    w.y += ROW + 12


def build(path: Path = OUT, with_skipped: bool = False) -> Path:
    w = Writer(path)
    w.y = 792 - PAGE_TOP

    w.text(LEFT, "TESTCASE,JANE Q", font="Helvetica-Bold", size=9.6)
    w.y += 14
    for line in [
        "DOB: 01/01/1980 Age: 45 Specimen: XX000000A Collected: 03/14/2025 08:15 Client #: 00000000",
        "Sex: F Fasting: Y Requisition: 0000000 Received: 03/14/2025 08:15 DOCTOR,SAMPLE",
        "Patient ID: 0000000 Report Status: FINAL Reported: 03/16/2025 06:40 EXAMPLE CLINIC",
    ]:
        w.text(LEFT, line, size=5.4)
        w.y += 7.2
    w.y += 20

    for title, rows in PANELS:
        if with_skipped and title == "HEMOGLOBIN A1c":
            _wide_table(w, *MICROSCOPIC)
            _comment_only_table(w, *CULTURE)
        w.need(60)
        w.text(LEFT, title, font="Helvetica-Bold", size=9.6)
        w.y += 20.5
        w.text(NAME_X, "Analyte", font="Helvetica-Bold")
        w.text(VALUE_RIGHT, "Value", font="Helvetica-Bold", right=True)
        w.y += ROW
        for analyte, value, out, ref, comment in rows:
            w.need(ROW * 2)
            w.text(NAME_X, analyte, font="Helvetica-Bold")
            w.text(VALUE_RIGHT, value, font="Helvetica-Bold",
                   color=RED if out else GREEN if value[0].isdigit() or value[0] == "<" else BLACK,
                   right=True)
            w.text(REF_X, f"Reference Range: {ref}", size=6.6)
            w.y += ROW if not comment else 11
            if comment:
                for line in comment.split("\n"):
                    w.text(NAME_X, line, font="Courier", size=7.2)
                    w.y += 9
                w.y += 6
        w.y += 12

    w.need(40)
    w.text(LEFT, "Performing Sites", font="Helvetica-Bold", size=7.8)
    w.y += 10
    w.text(LEFT, "XX Example Clinical Lab, 100 Sample St, Nowhere, ZZ 00000", size=6.0)
    w.save()
    return path


if __name__ == "__main__":
    print(build())
    print(build(OUT_SKIPPED, with_skipped=True))
