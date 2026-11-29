"""Berkeley HeartLab reports, faxed: results in ruled grids, read cell by cell.

The fixture, scan_heartlab.pdf, is a picture of a made-up report that
copies the layout of a real one, with made-up results and placeholders
for the name and every other detail of the header (see
fixtures/make_scan_fixture.py). Tests that run Tesseract are skipped where
it isn't installed; CI installs it. The rest test the reader's rules on
text given directly.
"""

import importlib.util
import re
from datetime import date
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from labtracker import ocr
from labtracker.parser import Report, Result, parse_report
from labtracker.readers import heartlab_scan as hl

_spec = importlib.util.spec_from_file_location(
    "make_scan_fixture", Path(__file__).parent / "fixtures" / "make_scan_fixture.py"
)
assert _spec and _spec.loader
fx = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fx)

needs_tesseract = pytest.mark.skipif(not ocr.available(), reason="tesseract is not installed")


@pytest.fixture(scope="module")
def heartlab():
    if not ocr.available():
        pytest.skip("tesseract is not installed")
    return parse_report(fx.HERE / "scan_heartlab.pdf")


RISK = ["Normal", "Intermediate", "At Risk"]
CHEMISTRY = ["Normal", "Abnormal"]
PANELS = ["NCEP ATP III Lipid Tests", "Advanced Cardiovascular Risk Markers", "Other Chemistries"]


def name_and_unit(lines: list[str]) -> tuple[str, str]:
    m = re.match(r"^(.*\S)\s*\(([^()]*)\)$", " ".join(lines))
    assert m
    return m[1], m[2]


def printed() -> list[tuple]:
    """The fixture's results, as the reader should give them: (page, panel, test, value, unit, range, zone).

    The subclass page repeats some results of the first (LDL IVb, HDL2b,
    LDL IIIa+b as IIIa+b); those are kept once.
    """
    rows = []
    for page, panel, data, zones in ((1, PANELS[0], fx.HL_LIPIDS, RISK), (1, PANELS[1], fx.HL_MARKERS, RISK),
                                     (1, PANELS[2], fx.HL_CHEMISTRIES, CHEMISTRY),
                                     (3, PANELS[2], fx.HL_CHEMISTRIES_3, CHEMISTRY)):
        if page == 3:
            rows += subclass_page()
        for lines, column, value, rest in data:
            name, unit = name_and_unit(lines)
            ref = rest[-1].rstrip("*").replace(" ", "")
            rows.append((page, panel, name, value, unit, f"{ref} {unit}", zones[column]))
    return rows


def subclass_page() -> list[tuple]:
    detail = "Lipid Subclass Detail"
    rows = [(2, detail, name_and_unit([n])[0], v, "%", None, None) for n, v in fx.HL_LDL_SUBCLASSES
            if not n.startswith("LDL IVb")]
    for lines, value, ref in fx.HL_QUANTITATION:
        name, unit = name_and_unit(lines)
        rows.append((2, "Atherogenic Subclass Quantitation", name, value, unit, f"{ref.replace(' ', '')} {unit}", None))
    rows.append((2, detail, "LDL Peak 1", "267", "Å", None, "Pattern A"))
    rows += [(2, detail, name_and_unit([n])[0], v, "%", None, None) for n, v in fx.HL_HDL_SUBCLASSES
             if not n.startswith("HDL2b")]
    return rows


# --- On the fixture, with Tesseract -------------------------------------------


def test_every_result_is_read_in_printed_order(heartlab):
    got = [(r.page, r.panel, r.test, r.value, r.unit, r.ref_range, r.zone) for r in heartlab.results]
    assert got == printed()


def test_the_report_is_known_and_dated(heartlab):
    assert heartlab.layout == hl.LAYOUT
    # Not the date the header's "COMPLETE" box prints over (3/21/2006).
    assert heartlab.collected == date(2006, 3, 14)
    assert heartlab.collected_strip is not None
    assert heartlab.skipped == []


def test_the_lab_flags_what_it_prints_at_risk_or_abnormal(heartlab):
    flagged = {r.test: r.lab_flag for r in heartlab.results if r.lab_flag}
    assert flagged == {"LDL-C": "H", "Apo B": "H", "ALT": "H", "Albumin": "H", "Carbon Dioxide": "H"}
    assert all(r.out_of_range for r in heartlab.results if r.lab_flag)


def test_a_graded_result_keeps_its_categories(heartlab):
    by = {r.test: r for r in heartlab.results}
    assert [z["label"] for z in by["Total Cholesterol"].zones] == RISK
    assert [z["level"] for z in by["Total Cholesterol"].zones] == ["in", "borderline", "out"]
    assert [z["label"] for z in by["ALT"].zones] == CHEMISTRY
    # The LDL peak's patterns carry the ranges printed over them; none is in or out.
    assert by["LDL Peak 1"].zones == [
        {"label": "Pattern A", "level": None, "range": "263.5-285"},
        {"label": "Pattern I", "level": None, "range": "257.5-263.4"},
        {"label": "Pattern B", "level": None, "range": "220-257.4"},
    ]
    assert by["LDL I"].zones is None or by["LDL I"].zones == []


def test_the_last_visits_value_is_not_this_reports(heartlab):
    assert not any(r.value == "221" for r in heartlab.results)


def test_each_row_is_a_scanned_row_to_check(heartlab):
    for r in heartlab.results:
        assert r.source == "ocr"
        assert r.strip is not None and r.box is not None
    by = {r.test: r for r in heartlab.results}
    # Known names get their codes; the subclasses have none.
    assert by["LDL-C"].loinc == "2089-1" and by["Phosphorus, inorganic"].loinc == "2777-1"
    assert by["LDL IIa"].loinc is None


@needs_tesseract
def test_cells_are_read_one_by_one():
    img = Image.new("L", (600, 200), 255)
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=36)
    draw.text((20, 20), "12.40", font=font, fill=0)
    draw.text((320, 20), "136 - 225", font=font, fill=0)
    boxes = [(10, 10, 290, 80), (310, 10, 590, 80), (10, 100, 290, 190)]
    reads = ocr.read_cells(img, boxes, numbers=True)
    assert len(reads) == len(ocr.CELL_PASSES)
    for cells in reads:
        assert [(ocr.text_of(c) or "").replace(" ", "") for c in cells] == ["12.40", "136-225", ""]
        assert cells[2] is None
        # Each word is placed in the page's picture, inside its box.
        [word] = cells[0]
        assert 15 <= word["x0"] <= 30 and 100 <= word["x1"] <= 140 and 15 <= word["top"] <= 40


# --- The reader's rules, on text given directly --------------------------------


def word(text, x0, top=100.0):
    return {"text": text, "x0": x0, "x1": x0 + 5.5 * len(text), "top": top, "bottom": top + 9,
            "conf": 95.0, "line": (1, 1, 1)}


def page_of(*words):
    return [ocr.OcrPage(1, 612, 792, passes=[list(words)])]


def test_the_report_is_known_by_its_grid_headers():
    one_line = page_of(word("Normal", 100), word("Inter-", 140), word("At", 180), word("Reference", 300))
    assert hl.detects(one_line)
    # "Normal" printed level with the second line of the headers beside it.
    two_lines = page_of(word("Inter-", 140, 90), word("Reference", 300, 90),
                        word("Normal", 100, 99.5), word("mediate", 140, 99.5), word("Range", 300, 99.5))
    assert hl.detects(two_lines)
    assert hl.detects(page_of(word("Normal", 100), word("Abnormal", 140), word("Reference", 220)))
    # A Quest header, and words too far apart to be one header.
    assert not hl.detects(page_of(word("In", 245), word("Range", 260), word("Out", 311), word("Reference", 395)))
    assert not hl.detects(page_of(word("Normal", 100), word("Inter-", 140, 140), word("Reference", 300, 140)))
    assert not hl.detects(page_of(word("Reference", 50), word("Normal", 100), word("Abnormal", 140)))


@pytest.mark.parametrize("header, role, category, range_", [
    ("Normal", "category", ("Normal", "in"), None),
    ("Inter- mediate", "category", ("Intermediate", "borderline"), None),
    ("At Risk", "category", ("At Risk", "out"), None),
    ("Abnormal", "category", ("Abnormal", "out"), None),  # not Normal, which it holds
    # A word of the page above the header, read into the band over the grid.
    ("Director Abnormal", "category", ("Abnormal", "out"), None),
    ("Last Visit", "previous", None, None),
    ("Alert Value", "alert", None, None),
    ("ATPIII Goal", "goal", None, None),
    ("BHL, Goal", "goal", None, None),
    ("Reference Range*", "range", None, None),
    ("Value", "value", None, None),
    ("PatternI Int. LDL 257.5 - 263.4", "category", ("Pattern I", None), "257.5-263.4"),
    ("Last yjgit", None, None, None),
    ("", None, None, None),
])
def test_a_column_is_known_by_its_header(header, role, category, range_):
    c = hl._column(header)
    assert (c.role, c.category, c.range) == (role, category, range_)


def columns(*headers):
    return [hl.Column("", "name")] + [hl._column(h) for h in headers]


def test_a_column_whose_header_wasnt_read_is_known_by_its_place():
    # The bold headers of two narrow columns run together: "NormalAbnormal",
    # read over the second.
    filled = hl._fill(columns("", "NormalAbnormal", "Last Visit", "Reference Range"))
    assert [(c.role, c.category) for c in filled[1:]] == [
        ("category", ("Normal", "in")), ("category", ("Abnormal", "out")), ("previous", None), ("range", None)]
    assert filled[1].header == ""
    filled = hl._fill(columns("Normal", "Inter- mediate", "At Risk", "Last Visit", "Alert Value", "ATP Ill Goal",
                              "Reference Range*"))
    assert filled[6].role == "goal"


def test_columns_that_dont_fit_a_layout_are_left_as_read():
    # A column read as something else than the layout has in its place.
    read = columns("", "Abnormal", "Reference Range", "Last Visit")
    assert hl._fill(read) == read
    # Too few read to know the layout.
    read = columns("", "", "Last Visit", "")
    assert hl._fill(read) == read
    # No layout has this many columns.
    read = columns("Normal", "", "Last Visit", "Reference Range", "")
    assert hl._fill(read) == read


def test_a_name_read_close_to_a_known_one_is_taken_as_it():
    # As OCR read them on a real report.
    assert hl._name(["Ia+b (%)", None]) == ("IIIa+b", "%", None)
    assert hl._name(["Insulin Quu/ml)", "Insulin (uU/ml}"]) == ("Insulin", "µU/ml", None)
    assert hl._name([None, "Total Cholesterol (mg/dL)"]) == ("Total Cholesterol", "mg/dL", None)
    # Not close to any: kept as the first pass read it, with the unit in its brackets.
    assert hl._name(["Glucose (mg/dL)", "Glucase (mg/dL)"]) == ("Glucose", "mg/dL", "Glucose (mg/dL)")
    assert hl._name(["Something else"]) == ("Something else", None, "Something else")
    assert hl._name([None, None]) == (None, None, None)


def test_the_reading_most_passes_agree_on_is_taken():
    def number(t):
        return bool(re.fullmatch(r"\d+(\.\d+)?", t))
    assert hl._vote(["57", "37", "57", None], number) == ("57", ["37"])
    # As many each way: the longer, since OCR drops a decimal point more than it adds one.
    assert hl._vote(["137", "13.7", "13.7", "137"], number) == ("13.7", ["137"])
    # As many and as long: the first pass's.
    assert hl._vote(["31", "37", None, None], number) == ("31", ["37"])
    assert hl._vote(["S7", "5 7"], number) == ("57", ["S7"])
    assert hl._vote(["S7", None], number) == (None, ["S7"])


def test_at_risk_and_abnormal_are_flagged_by_the_side_of_the_range():
    at_risk, normal = hl._column("At Risk"), hl._column("Normal")
    assert hl._flag(at_risk, "156", "64-147 mg/dL", ">=100") == "H"
    assert hl._flag(at_risk, "30", "32-63 mg/dL", "<40") == "L"
    # Inside the range but at risk by the alert value: the alert's side.
    assert hl._flag(at_risk, "129", "60-140 mg/dL", ">120") == "H"
    assert hl._flag(at_risk, "35", "32-63 mg/dL", "<40") == "L"
    assert hl._flag(at_risk, "35", None, None) == "A"
    assert hl._flag(normal, "57", "32-63 mg/dL", "<40") is None
    assert hl._flag(hl._column("Pattern B Small LDL 220 - 257.4"), "230", None, None) is None


def result(test, value, unit, page=1):
    r = Result(panel=None, test=test, value=value, value_num=float(value), unit=unit, ref_range=None,
               lab_flag=None, out_of_range=False, loinc=None, page=page)
    return r


def test_a_result_printed_twice_is_kept_once():
    report = Report(collected=None)
    report.results = [result("IIIa+b", "13.80", "%"), result("LDL IVb", "6.4", "%"),
                      result("LDL IIIa+b", "13.8", "%", 2), result("LDL IVb", "6.4", "%", 2),
                      result("LDL IVa", "6.4", "%", 2), result("HDL2b", "24", "mg/dL", 2)]
    hl._drop_repeats(report)
    assert [(r.test, r.page) for r in report.results] == [
        ("IIIa+b", 1), ("LDL IVb", 1), ("LDL IVa", 2), ("HDL2b", 2)]


def test_a_subclass_grid_is_known_by_its_rows_as_a_whole():
    class Row:
        def __init__(self, box):
            self.box = box

        def cells(self):
            return [self.box, (0, 0, 1, 1)]

    class Table:
        rows = [Row((0, i, 1, i + 1)) for i in range(5)]

    read = ["HDL2b (%)", "HDL2a (%)", "HDL3a (%)", "HDL3b (%)", "HDL3c (%)"]
    texts = {(0, i, 1, i + 1): [t, None] for i, t in enumerate(read)}
    assert hl._subclasses(Table(), texts) == hl.SUBCLASSES[1]
    # Misread, but close as a whole.
    texts[(0, 2, 1, 3)] = ["HDLS3a (%e)", None]
    assert hl._subclasses(Table(), texts) == hl.SUBCLASSES[1]
    assert hl._subclasses(Table(), {}) is None
