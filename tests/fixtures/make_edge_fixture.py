"""Build a made-up Quest patient report with the layouts real reports use
beyond the basic "TEST  value  Reference Range: ..." row.

Each case below copies a way Quest prints a row. All names and numbers are
invented.

    python tests/fixtures/make_edge_fixture.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from make_fixture import (  # noqa: E402
    BLACK,
    GREEN,
    LEFT,
    NAME_X,
    RED,
    REF_X,
    ROW,
    VALUE_RIGHT,
    Writer,
)

OUT = Path(__file__).parent / "patient_edge_cases.pdf"

# A comment line starting with this is printed in Quest's monospace font,
# which it uses for dashed tables.
MONO = "mono:"

# A row is (analyte, value, out_of_range, after_value, comment_lines).
# after_value is what follows the value on the same line: either
# "Reference Range: ..." or a bare unit.
PANELS = [
    ("LIPID PANEL WITH REFLEX TO DIRECT LDL", [
        ("CHOLESTEROL, TOTAL", "231 H", True, "Reference Range: <200 mg/dL", []),
        # The range is on the next line, not beside the value.
        ("LDL-CHOLESTEROL", "138 H", True, "mg/dL (calc)",
         ["Reference range: <100", "Desirable range <100 mg/dL for primary prevention;"]),
        ("NON HDL CHOLESTEROL", "160 H", True, "Reference Range: <130 mg/dL (calc)", []),
    ]),
    ("COMPREHENSIVE METABOLIC PANEL", [
        ("GLUCOSE", "88", False, "Reference Range: 65-99 mg/dL", []),
        # No result, only a note in the value column.
        ("BUN/CREATININE RATIO", "NOT APPLICABLE", False, "Reference Range: 6-22 (calc)", []),
        ("ALBUMIN", "4.6", False, "Reference Range: 3.6-5.1 g/dL", []),
    ]),
    ("PROTEIN ELECTROPHORESIS", [
        ("ALBUMIN", "5.0 H", True, "Reference Range: 3.8-4.8 g/dL", []),
        ("GAMMA GLOBULIN", "1.0", False, "Reference Range: 0.6-1.7 g/dL", []),
    ]),
    ("VITAMIN B1 (THIAMINE), SERUM/PLASMA, LC/MS/MS", [
        # The test name wraps onto a second bold line.
        ("VITAMIN B1 (THIAMINE), SERUM/PLASMA,|LC/MS/MS", "6 L", True,
         "Reference Range: 8-30 nmol/L", ["(Note)"]),
    ]),
    ("HEPATITIS C AB W/REFL TO HCV RNA, QN, PCR", [
        ("HEPATITIS C ANTIBODY", "NON-REACTIVE", False, "Reference Range: NON-REACTIVE", []),
        # A sub-result named only "INDEX".
        ("INDEX", "0.02", False, "Reference Range: <1.00", []),
    ]),
    ("CELIAC PANEL", [
        # A note row for the whole panel.
        ("INTERPRETATION", "SEE NOTE", False, "", ["No serological evidence of disease."]),
        # The range is in an interpretation table under the row.
        ("TISSUE TRANSGLUTAMINASE AB, IGA", "<1.0", False, "U/mL", [
            MONO + "Units Value       Interpretation",
            MONO + "-----------       --------------",
            MONO + "<15.0             Antibody not detected",
            MONO + "> or = 15.0       Antibody detected",
        ]),
        ("IMMUNOGLOBULIN A", "142", False, "Reference Range: 47-310 mg/dL", []),
    ]),
    ("APOLIPOPROTEIN EVALUATION", [
        # Flagged, with the range only in the comment below.
        ("APOLIPOPROTEIN B", "121 H", True, "mg/dL",
         ["Reference Range <90", "Risk Category:", "Optimal <90"]),
    ]),
    ("HS CRP", [
        # A risk table instead of a range: no range is read.
        ("HS CRP", "0.7", False, "mg/L", ["Reference Range", "Optimal <1.0"]),
    ]),
    ("COPPER - FREE, SERUM/PLASMA", [
        ("COPPER - FREE, SERUM/PLASMA", "None Detected", False, "mcg/L", []),
    ]),
    ("ALBUMIN, RANDOM URINE W/CREATININE", [
        ("ALBUMIN, URINE", "<0.2", False, "Reference Range: Reference Range mg/dL",
         ["Not established mg/dL"]),
    ]),
    ("ZINC", [
        # A test the lab hasn't finished when the report is issued: no result yet, and no range.
        ("ZINC", "IN PROGRESS", False, "", []),
    ]),
]

# Its panel name is printed at the bottom of page 1; the table starts on page 2.
CONTINUED = ("LIPOPROTEIN (a)", "<10", False, "nmol/L",
             ["Verified by repeat analysis.", "Reference Range <75", "Risk:"])


def _row(w: Writer, analyte, value, out, after, comments):
    w.need(ROW * (2 + len(comments)))
    names = analyte.split("|")
    w.text(NAME_X, names[0], font="Helvetica-Bold")
    color = RED if out else GREEN if value[:1].isdigit() or value[:1] == "<" else BLACK
    if value:
        w.text(VALUE_RIGHT, value, font="Helvetica-Bold", color=color, right=True)
    w.text(REF_X, after, size=6.6)
    for more in names[1:]:
        w.y += 10
        w.text(NAME_X, more, font="Helvetica-Bold", color=color)
    w.y += 11.5
    for line in comments:
        if line.startswith(MONO):
            w.text(NAME_X, line[len(MONO):], font="Courier", size=7.2)
            w.y += 7.8
        else:
            w.text(NAME_X, line, size=6.6)
            w.y += 9
    w.y += ROW - 11.5


def build(path: Path = OUT) -> Path:
    w = Writer(path)
    w.y = 792 - 738
    w.text(LEFT, "TESTCASE,JOHN Q", font="Helvetica-Bold", size=9.6)
    w.y += 14
    w.text(LEFT, "DOB: 01/01/1970 Age: 55 Specimen: XX000001B Collected: 06/02/2025 09:10 Client #: 00000000", size=5.4)
    w.y += 27
    for title, rows in PANELS:
        w.need(80)
        w.text(LEFT, title, font="Helvetica-Bold", size=9.6, color=RED if any(r[2] for r in rows) else BLACK)
        w.y += 20.5
        w.text(NAME_X, "Analyte", font="Helvetica-Bold")
        w.text(VALUE_RIGHT, "Value", font="Helvetica-Bold", right=True)
        w.y += ROW
        for row in rows:
            _row(w, *row)
        w.y += 12

    w.text(LEFT, CONTINUED[0], font="Helvetica-Bold", size=9.6)
    w.footer()
    w.c.showPage()
    w.page += 1
    w.y = 792 - 732
    w.text(NAME_X, "Analyte", font="Helvetica-Bold")
    w.text(VALUE_RIGHT, "Value", font="Helvetica-Bold", right=True)
    w.y += ROW
    _row(w, *CONTINUED)
    # Page 3: the same table goes on under a repeated header, with no panel name.
    w.footer()
    w.c.showPage()
    w.page += 1
    w.y = 792 - 732
    w.text(NAME_X, "Analyte", font="Helvetica-Bold")
    w.text(VALUE_RIGHT, "Value", font="Helvetica-Bold", right=True)
    w.y += ROW
    _row(w, "LIPOPROTEIN (a) REPEAT", "12", False, "Reference Range: <75 nmol/L", [])
    w.save()
    return path


if __name__ == "__main__":
    print(build())
