"""Build made-up scanned lab reports for the OCR reader's tests.

Each page is a black-and-white picture with no text layer, like a fax or a
scan, so the parser has to read it with OCR. The layouts:

- scan_quest.pdf: an older Quest printout, faxed. Columns "Test Name /
  In Range / Out of Range / Reference Range / Lab", a monospace font, and
  a fax's coarse vertical resolution.
- scan_labcorp.pdf: a LabCorp report, scanned at 300 dpi. Columns
  "TESTS / RESULT / FLAG / UNITS / REFERENCE INTERVAL / LAB" in a ruled
  box, and one value circled in pen.
- scan_quest_2010.pdf: the same Quest layout as a 2010 fax laid it out,
  with made-up results: a panel heading with its lab code that
  runs onto a second line, a ratio printed as NOT APPLICABLE, a second page
  whose table header is only "Test Name ... Lab", and an "End of Report"
  footer.
- scan_quest_2006.pdf: the same Quest layout as a 2006 printout scanned
  from paper: the page sits 2 degrees askew, and its out-of-range row is
  shaded, which the fax prints as a field of dots.
- scan_heartlab.pdf: a 2006 Berkeley HeartLab report, faxed. Its results
  are in ruled grids, each value in the column of its category (Normal,
  Intermediate, At Risk; Normal, Abnormal), its cell shaded light gray or,
  at risk, dark gray with the value in white. The second page lists the
  lipid subclasses in grids with no header, and repeats some page 1 rows.
  Its column headers are harder to read than the original's on purpose:
  "Normal" sits level with the second line of the headers beside it, and
  the bold "Normal" and "Abnormal" run together, so the reader has to
  know a column by its place.

Every name, ID and value is invented. The last three copy the layouts of
real reports, with made-up results in them. No branding.

Run from the repo root (needs the DejaVu fonts, Liberation Mono and Carlito):
    python tests/fixtures/make_scan_fixture.py
"""

import re
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

HERE = Path(__file__).parent
FONTS = Path("/usr/share/fonts/truetype")
QUEST_FONT = FONTS / "dejavu/DejaVuSansMono.ttf"
QUEST_BOLD = FONTS / "dejavu/DejaVuSansMono-Bold.ttf"  # a printout's heavier strokes
LABCORP_FONT = FONTS / "liberation/LiberationMono-Regular.ttf"
LABCORP_BOLD = FONTS / "liberation/LiberationMono-Bold.ttf"

PAGE_W, PAGE_H = 612, 792  # points


class Page:
    """A white page drawn at dpi, with text placed in points from the top left."""

    def __init__(self, dpi: int):
        self.k = dpi / 72
        self.img = Image.new("L", (round(PAGE_W * self.k), round(PAGE_H * self.k)), 255)
        self.draw = ImageDraw.Draw(self.img)
        self.shaded = Image.new("L", self.img.size, 0)  # where the page is printed gray
        # A grid's cells, printed light or dark gray, and white print over the dark.
        self.light = Image.new("L", self.img.size, 0)
        self.dark = Image.new("L", self.img.size, 0)
        self.white = Image.new("L", self.img.size, 0)

    def font(self, path: Path, points: float) -> ImageFont.FreeTypeFont:
        return ImageFont.truetype(str(path), round(points * self.k))

    def text(self, x: float, y: float, s: str, font: ImageFont.FreeTypeFont) -> None:
        self.draw.text((x * self.k, y * self.k), s, font=font, fill=0)

    def rect(self, x0: float, y0: float, x1: float, y1: float) -> None:
        self.draw.rectangle([x0 * self.k, y0 * self.k, x1 * self.k, y1 * self.k], outline=0, width=2)

    def ellipse(self, x0: float, y0: float, x1: float, y1: float) -> None:
        self.draw.ellipse([x0 * self.k, y0 * self.k, x1 * self.k, y1 * self.k], outline=0, width=3)

    def shade(self, x0: float, y0: float, x1: float, y1: float) -> None:
        """Print a band gray, behind what is printed over it."""
        ImageDraw.Draw(self.shaded).rectangle([x0 * self.k, y0 * self.k, x1 * self.k, y1 * self.k], fill=255)

    def bitmap(self, rows_per_inch: float | None = None, tilt: float = 0.0) -> Image.Image:
        """The page in black and white, as a fax sends it.

        tilt turns the page counterclockwise, in degrees, as paper sits askew
        in a scanner. A fax prints gray as dots on its own grid of pixels, so
        the dots of a shaded band run level however the band is tilted.
        """
        img, shaded = self.img, self.shaded
        if tilt:
            img = img.rotate(tilt, resample=Image.Resampling.BICUBIC, fillcolor=255)
            shaded = shaded.rotate(tilt, resample=Image.Resampling.NEAREST, fillcolor=0)
        img = img.point(lambda v: 0 if v < 160 else 255)
        if rows_per_inch:  # a fax's coarse vertical resolution
            size = (img.width, round(PAGE_H / 72 * rows_per_inch))
            img = img.resize(size, Image.Resampling.NEAREST)
            shaded = shaded.resize(size, Image.Resampling.NEAREST)
        if shaded.getbbox():
            img = ImageChops.darker(img, Image.composite(_dots(img.size), Image.new("L", img.size, 255), shaded))
        white = Image.new("L", img.size, 255)
        for mask, pattern in ((self.light, _sparse), (self.dark, _checker)):
            if mask.getbbox():
                img = ImageChops.darker(img, Image.composite(pattern(img.size), white, mask))
        if self.white.getbbox():
            img = ImageChops.lighter(img, self.white.point(lambda v: 255 if v > 96 else 0))
        return img.convert("1")

    def line(self, x0: float, y0: float, x1: float, y1: float) -> None:
        self.draw.line([x0 * self.k, y0 * self.k, x1 * self.k, y1 * self.k], fill=0, width=2)

    def centered(self, x0: float, x1: float, y: float, s: str, font: ImageFont.FreeTypeFont,
                 on: str | None = None) -> None:
        """Text centred between x0 and x1, its top at y: on a light or dark gray, in white on the dark."""
        width = self.draw.textlength(s, font=font) / self.k
        x = (x0 + x1 - width) / 2
        if on == "dark":
            ImageDraw.Draw(self.white).text((x * self.k, y * self.k), s, font=font, fill=255)
        else:
            self.text(x, y, s, font)

    def gray(self, x0: float, y0: float, x1: float, y1: float, shade: str) -> None:
        """A cell printed light or dark gray."""
        mask = self.light if shade == "light" else self.dark
        ImageDraw.Draw(mask).rectangle([x0 * self.k, y0 * self.k, x1 * self.k, y1 * self.k], fill=255)


def _dots(size: tuple[int, int]) -> Image.Image:
    """A fax's gray: dots 2 pixels across, 5 apart, shifted on every other row."""
    w, h = size
    rows = [bytes(0 if (x + 2 * (y % 2)) % 5 < 2 else 255 for x in range(w)) for y in (0, 1)]
    return Image.frombytes("L", size, (rows[0] + rows[1]) * (h // 2) + (rows[0] if h % 2 else b""))


def _sparse(size: tuple[int, int]) -> Image.Image:
    """A fax's light gray: lone dots, on every fourth or fifth row, 4 or 8 pixels apart."""
    w, h = size
    rows = [bytes(0 if x % 8 == 4 else 255 for x in range(w)),
            bytes(0 if x % 4 == 0 and x % 12 != 8 else 255 for x in range(w))]
    blank = bytes([255]) * w
    return Image.frombytes("L", size, b"".join(rows[y % 9 == 7] if y % 9 in (2, 7) else blank for y in range(h)))


def _checker(size: tuple[int, int]) -> Image.Image:
    """A fax's dark gray: every other pixel, as a checkerboard."""
    w, h = size
    rows = [bytes(0 if (x + y) % 2 == 0 else 255 for x in range(w)) for y in (0, 1)]
    return Image.frombytes("L", size, (rows[0] + rows[1]) * (h // 2) + (rows[0] if h % 2 else b""))


def save(path: Path, pages: list[Image.Image], title: str = "Scanned lab report (made-up data)") -> Path:
    c = canvas.Canvas(str(path), pagesize=(PAGE_W, PAGE_H))
    c.setTitle(title)
    for img in pages:
        c.drawImage(ImageReader(img), 0, 0, width=PAGE_W, height=PAGE_H)
        c.showPage()
    c.save()
    return path


# --- Quest, faxed ----------------------------------------------------------

Q_ROW = 12.0
Q_NAME, Q_IN, Q_OUT, Q_FLAG, Q_REF, Q_LAB = 50, 245, 311, 362, 396, 553

QUEST_PAGE_1 = [
    # (kind, name or text, in-range value, out-of-range value, flag, reference)
    ("heading", "LIPID PANEL"),
    ("row", "  CHOLESTEROL, TOTAL", "", "236", "H", "125-200 mg/dL"),
    ("row", "  HDL CHOLESTEROL", "61", "", "", "> OR = 40 mg/dL"),
    ("row", "  TRIGLYCERIDES", "84", "", "", "<150 mg/dL"),
    ("row", "  LDL-CHOLESTEROL", "", "158", "H", "<130 mg/dL (calc)"),
    ("comment", "Desirable range <100 mg/dL for patients with CHD or"),
    ("comment", "diabetes and <70 mg/dL for diabetic patients."),
    ("blank",),
    ("row", "  CHOL/HDLC RATIO", "3.9", "", "", "< OR = 5.0 (calc)"),
    ("blank",),
    ("row", "HEMOGLOBIN A1c", "", "5.9", "H", "<5.7 % of total Hgb"),
    ("indented", "<5.7       Decreased risk of diabetes"),
    ("indented", "5.7-6.4    Increased risk of diabetes"),
    ("blank",),
    ("heading", "HEPATIC FUNCTION PANEL"),
    ("row", "  PROTEIN, TOTAL", "7.1", "", "", "6.2-8.3 g/dL"),
    ("row", "  ALBUMIN", "4.6", "", "", "3.6-5.1 g/dL"),
    ("row", "  BILIRUBIN, TOTAL", "0.8", "", "", "0.2-1.2 mg/dL"),
    ("row", "  AST", "31", "", "", "10-40 U/L"),
    ("row", "  ALT", "", "52", "H", "9-46 U/L"),
    ("blank",),
    ("row", "* C-REACTIVE PROTEIN", "0.21", "", "", "<0.80 mg/dL"),
]
QUEST_PAGE_2 = [
    ("row", "TSH", "1.84", "", "", "0.40-4.50 mIU/L"),
    ("blank",),
    ("text", "PERFORMING LABORATORY INFORMATION"),
    ("text", "XX EXAMPLE CLINICAL LAB, 100 SAMPLE ST, NOWHERE, ZZ 00000"),
]


def _quest_page(lines, number: int, *, collected: str = "03/14/2011  08:15 PT",
                reported: str = "03/15/2011  07:32 PT", short_header: bool = False,
                footer: str = "Continued on Page 2",
                note: str = "This page is a made-up test fixture.", tilt: float = 0.0,
                bold: bool = False) -> Image.Image:
    p = Page(dpi=204)
    font = p.font(QUEST_BOLD if bold else QUEST_FONT, 9.5)
    small = p.font(QUEST_FONT, 7)
    p.text(50, 40, "EXAMPLE LAB REPORT", font)
    p.text(243, 54, "TESTCASE,JANE Q", font)
    p.text(35, 90, f"COLLECTED:  {collected}", font)
    p.text(35, 102, f"REPORTED:   {reported}", font)
    y = 137.0
    # Later pages of the 2010 layout head the table with these two only.
    header = [(Q_NAME, "Test Name"), (Q_LAB, "Lab")] if short_header else [
        (Q_NAME, "Test Name"), (Q_IN, "In Range"), (Q_OUT, "Out of Range"),
        (Q_REF, "Reference Range"), (Q_LAB, "Lab")]
    for x, label in header:
        p.text(x, y, label, font)
    y += Q_ROW * 2
    for line in lines:
        kind = line[0]
        if kind == "heading":
            p.text(Q_NAME, y, line[1], font)
            if len(line) > 2:  # the lab code, printed on the heading's line
                p.text(Q_LAB, y, line[2], font)
        elif kind in ("row", "shaded"):
            _, name, inr, outr, flag, ref = line
            if kind == "shaded":  # printed over a gray band
                p.shade(35, y - Q_ROW * 0.1, 580, y + Q_ROW * 0.95)
            p.text(Q_NAME, y, name, font)
            if inr:
                p.text(Q_IN, y, inr, font)
            if outr:
                p.text(Q_OUT, y, outr, font)
                p.text(Q_FLAG, y, flag, font)
            p.text(Q_REF, y, ref, font)
            p.text(Q_LAB, y, "XX", font)
        elif kind == "comment":
            p.text(Q_NAME + 40, y, line[1], font)
        elif kind == "indented":
            p.text(Q_IN - 60, y, line[1], font)
        elif kind == "text":
            p.text(35, y, line[1], font)
        y += Q_ROW
    p.text(35, 725, f"TESTCASE,JANE Q - XX000000A     Page {number} - {footer}", small)
    p.text(35, 745, note, small)
    return p.bitmap(rows_per_inch=98, tilt=tilt)


def build_quest(path: Path = HERE / "scan_quest.pdf") -> Path:
    return save(path, [_quest_page(QUEST_PAGE_1, 1), _quest_page(QUEST_PAGE_2, 2)])


# Made-up results, laid out as a 2010 Quest fax printed them.
QUEST_2010_PAGE_1 = [
    ("heading", "LIPID PANEL"),
    ("row", "  CHOLESTEROL, TOTAL", "", "236", "H", "125-200 mg/dL"),
    ("row", "  HDL CHOLESTEROL", "47", "", "", "> OR = 40 mg/dL"),
    ("row", "  TRIGLYCERIDES", "", "208", "H", "<150 mg/dL"),
    ("row", "  LDL-CHOLESTEROL", "", "149", "H", "<130 mg/dL (calc)"),
    ("blank",),
    ("row", "  CHOL/HDLC RATIO", "", "5.2", "H", "< OR = 5.0 (calc)"),
    ("blank",),
    ("heading", "COMPREHENSIVE METABOLIC", "XX"),
    ("heading", "  PANEL W/EGFR"),
    ("row", "  GLUCOSE", "91", "", "", "65-99 mg/dL"),
    ("row", "  UREA NITROGEN (BUN)", "17", "", "", "7-25 mg/dL"),
    ("row", "  CREATININE", "0.86", "", "", "0.79-1.33 mg/dL"),
    ("row", "  BUN/CREATININE RATIO", "NOT APPLICABLE", "", "", "6-22 (calc)"),
    ("row", "  SODIUM", "139", "", "", "135-146 mmol/L"),
]
QUEST_2010_PAGE_2 = [
    ("row", "  ALT", "", "74", "H", "9-60 U/L"),
    ("row", "HEMOGLOBIN A1c", "5.4", "", "", "% of total Hgb"),
    ("blank",),
    ("row", "TSH, 3RD GENERATION", "1.37", "", "", "0.40-4.50 mIU/L"),
    ("blank",),
    ("heading", "CBC (INCLUDES DIFF/PLT)", "XX"),
    ("row", "  WHITE BLOOD CELL COUNT", "6.3", "", "", "3.8-10.8 Thousand/uL"),
    ("row", "  PLATELET COUNT", "241", "", "", "140-400 Thousand/uL"),
]


def build_quest_2010(path: Path = HERE / "scan_quest_2010.pdf") -> Path:
    dates = {"collected": "05/18/2010  07:40 PT", "reported": "05/19/2010  07:36 PT",
             "note": "This page is a test fixture: made-up results."}
    return save(path, [
        _quest_page(QUEST_2010_PAGE_1, 1, **dates),
        _quest_page(QUEST_2010_PAGE_2, 2, short_header=True, footer="End of Report", **dates),
    ], title="Scanned lab report (test fixture: made-up results)")


# Made-up results, laid out as a 2006 Quest printout printed them.
QUEST_2006_PAGE_1 = [
    ("heading", "LIPID PANEL"),
    ("row", "  TRIGLYCERIDES", "88", "", "", "<150 mg/dL"),
    ("shaded", "  CHOLESTEROL, TOTAL", "", "207", "H", "<200 mg/dL"),
    ("row", "  HDL CHOLESTEROL", "58", "", "", "> OR = 40 mg/dL"),
    ("row", "  LDL-CHOLESTEROL", "127", "", "", "<130 mg/dL (calc)"),
    ("blank",),
    ("comment", "DESIRABLE RANGE <100 MG/DL FOR PATIENTS WITH CHD OR"),
    ("comment", "DIABETES AND <70 MG/DL FOR DIABETIC PATIENTS WITH"),
    ("comment", "KNOWN HEART DISEASE."),
    ("blank",),
    ("row", "  CHOL/HDLC RATIO", "3.6", "", "", "<5.0 (calc)"),
    ("blank",),
    ("heading", "COMPREHENSIVE METABOLIC", "XX"),
    ("heading", "  PANEL W/EGFR"),
    ("row", "  GLUCOSE", "89", "", "", "65-99 mg/dL"),
    ("row", "  UREA NITROGEN (BUN)", "12", "", "", "7-25 mg/dL"),
    ("row", "  CREATININE", "0.9", "", "", "0.5-1.4 mg/dL"),
    ("row", "  GFR ESTIMATED", ">60", "", "", "> OR = 60 mL/min/1.73m2"),
    ("row", "  BUN/CREATININE RATIO", "13", "", "", "6-25 (calc)"),
    ("row", "  SODIUM", "142", "", "", "135-146 mmol/L"),
    ("row", "  POTASSIUM", "4.3", "", "", "3.5-5.3 mmol/L"),
    ("row", "  CHLORIDE", "104", "", "", "98-110 mmol/L"),
    ("row", "  CARBON DIOXIDE", "26", "", "", "21-33 mmol/L"),
    ("row", "  CALCIUM", "9.6", "", "", "8.5-10.4 mg/dL"),
    ("row", "  PROTEIN, TOTAL", "7.2", "", "", "6.0-8.3 g/dL"),
    ("row", "  ALBUMIN", "4.5", "", "", "3.7-5.1 g/dL"),
]


def build_quest_2006(path: Path = HERE / "scan_quest_2006.pdf") -> Path:
    return save(path, [_quest_page(
        QUEST_2006_PAGE_1, 1, collected="11/14/2006  08:32 PT", reported="11/15/2006  07:19 PT",
        footer="Continued on Page 2", note="This page is a test fixture: made-up results.",
        tilt=2.0, bold=True,
    )], title="Scanned lab report (test fixture: made-up results)")


# --- LabCorp, scanned --------------------------------------------------------

L_ROW = 10.8
L_NAME, L_RESULT_RIGHT, L_FLAG, L_UNIT, L_REF, L_LAB = 74, 296, 318, 382, 450, 542

LABCORP_PAGE_1 = [
    ("heading", "CBC With Differential/Platelet"),
    ("row", "WBC", "6.1", "", "x10E3/uL", "4.0 - 10.5"),
    ("row", "Hemoglobin", "13.9", "", "g/dL", "12.6 - 17.7"),
    ("row", "Platelets", "264", "", "x10E3/uL", "140 - 415"),
    ("row", "Neutrophils (Absolute)", "3.4", "", "x10E3/uL", "1.4 - 7.0"),
    ("heading", "Comp. Metabolic Panel (14)"),
    ("row", "Glucose, Serum", "104", "High", "mg/dL", "65 - 99"),
    ("row", "Creatinine, Serum", "0.88", "", "mg/dL", "0.76 - 1.27"),
    ("row", "Sodium, Serum", "141", "", "mmol/L", "134 - 144"),
    ("row", "ALT (SGPT)", "58", "High", "IU/L", "0 - 55"),
    ("prose", "**Effective in the future the reference interval**"),
    ("prose", "for ALT (SGPT) will be changing."),
    ("heading", "Lipid Panel"),
    ("row", "Cholesterol, Total", "201", "High", "mg/dL", "100 - 199"),
    ("row", "HDL Cholesterol", "52", "", "mg/dL", ">39"),
    ("comment", "Comment"),
    ("prose", "According to guidelines, HDL-C >59 mg/dL is considered a"),
    ("prose", "negative risk factor for CHD."),
    ("top", "TSH", "2.150", "", "uIU/mL", "0.450 - 4.500"),
]


def build_labcorp(path: Path = HERE / "scan_labcorp.pdf") -> Path:
    p = Page(dpi=300)
    font = p.font(LABCORP_FONT, 10)
    bold = p.font(LABCORP_BOLD, 10)
    small = p.font(LABCORP_FONT, 7)
    p.text(66, 40, "Example Laboratory", bold)
    p.text(66, 60, "TESTCASE, JANE", font)
    p.rect(66, 96, 560, 124)
    for x, label in [(70, "Date and Time Collected"), (220, "Date Entered"), (330, "Date Reported")]:
        p.text(x, 98, label, small)
    p.text(74, 110, "10/23/12 06:37", font)
    p.text(220, 110, "10/23/12", font)
    p.text(330, 110, "10/25/12 09:27ET", font)
    p.rect(66, 140, 560, 154)
    header = p.font(LABCORP_BOLD, 8)
    for x, label in [(131, "TESTS"), (246, "RESULT"), (315, "FLAG"), (379, "UNITS"),
                     (434, "REFERENCE INTERVAL"), (540, "LAB")]:
        p.text(x, 143, label, header)
    y = 160.0
    for line in LABCORP_PAGE_1:
        kind = line[0]
        if kind == "heading":
            p.text(L_NAME - 8, y, line[1], bold)
        elif kind in ("row", "top"):
            _, name, value, flag, unit, ref = line
            f = bold if flag else font
            p.text(L_NAME if kind == "row" else L_NAME - 8, y, name, f)
            width = p.draw.textlength(value, font=f) / p.k
            p.text(L_RESULT_RIGHT - width, y, value, f)
            if flag:
                p.text(L_FLAG, y, flag, f)
            p.text(L_UNIT, y, unit, f)
            p.text(L_REF, y, ref, f)
            p.text(L_LAB, y, "01", f)
            if name == "Sodium, Serum":  # a value circled in pen
                p.ellipse(L_RESULT_RIGHT - 34, y - 2.5, L_RESULT_RIGHT + 12, y + 10.5)
        elif kind == "comment":
            p.text(L_NAME, y, line[1], font)
            p.text(L_LAB, y, "01", font)
        elif kind == "prose":
            p.text(L_NAME + 20, y, line[1], font)
        y += L_ROW
    p.text(66, 700, "10/25/12 09:27 ET     FINAL REPORT     Page 1 of 1", small)
    p.text(66, 712, "This page is a made-up test fixture.", small)
    return save(path, [p.bitmap()])

# --- Berkeley HeartLab, faxed ------------------------------------------------

SANS = FONTS / "dejavu/DejaVuSans.ttf"
SANS_BOLD = FONTS / "dejavu/DejaVuSans-Bold.ttf"
SERIF = FONTS / "dejavu/DejaVuSerif.ttf"
SERIF_BOLD = FONTS / "dejavu/DejaVuSerif-Bold.ttf"
NARROW = FONTS / "crosextra/Carlito-Regular.ttf"  # the report's small print is condensed
NARROW_BOLD = FONTS / "crosextra/Carlito-Bold.ttf"

# A grid's header: each column's lines, over it.
HL_RISK = [["Normal"], ["Inter-", "mediate"], ["At", "Risk"], ["Last", "Visit"], ["Alert", "Value"]]
HL_LIPID_HEADER = HL_RISK + [["ATP III", "Goal"], ["Reference", "Range*"]]
HL_MARKER_HEADER = HL_RISK + [["BHL+", "Goal"], ["Reference", "Range**"]]
HL_CHEM_HEADER = [["Normal"], ["Abnormal"], ["Last", "Visit"], ["Reference", "Range"]]

# Rows of the graded grids: (name's lines, the value's column, the value,
# then the other columns' text). Column 0 is Normal; At Risk and Abnormal
# print the value white on dark gray. Made-up results; the Last Visit value
# is there to show that it isn't taken as this report's.
HL_LIPIDS = [
    (["Total Cholesterol", "(mg/dL)"], 1, "231", ["221", ">=200", "<200", "136 - 225"]),
    (["LDL-C (mg/dL)"], 2, "149", ["", ">=100", "<100", "64 - 147"]),
    (["HDL-C (mg/dL)"], 0, "54", ["", "<40", ">=40", "32 - 63"]),
    (["Triglycerides", "(mg/dL)"], 0, "131", ["", ">=150", "<150", "59 - 233"]),
]
HL_MARKERS = [
    (["IIIa+b (%)"], 0, "13.80", ["", ">=20", "<=15", "13.6 - 43.0*"]),
    (["LDL IVb (%)"], 1, "6.4", ["", ">=10", "<=5", "1.7 - 9.8*"]),
    (["HDL2b (%)"], 0, "24", ["", "<10", ">20", "7 - 30*"]),
    (["Apo B (mg/dL)"], 2, "124", ["", ">120", "<60", "60 - 140"]),
    (["Lp(a), Extended", "Range (mg/dL)"], 0, "18", ["", ">=30", "<30", "0 - 30"]),
    (["Homocysteine", "(µmol/L)"], 0, "8.3", ["", ">=14", "<10", "5.0 - 12.0"]),
    (["CRP (hs) (mg/L)"], 1, "1.6", ["", ">3.0", "<1.0", "0.0 - 1.69"]),
    (["Fibrinogen (mg/dL)"], 0, "281", ["", ">=350", "<350", "180 - 350"]),
    (["Insulin (µU/ml)"], 0, "7", ["", ">=12", "<10", "3 - 25"]),
]
HL_CHEMISTRIES = [
    (["ALT (U/L)"], 1, "63", ["", "10 - 50"]),
    (["AST (U/L)"], 0, "27", ["", "15 - 40"]),
    (["Alkaline Phosphotase", "(U/L)"], 0, "81", ["", "40 - 129"]),
    (["Bilirubin; Total", "(mg/dL)"], 0, "0.6", ["", "0.0 - 1.0"]),
    (["Bilirubin; Direct", "(mg/dL)"], 0, "0.1", ["", "0.0 - 0.3"]),
    (["Total Protein (g/dL)"], 0, "7.6", ["", "6.6 - 8.7"]),
    (["Urea Nitrogen", "(mg/dL)"], 0, "16", ["", "10 - 50"]),
    (["Creatinine (mg/dL)"], 0, "0.9", ["", "0.70 - 1.20"]),
    (["Albumin (g/dL)"], 1, "5.3", ["", "3.4 - 5.0"]),
    (["Calcium (mg/dL)"], 0, "10.1", ["", "8.6 - 10.2"]),
    (["Phosphorus,", "inorganic (mg/dL)"], 0, "3.6", ["", "2.7 - 4.5"]),
    (["Sodium (mmol/L)"], 0, "139", ["", "136 - 145"]),
    (["Potassium (mmol/L)"], 0, "4.2", ["", "3.5 - 5.1"]),
]
HL_CHEMISTRIES_3 = [
    (["Chloride (mmol/L)"], 0, "101", ["", "98 - 107"]),
    (["Carbon Dioxide", "(mmol/L)"], 1, "31", ["", "22.0 - 29.0"]),
]
# The subclass page: each subclass's share, in grids with no header.
HL_LDL_SUBCLASSES = [("LDL I (%)", "31.2"), ("LDL IIa (%)", "22.4"), ("LDL IIb (%)", "21.7"),
                     ("LDL IIIa (%)", "10.4"), ("LDL IIIb (%)", "3.4"), ("LDL IVa (%)", "3.1"),
                     ("LDL IVb (%)", "6.4")]
HL_HDL_SUBCLASSES = [("HDL2b (%)", "24"), ("HDL2a (%)", "28"), ("HDL3a (%)", "36"), ("HDL3b (%)", "12"),
                     ("HDL3c (%)", "1")]
HL_QUANTITATION = [(["Q-LDL IIIa+b (mg/dL)"], "21.3", "12.0 - 32.1"), (["Q-LDL IVb (mg/dL)"], "7.9", "1.5 - 11.2")]
HL_PATTERNS = [["Pattern A", "Large LDL", "263.5 - 285"], ["Pattern I", "Int. LDL", "257.5 - 263.4"],
               ["Pattern B", "Small LDL", "220 - 257.4"]]


class Fonts:
    def __init__(self, p: Page):
        self.name = p.font(NARROW, 7)
        self.value = p.font(SANS_BOLD, 10)
        self.plain = p.font(NARROW, 9.5)  # alert values and goals
        self.range = p.font(SANS, 6.5)
        self.header = p.font(NARROW_BOLD, 8.5)
        self.label = p.font(SANS, 8.5)
        self.small = p.font(SANS, 6.5)
        self.box = p.font(SERIF, 9)
        self.title = p.font(SERIF_BOLD, 13)
        self.mono = p.font(QUEST_FONT, 7)


def _hl_header(p: Page, f: Fonts, collected: str, page: int) -> None:
    """The page's header: the lab's boxes, with placeholders for the patient, doctor and IDs."""
    p.text(100, 8, f"03/19/2006 12:09 PM  FROM: Fax  TO: 0  PAGE: 00{page + 1} OF 004", f.mono)
    p.text(380, 24, "LABORATORY REPORT", f.title)
    for x, label in ((376, "Report Type"), (435, "Report Date"), (502, "Received Date")):
        p.text(x, 42, label, f.small)
    for x0, x1, text in ((371, 427, "COMPLETE"), (434, 490, "3/21/2006"), (496, 553, "3/15/2006")):
        p.rect(x0, 52, x1, 66)
        p.centered(x0, x1, 54, text, f.box)
    for x, label in ((290, "Patient"), (445, "Birth Date"), (500, "Gender"), (534, "Age")):
        p.text(x, 70, label, f.small)
    for x0, x1, text in ((285, 434, "TESTCASE, JANE"), (442, 500, "01/01/1970"), (505, 523, "F"),
                         (528, 553, "36")):
        p.rect(x0, 80, x1, 94)
        p.centered(x0, x1, 82, text, f.box)
    for x, label in ((288, "ID No"), (340, "Specimen No"), (420, "Fasting Status"), (495, "Collection Date")):
        p.text(x, 97, label, f.small)
    for x0, x1, text in ((285, 335, "X000000-0"), (336, 405, "B00000000"), (406, 481, "14 hrs p.p."),
                         (482, 553, collected)):
        p.rect(x0, 107, x1, 121)
        p.centered(x0, x1, 109, text, f.box)
    p.text(18, 80, "Requesting Physician", f.small)
    p.rect(18, 90, 207, 170)
    for i, line in enumerate(["Example Doctor", "Dr. Example Doctor M.D.", "", "100 Sample St",
                              "Nowhere, ZZ 00000"]):
        p.text(24, 95 + 13 * i, line, f.box)
    p.line(19, 178, 561, 178)
    p.text(140, 172, "For descriptions of results, see reverse side of this document.", f.small)
    p.text(20, 182, "Example M.D. Laboratory Medical Director", f.small)


def _hl_grid(p: Page, f: Fonts, xs: list[float], top: float, row_h: float, header: list[list[str]],
             rows: list[tuple[list[str], list[str], int | None, str | None]],
             label: list[str] | None = None) -> float:
    """A ruled grid, its header over it and its section's name left of it. Returns its bottom.

    Each row is (name's lines, the other cells' text, the column of a
    shaded cell, and its gray: "light" or "dark").
    """
    for (x0, x1), lines in zip(zip(xs[1:], xs[2:], strict=False), header, strict=False):
        for i, line in enumerate(lines):
            p.centered(x0, x1, top - 9.5 * (len(lines) - i) - 2, line, f.header)
    if label:
        for i, line in enumerate(label):
            p.text(18, top + 2 + 10 * i, line, f.label)
    y = top
    for name, cells, shaded, gray in rows:
        if shaded is not None and gray:
            p.gray(xs[shaded + 1], y, xs[shaded + 2], y + row_h, gray)
        for i, line in enumerate(name):
            p.centered(xs[0], xs[1], y + row_h / 2 - 3.8 * len(name) + 7.6 * i, line, f.name)
        for j, text in enumerate(cells):
            if not text:
                continue
            font = f.value if j == shaded else f.range if re.search(r"\d\s-\s\d", text) else f.plain
            p.centered(xs[j + 1], xs[j + 2], y + row_h / 2 - font.size / p.k * 0.6, text, font,
                       on=gray if j == shaded else None)
        y += row_h
    bottom = y
    for x in xs:
        p.line(x, top, x, bottom)
    for i in range(len(rows) + 1):
        p.line(xs[0], top + i * row_h, xs[-1], top + i * row_h)
    return bottom


def _graded(rows, columns: int, dark: set[int]) -> list:
    """Rows of a graded grid: each value in its category's column, shaded by it."""
    out = []
    for name, column, value, rest in rows:
        cells = [""] * columns
        cells[column] = value
        cells[columns:] = rest
        out.append((name, cells, column, "dark" if column in dark else "light"))
    return out


def _hl_page_1(collected: str) -> Image.Image:
    p = Page(dpi=204)
    f = Fonts(p)
    _hl_header(p, f, collected, 1)
    _hl_grid(p, f, [74, 130, 163, 196, 229, 265, 300, 336, 381], 222, 18.5, HL_LIPID_HEADER,
             _graded(HL_LIPIDS, 3, {2}), ["NCEP ATP III", "Lipid Tests"])
    _hl_grid(p, f, [74, 130, 163, 196, 229, 265, 300, 336, 381], 330, 18.2, HL_MARKER_HEADER,
             _graded(HL_MARKERS, 3, {2}), ["Advanced", "Cardiovascular", "Risk Markers"])
    _hl_grid(p, f, [72, 130, 161, 193, 226, 273], 532, 17.4, HL_CHEM_HEADER,
             _graded(HL_CHEMISTRIES, 2, {1}), ["Other", "Chemistries"])
    # The summary beside the grids: a ruled box of prose, which is not a grid of results.
    p.rect(392, 200, 581, 420)
    p.text(410, 204, "Clinical Abnormality Summary", f.header)
    for i, line in enumerate(["1 Borderline High Total Cholesterol", "2 Borderline High LDL Cholesterol",
                              "3 Elevated Particle # (Apo B)", "4 Intermediate hs-C-Reactive Protein"]):
        p.text(398, 222 + 11 * i, line, f.range)
    p.text(270, 770, "Page 1 of 3", f.small)
    p.text(390, 770, "This page is a test fixture: made-up results.", f.small)
    return p.bitmap()


def _hl_page_2(collected: str) -> Image.Image:
    p = Page(dpi=204)
    f = Fonts(p)
    _hl_header(p, f, collected, 2)
    p.text(241, 192, "Lipid Subclass Detail", p.font(SANS_BOLD, 11))
    p.text(291, 216, "LDL IIIa+b: 13.8%", f.header)
    p.text(455, 216, "LDL IVb: 5.1%", f.header)
    _hl_grid(p, f, [38, 79, 103], 262, 13.7, [], [([n], [v], None, None) for n, v in HL_LDL_SUBCLASSES])
    p.rect(122, 236, 530, 395)  # where the gel's chart is printed
    p.line(140, 380, 520, 300)
    rows = _graded([(["LDL IIIa+b", "(%)"], 0, "13.8", ["", ">=20", "<=15", "13.6 - 43.0*"]),
                    (["LDL IVb", "(%)"], 1, "6.4", ["", ">=10", "<=5", "1.7 - 9.8*"])], 3, {2})
    _hl_grid(p, f, [37, 71, 101, 136, 168, 197, 223, 249, 290], 425, 17.6, HL_MARKER_HEADER, rows)
    p.text(35, 470, "Atherogenic Subclass Quantitation", p.font(SERIF_BOLD, 10))
    _hl_grid(p, f, [37, 106, 139, 172, 216], 518, 18.7, [["Value"], ["Last", "Visit"], ["Reference", "Range*"]],
             [(name, [value, "", ref], 0, None) for name, value, ref in HL_QUANTITATION])
    for (x0, x1), lines in zip([(392, 436), (436, 483), (483, 528)], HL_PATTERNS, strict=True):
        for i, line in enumerate(lines):
            p.centered(x0, x1, 488 + 9.5 * i, line, f.header if i == 0 else f.range)
    _hl_grid(p, f, [347, 392, 436, 483, 528], 518, 16.7, [],
             [(["LDL Peak 1 (Å)"], ["267", "", ""], 0, "light"), (["LDL Peak 2 (Å)"], ["", "", ""], None, None)])
    p.text(175, 572, "HDL-S10 GGE", p.font(SERIF_BOLD, 14))
    p.text(341, 579, "HDL2b: 22%", f.header)
    _hl_grid(p, f, [37, 80, 117], 597, 14.6, [], [([n], [v], None, None) for n, v in HL_HDL_SUBCLASSES])
    p.rect(131, 592, 400, 680)
    _hl_grid(p, f, [37, 71, 101, 136, 168, 197, 223, 249, 290], 722, 17.6, HL_MARKER_HEADER,
             _graded([(["HDL2b", "(%)"], 0, "24", ["", "<10", ">20", "7 - 30*"])], 3, {2}))
    p.text(270, 770, "Page 2 of 3", f.small)
    return p.bitmap()


def _hl_page_3(collected: str) -> Image.Image:
    p = Page(dpi=204)
    f = Fonts(p)
    _hl_header(p, f, collected, 3)
    _hl_grid(p, f, [72, 130, 161, 193, 226, 273], 234, 18.5, HL_CHEM_HEADER,
             _graded(HL_CHEMISTRIES_3, 2, {1}), ["Other", "Chemistries"])
    for i, line in enumerate(["* The 10-90% population ranges are based on the lab's mixed CAD population.",
                              "** The 10-90% population ranges are based on the assay maker's reference ranges.",
                              "+ Goals are intended for patients with established CAD."]):
        p.text(30, 320 + 9 * i, line, f.small)
    p.text(270, 770, "Page 3 of 3", f.small)
    return p.bitmap()


def build_heartlab(path: Path = HERE / "scan_heartlab.pdf") -> Path:
    collected = "3/14/2006"
    return save(path, [_hl_page_1(collected), _hl_page_2(collected), _hl_page_3(collected)],
                title="Scanned lab report (test fixture: made-up results)")


if __name__ == "__main__":
    print(build_quest())
    print(build_labcorp())
    print(build_quest_2010())
    print(build_quest_2006())
    print(build_heartlab())
