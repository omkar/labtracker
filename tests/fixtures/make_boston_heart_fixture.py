"""Build a made-up report in the layout of a Boston Heart Diagnostics report.

Results sit in tier columns ("Optimal / Borderline / Increased Risk", "Low /
Normal / High", or population thirds "Low / Mid / High"), with each tier's
range printed under the value and the value's tier in bold. Two tables share
the first page side by side, a header starts a new table partway down, names
wrap around their value, and a test name has a subscript. Under the right
table is the Cholesterol Balance table: each marker has a bar in three parts,
split at two printed numbers, with the part its value is in filled, and two
values beside it (normalized and absolute). The last page is a plain summary
table, which is not read.

Every name and number is invented. No logo or branding.

    python tests/fixtures/make_boston_heart_fixture.py
"""

from pathlib import Path

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

OUT = Path(__file__).parent / "boston_heart_report.pdf"
H = 792
NAME = "Helvetica-Bold"
VALUE = "Helvetica-Bold"
LIGHT = "Helvetica"

OPTIMAL = ("Optimal", "Borderline", "Increased")
NORMAL = ("Low", "Normal", "High")
THIRDS = ("Low", "Mid", "High")

# (names above value, name on the value line, names below, value, value tier,
#  three ranges, unit, subscript)
LEFT = [
    ("section", "Lipids and Apolipoproteins"),
    ([], "Total Cholesterol", [], "232", 1, ("<200", "200-240", ">240"), "mg/dL", None),
    ([], "HDL-C", [], "38", 2, (">50", "40-50", "<40"), "mg/dL", None),
    ([], "Lp(a)", [], "<10.00", 0, ("<30", "30-50", ">50"), "mg/dL", None),
    ([], "ApoB", [], "96", 1, ("<80", "80-120", ">120"), "mg/dL", None),
    ([], "Alkaline", ["Phosphatase"], "61", 0, ("<130", "130-200", ">200"), "U/L", None),
]
RIGHT = [
    ("section", "Chemistry Tests"),
    ("header", NORMAL),
    ([], "Sodium", [], "141", 1, ("<135", "135-146", ">146"), "mmol/L", None),
    ([], "CO", [], "24", 1, ("<20", "20-31", ">31"), "mmol/L", "2"),
    ("header", THIRDS),
    (["Omega-6 FA"], None, ["Index"], "44.1", 2, ("<39.0", "39.0-43.0", ">43.0"), "%", None),
    ("header", OPTIMAL),  # partway down, the tiers change back
    ([], "Homocysteine", [], "9.1", 0, ("<10", "10-14", ">14"), "µmol/L", None),
    # Two values per test, outside the Cholesterol Balance table: not a table this reader knows.
    ("two", "Other Marker", "150", "3.9"),
]
RED, YELLOW, GREEN = (0.854, 0.129, 0.156), (1.0, 0.87, 0.09), (0.423, 0.584, 0.235)
# (group line or None, marker, normalized value, absolute value, the bar's two splits, filled part)
BALANCE = [
    ("Production Markers: HIGH", "Lathosterol", "176", "4.3", ("85", "125"), 2),
    (None, "Desmosterol", "71", "1.9", ("65", "75"), 1),
    ("Absorption Markers: BORDERLINE", "Beta-sitosterol", "132", "3.4", ("115", "155"), 1),
    (None, "Campesterol", "151", "3.8", ("170", "230"), 0),
]


class Writer:
    def __init__(self, path):
        self.c = canvas.Canvas(str(path), pagesize=letter)
        self.c.setTitle("Sample tiered report (made-up data)")

    def t(self, x, y, s, font=LIGHT, size=9, right=False):
        self.c.setFont(font, size)
        (self.c.drawRightString if right else self.c.drawString)(x, H - y, s)


def header(w, x0, y, tiers, with_name=True):
    if with_name:
        w.t(x0, y, "Test Name", NAME, 9)
    xs = [x0 + 96, x0 + 134, x0 + 172]
    for x, label in zip(xs, tiers, strict=True):
        w.t(x, y, label, size=7)
    if not with_name:
        return xs  # a tier line partway down a table: only the tier names
    if tiers == OPTIMAL:
        w.t(x0 + 208, y, "Risk", size=7)
    w.t(x0 + 226, y, "Footnotes", size=7)
    w.t(x0 + 262, y, "Previous", size=7)
    return xs


def table(w, x0, y, rows, tiers=OPTIMAL):
    xs = header(w, x0, y, tiers)
    name_right = x0 + 88
    y += 22
    for row in rows:
        if row[0] == "section":
            w.t(x0 - 1, y, row[1], NAME, 14)
            y += 18
            continue
        if row[0] == "header":
            xs = header(w, x0, y, row[1], with_name=False)
            y += 16
            continue
        if row[0] == "two":
            w.t(name_right, y, row[1], NAME, 10, right=True)
            w.t(x0 + 140, y, row[2], VALUE, 10)
            w.t(x0 + 178, y, row[3], VALUE, 10)
            y += 28
            continue
        above, name, below, value, tier, ranges, unit, sub = row
        for i, n in enumerate(above):
            w.t(name_right, y - 7 * (len(above) - i), n, NAME, 10, right=True)
        if name:
            w.t(name_right, y, name, NAME, 10, right=True)
        if sub:
            w.t(name_right, y + 6, sub, NAME, 6)
        w.t(xs[tier] + 4, y, value, VALUE, 10)
        w.t(x0 + 228, y, "9", LIGHT, 8)  # a footnote mark
        for i, n in enumerate(below):
            w.t(name_right, y + 7 * (i + 1), n, NAME, 10, right=True)
        y += 14 + 7 * len(below)
        for i, (x, r) in enumerate(zip(xs, ranges, strict=True)):
            w.t(x, y, r, VALUE if i == tier else LIGHT, 8)
        w.t(xs[2] + 24, y, unit, VALUE if tier == 2 else LIGHT, 8)
        y += 14
    return y


def balance(w, x0, y):
    """The Cholesterol Balance table, under a table at x0."""
    w.t(x0 - 1, y, "Cholesterol Balance Test", NAME, 14)
    y += 15
    w.t(x0, y, "Normalized Value (µmol x 100/mmol of Total Cholesterol)")
    y += 10
    w.t(x0, y, "Absolute Value (mg/L)")
    # The two column labels are printed touching, each over a "Value".
    w.t(x0 + 229, y, "Normalized", right=True)
    w.t(x0 + 229, y, "Absolute")
    w.t(x0 + 202, y + 8, "Value")
    w.t(x0 + 236, y + 8, "Value")
    y += 12
    edges = [x0 + 57, x0 + 105, x0 + 153, x0 + 200]  # the bar, in three parts
    for group, name, normalized, absolute, splits, part in BALANCE:
        if group:
            w.t(x0, y, group, NAME)
            y += 13
        w.t(x0, y, name, NAME)
        w.c.setFillColorRGB(*(GREEN, YELLOW, RED)[part])
        w.c.rect(edges[part], H - y - 1, edges[part + 1] - edges[part], 8, stroke=0, fill=1)
        w.c.setFillColorRGB(0, 0, 0)
        for x in edges:  # the bar's outline is lines, not a box
            w.c.line(x, H - y - 1, x, H - y + 7)
        w.c.line(edges[0], H - y + 7, edges[3], H - y + 7)
        w.c.line(edges[0], H - y - 1, edges[3], H - y - 1)
        w.t(x0 + 217, y, normalized, NAME, right=True)
        w.t(x0 + 239, y, absolute, NAME)
        for x, split in zip(edges[1:3], splits, strict=True):
            w.t(x + 5, y + 9, split, right=True)
        y += 20
    w.t(x0, y, "Cholesterol Balance Score (Production/Absorption)", NAME)
    w.t(x0 + 239, y, "1.3", NAME)
    y += 12
    w.t(x0, y, "Over Absorber", NAME)
    w.t(x0 + 207, y, "Over Producer")
    for x, tick in zip((x0 + 51, x0 + 99, x0 + 147), ("0.2", "0.5", "1.1"), strict=True):
        w.t(x, y + 9, tick)
    y += 20
    w.t(x0, y, "Interpretation: Increased amounts of Lathosterol and 2 other markers may")
    w.t(x0, y + 8, "indicate an increased cellular production of cholesterol.")


def build(path: Path = OUT) -> Path:
    w = Writer(path)
    w.t(431, 29, "AMENDED REPORT 01.02.2025", size=8)
    w.t(34, 74, "Name: TESTCASE, ALEX", size=8)
    w.t(413, 106, "Collection Date & Time: 01.02.2025 08:00 AM", size=8)
    table(w, 17, 139, LEFT)
    y = table(w, 318, 139, RIGHT, tiers=OPTIMAL)
    balance(w, 318, y + 4)
    w.t(16, 700, "Example lab footer, page 1 of 2", size=7)
    w.c.showPage()
    # The summary table, with a date instead of tiers.
    w.t(17, 117, "Test Name", NAME, 9)
    w.t(220, 117, "01.02.2025", size=9)
    w.t(217, 125, "(Most Recent)", size=9)
    for i, (n, v) in enumerate([("Total Cholesterol", "232"), ("HDL-C", "38")]):
        w.t(30, 150 + 14 * i, n, NAME, 10)
        w.t(220, 150 + 14 * i, v, VALUE, 10)
    w.c.save()
    return path


if __name__ == "__main__":
    print(build())
