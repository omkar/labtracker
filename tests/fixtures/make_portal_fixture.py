"""Build a made-up printout of lab results from a records portal.

The layout copies how a portal prints Quest results: a column header on
every page ("Test | In Range | Out Of Range | Reference Range | Previous
Result | Date | Lab"), a bold panel line with the collection time in UTC,
values right-aligned in "In Range" or "Out Of Range", long names and ranges
wrapped onto a second line, and indented comments. After the printout comes
the lab's own report ("Appendix 1 [Enhanced PDF Report ...]"), which repeats
the results under a "Test Name" header with left-aligned values and the
collection time in local time.

All names, numbers and labels are invented.

    python tests/fixtures/make_portal_fixture.py
"""

from pathlib import Path

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

OUT = Path(__file__).parent / "portal_printout.pdf"
H = 792

# Printout columns: (label words, x) and value right edges.
TEST_X, NAME_X, COMMENT_X = 42, 46, 80
IN_RIGHT, OUT_RIGHT = 223, 298
REF_X, PREV_RIGHT, DATE_X, LAB_X = 330, 487, 495, 556

# Each panel: (name, rows). A row: (name lines, value, flag, ref lines, prev, comments).
# flag None means "In Range"; "H"/"L" means "Out Of Range".
PANELS = [
    ("LIPID PANEL, STANDARD", [
        (["CHOLESTEROL,", "TOTAL"], "182", None, ["<200 mg/dL"], None, []),
        (["LDL-CHOLESTEROL"], "131", "H", ["<100 mg/dL", "(calc)"], ("118.0", "H"), []),
        (["NON HDL", "CHOLESTEROL"], "140", "H", ["<130 mg/dL (calc)"], None,
         ["For patients with diabetes plus 1 major ASCVD risk", "factor, treating to a non-HDL-C goal is an option."]),
    ]),
    ("COMPREHENSIVE METABOLIC PANEL", [
        (["GLUCOSE"], "90", None, ["65-99 mg/dL"], ("95.0", None), ["Fasting reference interval"]),
        (["EGFR"], "98", None, ["> OR = 60 mL/min", "/1.73m2"], ("101.0", None), []),
        (["BUN/CREATININE", "RATIO"], "SEE NOTE:", None, ["6-22 (calc)"], None, []),
        (["ALT"], "58", "H", ["9-46 U/L"], ("61.0", "H"), []),
    ]),
    ("URINALYSIS, COMPLETE", [
        (["WBC"], "NONE SEEN", None, ["< OR = 5 /HPF"], None, []),
        (["BACTERIA"], "NONE SEEN", None, ["NONE SEEN /HPF"], None, []),
    ]),
    ("INSULIN", [
        (["INSULIN"], "22.4", "H", ["uIU/mL"], None,
         ["Reference Range < or = 18.4", "Risk: Optimal < or = 18.4"]),
    ]),
    ("LIPOPROTEIN (a)", [
        (["LIPOPROTEIN (a)"], "<10", None, ["nmol/L"], None, []),
    ]),
    ("ABO GROUP AND RH TYPE", [
        (["ABO GROUP"], "A", None, [], None, []),
        (["RH TYPE"], "RH(D) POSITIVE", None, [], None, []),
    ]),
]

# The lab's own report: same results, and one the printout left out.
APPENDIX = [
    ("LIPID PANEL, STANDARD", None, None, None),
    ("CHOLESTEROL, TOTAL", "182", None, "<200 mg/dL"),
    ("LDL-CHOLESTEROL", "131", "H", "<100 mg/dL (calc)"),
    ("NON HDL CHOLESTEROL", "140", "H", "<130 mg/dL (calc)"),
    ("GLUCOSE", "90", None, "65-99 mg/dL"),
    ("ALT", "58", "H", "9-46 U/L"),
    ("RH TYPE", "RH(D) POSITIVE", None, None),
    ("MAGNESIUM, RBC", "4.9", None, "4.0-6.4 mg/dL"),  # only in the appendix
]


class Writer:
    def __init__(self, path):
        self.c = canvas.Canvas(str(path), pagesize=letter)
        self.c.setTitle("Sample portal printout (made-up data)")
        self.pages = 0

    def t(self, x, y, s, bold=False, size=7.8, right=False):
        self.c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        (self.c.drawRightString if right else self.c.drawString)(x, H - y, s)

    def new_page(self, appendix=False):
        if self.pages:
            self.c.showPage()
        self.pages += 1
        if appendix:
            self.t(355, 10, f"Appendix 1 [Enhanced PDF Report XX000001A-1.pdf] - Page {self.pages - 2} of 1", bold=True, size=6)
            self.t(36, 110, "TESTCASE, SAM", bold=True)
            self.t(236, 148, "Collected: 03/17/2025 / 18:30 PDT", size=6.5)
            y = 227
            for x, label in [(43, "Test Name"), (248, "In Range"), (321, "Out Of Range"),
                             (406, "Reference Range"), (568, "Lab")]:
                self.t(x, y, label, bold=True)
            return y
        self.t(42, 40, "Sam Testcase   Example Records Printout   03/20/2025", size=7)
        self.t(42, 60, "PATIENT INFORMATION:", bold=True, size=7)
        self.t(206, 150, "Lab Ref #:", bold=True, size=7)
        y = 175
        # Value columns are headed by right-aligned labels, like their values.
        self.t(TEST_X, y, "Test", bold=True)
        self.t(IN_RIGHT, y, "In Range", bold=True, right=True)
        self.t(OUT_RIGHT, y, "Out Of Range", bold=True, right=True)
        for x, label in [(REF_X, "Reference Range"), (420, "Previous Result"), (511, "Date"), (550, "Lab")]:
            self.t(x, y, label, bold=True)
        self.t(42, 190, "FASTING:YES", size=7.8)
        return 210

    def footer(self, n):
        self.t(119, 700, "Printed from Example Records Network.", size=5.5)
        self.t(539, 770, f"Page {n} of 2", size=5.5)


def build(path: Path = OUT) -> Path:
    w = Writer(path)
    y = w.new_page()
    for i, (panel, rows) in enumerate(PANELS):
        if i == 3:  # a page break inside the printout
            w.footer(1)
            y = w.new_page()
        y += 18
        w.t(TEST_X, y, f"{panel} Collected: 03/18/2025 01:30 AM UTC Received: 03/18/2025 02:00 AM UTC", bold=True)
        for names, value, flag, refs, prev, comments in rows:
            y += 12.8
            top = y
            for j, name in enumerate(names):
                w.t(NAME_X, top + 11.3 * j, name, bold=bool(flag))
            if flag:
                w.t(OUT_RIGHT, top, value, bold=True, right=True)
                w.t(OUT_RIGHT + 7, top, flag, bold=True)
            else:
                w.t(IN_RIGHT, top, value, right=True)
            for j, ref in enumerate(refs):
                w.t(REF_X, top + 11.3 * j, ref)
            if prev:
                w.t(PREV_RIGHT, top, prev[0], bold=bool(prev[1]), right=True)
                if prev[1]:
                    w.t(PREV_RIGHT + 2, top, prev[1], bold=True)
                w.t(DATE_X, top, "01/02/2025")
            w.t(LAB_X, top, "XA")
            y = top + 11.3 * (max(len(names), len(refs)) - 1)
            for c in comments:
                y += 10.7
                w.t(COMMENT_X, y, c)
    y += 30
    w.t(42, y, "Range Flags Legend: H - Above high normal; L - Below low normal", size=7)
    w.footer(2)

    y = w.new_page(appendix=True)
    for name, value, flag, ref in APPENDIX:
        y += 9.7
        if value is None:
            w.t(43, y, name)  # a panel heading
            continue
        w.t(53 if APPENDIX.index((name, value, flag, ref)) < 6 else 43, y, name)
        w.t(321 if flag else 248, y, f"{value} {flag}" if flag else value)
        if ref:
            w.t(406, y, ref)
        w.t(568, y, "XA")
    w.t(32, 761, "CLIENT SERVICES: 000.000.0000 SPECIMEN: XX000001A PAGE 1 OF 1", size=6)
    w.c.save()
    return path


if __name__ == "__main__":
    print(build())
