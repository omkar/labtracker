"""Scanned reports, read with OCR.

The fixture PDFs are pictures of made-up reports (see
fixtures/make_scan_fixture.py). Tests that run Tesseract are skipped where
it isn't installed; CI installs it. The rest test the reader's rules on
words given directly, with no OCR.
"""

import importlib.util
import re
from pathlib import Path

import pytest

from labtracker import ocr
from labtracker.parser import Report, is_no_result, parse_report
from labtracker.readers import pick_reader, scan

_spec = importlib.util.spec_from_file_location(
    "make_scan_fixture", Path(__file__).parent / "fixtures" / "make_scan_fixture.py"
)
assert _spec and _spec.loader
fx = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fx)  # for the printed rows: the generator imports nothing from tests

needs_tesseract = pytest.mark.skipif(not ocr.available(), reason="tesseract is not installed")


# --- On the fixture scans, with Tesseract ------------------------------------


@pytest.fixture(scope="module")
def quest(request):
    if not ocr.available():
        pytest.skip("tesseract is not installed")
    return parse_report(fx.HERE / "scan_quest.pdf")


@pytest.fixture(scope="module")
def labcorp():
    if not ocr.available():
        pytest.skip("tesseract is not installed")
    return parse_report(fx.HERE / "scan_labcorp.pdf")


@pytest.fixture(scope="module")
def quest_2010():
    if not ocr.available():
        pytest.skip("tesseract is not installed")
    return parse_report(fx.HERE / "scan_quest_2010.pdf")


@pytest.fixture(scope="module")
def quest_2006():
    if not ocr.available():
        pytest.skip("tesseract is not installed")
    return parse_report(fx.HERE / "scan_quest_2006.pdf")


FIXTURE_LINES = {
    "quest": fx.QUEST_PAGE_1 + fx.QUEST_PAGE_2,
    "labcorp": fx.LABCORP_PAGE_1,
    "quest_2010": fx.QUEST_2010_PAGE_1 + fx.QUEST_2010_PAGE_2,
}


def result_lines(lines):
    """The fixture's printed result rows: not headings, comments, or notes like NOT APPLICABLE."""
    return [
        line for line in lines
        if line[0] == "top" or (line[0] == "row" and not is_no_result(line[2] or line[3]))
    ]


def printed_rows(lines):
    """(name, value) for each result row the fixture printed."""
    out = []
    for line in result_lines(lines):
        if line[0] == "row":
            _, name, inr, outr, *_ = line
            out.append((name.lstrip("* ").strip(), inr or outr))
        else:
            out.append((line[1], line[2]))
    return out


def by_test(report):
    return {r.test: r for r in report.results}


def test_scanned_pdf_has_no_text_and_goes_to_the_scan_reader():
    import pdfplumber

    with pdfplumber.open(fx.HERE / "scan_quest.pdf") as pdf:
        assert ocr.is_scanned(pdf)
        assert pick_reader(pdf) is scan
    with pdfplumber.open(fx.HERE.parent / "fixtures" / "sample_report.pdf") as pdf:
        assert not ocr.is_scanned(pdf)


def test_quest_scan_layout_and_date(quest):
    assert quest.layout == "quest-scan"
    assert str(quest.collected) == "2011-03-14"
    assert quest.pages == 2


def test_labcorp_scan_layout_and_date(labcorp):
    # The date sits under "Date and Time Collected" in a ruled box.
    assert labcorp.layout == "labcorp-scan"
    assert str(labcorp.collected) == "2012-10-23"


@pytest.mark.parametrize("which", ["quest", "labcorp", "quest_2010"])
def test_every_printed_row_is_read_and_nothing_else(which, request):
    report = request.getfixturevalue(which)
    printed = printed_rows(FIXTURE_LINES[which])
    # Comments, footers, addresses and the "Comment" line are not results.
    assert len(report.results) == len(printed)
    assert all(r.source == "ocr" for r in report.results)


@pytest.mark.parametrize("which", ["quest", "labcorp", "quest_2010"])
def test_a_value_ocr_got_wrong_always_says_so(which, request):
    """The point of the checks: a misread value never looks clean."""
    report = request.getfixturevalue(which)
    for result, (_, value) in zip(report.results, printed_rows(FIXTURE_LINES[which]), strict=True):
        if result.value != value:
            assert result.check, f"{result.test}: read {result.value!r}, printed {value!r}"


def printed_ranges(lines, with_unit):
    """The range (and unit, where it has its own column) the fixture printed for each row."""
    out = []
    for line in result_lines(lines):
        ref, unit = line[-1], line[-2]
        out.append(f"{ref} {unit}" if with_unit else ref)
    return out


@pytest.mark.parametrize("which", ["quest", "labcorp", "quest_2010"])
def test_a_range_ocr_got_wrong_always_says_so(which, request):
    """A misread range changes the flag, so it must not look clean either."""
    report = request.getfixturevalue(which)
    ranges = printed_ranges(FIXTURE_LINES[which], which == "labcorp")
    for result, ref in zip(report.results, ranges, strict=True):
        if not ocr.same_text(result.ref_range or "", ref):
            assert result.check, f"{result.test}: read range {result.ref_range!r}, printed {ref!r}"


def strip_text(strip):
    """What Tesseract reads on a row's strip, as one line."""
    import io
    import subprocess
    import tempfile

    from PIL import Image

    with tempfile.NamedTemporaryFile(suffix=".png") as f:
        # At twice the size: Tesseract reads small text poorly.
        picture = Image.open(io.BytesIO(strip.png))
        picture.resize((picture.width * 2, picture.height * 2)).save(f, format="PNG")
        f.flush()
        out = subprocess.run(["tesseract", f.name, "-", "--psm", "7"],
                             capture_output=True, text=True, check=True)
    return out.stdout


@pytest.mark.parametrize("which", ["quest", "labcorp"])
def test_each_row_keeps_a_strip_of_its_own_printed_line(which, request):
    report = request.getfixturevalue(which)
    for r in report.results:
        assert r.strip is not None, r.test
        assert r.strip.png.startswith(b"\x89PNG")
        assert r.strip.height == ocr.STRIP_HEIGHT and r.strip.width > 4 * r.strip.height
        x0, top, x1, bottom = r.box
        assert 0 <= x0 < x1 <= 612 and 0 <= top < bottom <= 792
        # The strip shows this row's line, not its neighbour's.
        def letters(text):
            return re.sub(r"[^a-z]", "", text.lower())

        assert letters(r.test)[:5] in letters(strip_text(r.strip)), r.test
    # Rows are in printed order: down each page.
    for a, b in zip(report.results, report.results[1:], strict=False):
        if a.page == b.page:
            assert a.box[1] < b.box[1]


@pytest.mark.parametrize("which, printed", [("quest", "03/14/2011"), ("labcorp", "10/23/12")])
def test_the_collection_date_keeps_a_strip_of_where_it_is_printed(which, printed, request):
    report = request.getfixturevalue(which)
    page, (x0, top, x1, bottom) = report.collected_at
    assert page == 1 and 0 <= x0 < x1 <= 612 and 0 <= top < bottom <= 792
    assert report.collected_strip.height == ocr.STRIP_HEIGHT
    assert printed in strip_text(report.collected_strip)


def test_quest_scan_rows(quest):
    rows = by_test(quest)
    chol = rows["CHOLESTEROL, TOTAL"]
    assert (chol.value, chol.lab_flag, chol.panel) == ("236", "H", "LIPID PANEL")
    assert chol.ref_range == "125-200 mg/dL"
    assert rows["HDL CHOLESTEROL"].lab_flag is None
    # A test printed at the panel heading's indent is its own panel.
    assert rows["HEMOGLOBIN A1c"].panel == "HEMOGLOBIN A1c"
    assert rows["AST"].panel == "HEPATIC FUNCTION PANEL"
    # The footnote star before a name is dropped.
    assert "C-REACTIVE PROTEIN" in rows
    # Page 2, under the repeated header.
    assert rows["TSH"].page == 2 and rows["TSH"].value == "1.84"


def test_quest_2010_fax_rows(quest_2010):
    # The layout of a real 2010 fax, with made-up results.
    assert (quest_2010.layout, str(quest_2010.collected)) == ("quest-scan", "2010-05-18")
    rows = by_test(quest_2010)
    # A heading with its lab code, running onto a second line.
    assert rows["GLUCOSE"].panel == "COMPREHENSIVE METABOLIC PANEL W/EGFR"
    # Page 2's header is only "Test Name ... Lab": the panel carries on under it.
    assert (rows["ALT"].page, rows["ALT"].panel) == (2, "COMPREHENSIVE METABOLIC PANEL W/EGFR")
    assert rows["HEMOGLOBIN A1c"].panel == "HEMOGLOBIN A1c"
    assert rows["PLATELET COUNT"].panel == "CBC (INCLUDES DIFF/PLT)"
    assert rows["TSH, 3RD GENERATION"].loinc == "3016-3"
    # NOT APPLICABLE is a note, not a reading.
    assert [(n.test, n.text) for n in quest_2010.not_reported] == [("BUN/CREATININE RATIO", "NOT APPLICABLE")]
    # Nothing from the page header or the "End of Report" footer, which carries the name.
    assert not any("TESTCASE" in r.test or "REPORTED" in (r.panel or "") for r in quest_2010.results)


def what_ocr_read(pdf: Path, words: list[str]) -> str:
    """What each OCR pass read on the lines with these words, and the line after each.

    For a failed test's message: OCR reads differently from one Tesseract
    version to the next, and CI's may not be the one the test was written on.
    """
    import pdfplumber

    out = []
    with pdfplumber.open(pdf) as opened:
        pages = ocr.read_pdf(opened)
    for page in pages:
        for n, page_words in enumerate(page.passes):
            lines = ocr.lines(page_words)
            for i, line in enumerate(lines):
                if any(word in w["text"] for w in line for word in words):
                    for near in lines[i:i + 2]:
                        out.append(f"page {page.number} pass {n}: "
                                   + "  ".join(f"{w['text']}@{w['x0']:.0f},{w['top']:.0f}" for w in near))
    return "\n".join(out)


def test_quest_2006_tilted_and_shaded_rows(quest_2006):
    # The layout of a real 2006 printout with made-up results, scanned 2 degrees
    # askew, with its out-of-range row printed over a gray band of dots.
    report = quest_2006
    assert (report.layout, str(report.collected)) == ("quest-scan", "2006-11-14")
    printed = [line for line in fx.QUEST_2006_PAGE_1 if line[0] in ("row", "shaded")]
    rows = report.results
    # Every row, the shaded one too, and nothing else.
    assert len(rows) == len(printed), what_ocr_read(fx.HERE / "scan_quest_2006.pdf",
                                                    [line[1].split()[0] for line in printed])
    exact = 0
    for r, (_, name, in_range, out_of_range, _, ref) in zip(rows, printed, strict=True):
        value = in_range or out_of_range
        assert r.test == name.strip() or r.loinc is None, f"{name}: read as {r.test!r}"
        assert r.value == value or r.check, f"{name}: read {r.value!r}, printed {value!r}"
        assert ocr.same_text((r.ref_range or "").lower(), ref.lower()) or r.check, f"{name}: read {r.ref_range!r}"
        exact += r.value == value
    # Read askew, most values land on the row above or below theirs; straightened, a misread digit is rare.
    assert exact >= len(printed) - 3
    assert rows[1].panel == "LIPID PANEL" and rows[-1].panel == "COMPREHENSIVE METABOLIC PANEL W/EGFR"


def test_labcorp_scan_rows(labcorp):
    rows = by_test(labcorp)
    glucose = rows["Glucose, Serum"]
    assert (glucose.value, glucose.lab_flag, glucose.unit) == ("104", "H", "mg/dL")
    assert glucose.panel == "Comp. Metabolic Panel (14)"
    assert glucose.loinc == "2345-7"
    assert rows["Platelets"].unit == "x10E3/uL"
    assert rows["Platelets"].ref_range == "140-415 x10E3/uL"
    assert rows["TSH"].panel == "TSH"
    assert rows["HDL Cholesterol"].ref_range == ">39 mg/dL"


def test_circled_value_is_kept_and_marked(labcorp):
    sodium = by_test(labcorp)["Sodium, Serum"]
    assert sodium.check


# --- The reader's rules, on words given directly -----------------------------


def word(text, x0, top=100.0, conf=95.0, line=(1, 1, 1), width=None):
    return {
        "text": text, "x0": x0, "x1": x0 + (width or 5.5 * len(text)),
        "top": top, "bottom": top + 9, "conf": conf, "line": line,
    }


def words_line(spec, top, line_no):
    return [word(t, x, top, line=(1, 1, line_no)) for t, x in spec]


QUEST_HEADER = [("Test", 47), ("Name", 74), ("In", 245), ("Range", 260), ("Out", 311),
                ("of", 333), ("Range", 350), ("Reference", 395), ("Range", 452), ("Lab", 553)]


def quest_page(rows, other_passes=None):
    lines = [words_line(QUEST_HEADER, 100, 0)]
    for i, spec in enumerate(rows, start=1):
        lines.append(words_line(spec, 100 + 12 * i, i))
    words = [w for line in lines for w in line]
    page = ocr.OcrPage(1, 612, 792, passes=[words])
    for other in other_passes or []:
        page.passes.append([w for line in [words_line(QUEST_HEADER, 100, 0)] for w in line] + [
            w for i, spec in enumerate(other, start=1) for w in words_line(spec, 100 + 12 * i, i)
        ])
    return page


def read_page(page):
    assert scan._find_header(page)
    report = Report(collected=None)
    scan._read_pages([page], report)
    return report


def strip_runs(page, monkeypatch):
    """Read a page, and give each row's box and the parts of its line its strip shows."""
    cut = []
    monkeypatch.setattr(scan.ocr, "strip", lambda page, runs, top, bottom: cut.append(runs))
    return list(zip(read_page(page).results, cut, strict=True))


def test_a_strip_narrows_the_gaps_between_columns_and_leaves_out_the_lab(monkeypatch):
    page = quest_page([[("ALT", 57), ("52", 311), ("H", 362), ("9-46", 396), ("U/L", 424),
                        ("Z4", 553)]])
    [(r, runs)] = strip_runs(page, monkeypatch)
    # Name, value, flag, then the range with its unit: words a space apart stay together.
    assert runs == [(57, 73.5), (311, 322), (362, 367.5), (396, 440.5)]
    # Cut from a little above the capitals to below the descenders.
    assert r.box == (57, 112 - 0.45 * 9, 440.5, 112 + 1.5 * 9)


def test_a_strip_shows_the_whole_column_of_a_value_ocr_missed(monkeypatch):
    page = quest_page([[("SODIUM", 47), ("135-146", 396), ("mmol/L", 440)]])
    [(r, runs)] = strip_runs(page, monkeypatch)
    assert "type it in" in r.check
    in_range = scan._table("quest-scan", scan._match_header(
        words_line(QUEST_HEADER, 100, 0), scan.HEADERS["quest-scan"])).bounds["in"]
    assert runs == [(47, 80), in_range, (396, 473)]


def test_a_strip_is_cut_from_the_scan_and_set_side_by_side():
    import io

    from PIL import Image, ImageDraw

    image = Image.new("L", (1224, 1584), 255)  # 2 pixels per point
    draw = ImageDraw.Draw(image)
    draw.rectangle([100, 202, 199, 221], fill=0)  # points 50-100, 101-111
    draw.rectangle([600, 202, 639, 221], fill=0)  # points 300-320
    page = ocr.OcrPage(1, 612, 792, image=image)
    strip = ocr.strip(page, [(50, 100), (300, 320)], 100, 112)
    picture = Image.open(io.BytesIO(strip.png))
    scale = ocr.STRIP_HEIGHT / 12  # pixels per point in the strip
    gap = round(ocr.STRIP_HEIGHT * ocr.STRIP_GAP)
    assert (strip.width, strip.height) == picture.size == (round(70 * scale) + 3 * gap, 36)
    middle = [picture.getpixel((x, 18)) for x in range(picture.width)]
    black = [x for x, v in enumerate(middle) if v < 128]
    # Each part is there, the wide gap between them narrowed to one short gap.
    assert black[0] == gap and black[-1] == strip.width - gap - 1
    assert 255 in middle[gap + round(50 * scale) + 1:gap + round(50 * scale) + gap - 1]
    assert ocr.strip(ocr.OcrPage(1, 612, 792), [(50, 100)], 100, 112) is None


def test_cap_height_comes_from_capitals_and_digits():
    page = ocr.OcrPage(1, 612, 792, passes=[[
        word("SODIUM", 47), word("140", 243), {**word("mmol/L", 300), "bottom": 113.0},
    ]])
    assert page.cap_height == 9
    assert ocr.OcrPage(1, 612, 792, passes=[[]]).cap_height == 7.0


def test_header_found_despite_misread_words():
    line = words_line([("Test", 47), ("Nane", 74), ("In", 245), ("Range", 260), ("Gut", 311),
                       ("of", 333), ("Range", 350), ("Reference", 395), ("Range", 452)], 100, 0)
    columns = scan._match_header(line, scan.HEADERS["quest-scan"])
    assert columns and [c.key for c in columns] == ["name", "in", "out", "ref"]  # "Lab" missed
    assert scan._match_header(words_line([("Test", 47), ("Name", 74)], 100, 0),
                              scan.HEADERS["quest-scan"]) is None


def test_passes_that_disagree_are_reported():
    page = quest_page(
        [[("GLOBULIN", 57), ("2.5", 243), ("2.1-3.7", 396), ("g/dL", 441)]],
        other_passes=[[[("GLOBULIN", 57), ("2.9", 243), ("2.1-3.7", 396), ("g/dL", 441)]]],
    )
    [r] = read_page(page).results
    assert r.value == "2.5"
    assert "another OCR pass read the value as '2.9'" in r.check


def test_value_in_the_wrong_column_for_its_range_is_reported():
    page = quest_page([[("ALBUMIN", 57), ("1.6", 243), ("3.6-5.1", 396), ("g/dL", 441)]])
    [r] = read_page(page).results
    assert "printed under In Range" in r.check


def test_out_of_range_value_takes_the_printed_flag():
    page = quest_page([[("ALT", 57), ("52", 311), ("H", 362), ("9-46", 396), ("U/L", 424)]])
    [r] = read_page(page).results
    assert (r.value, r.lab_flag, r.check) == ("52", "H", None)


@pytest.mark.parametrize("ref_words, check", [
    # "<0.80" with its "<" lost: every OCR pass of a real 2010 fax read it so.
    ([("@.80", 397), ("mg/dL", 429)], "the range is a single number with no < or >"),
    ([("-", 396), ("55", 405), ("U/L", 424)], "the range doesn't read as a range"),
    ([("4.90", 396), ("-", 416), ("10.5", 424)], "the two ends of the range have different decimals"),
    ([("420-125", 396), ("U/L", 430)], "the low end of the range is above the high end"),  # a 2006 fax
])
def test_a_range_that_cannot_be_right_is_reported(ref_words, check):
    page = quest_page([[("C-REACTIVE", 46), ("PROTEIN", 108), ("0.14", 243), *ref_words]])
    [r] = read_page(page).results
    assert check in r.check


@pytest.mark.parametrize("value, ref_words", [
    ("0.14", [("<0.80", 397), ("mg/dL", 429)]),
    ("61", [(">", 396), ("OR", 404), ("=", 418), ("40", 426), ("mg/dL", 440)]),
    ("1.84", [("0.40-4.50", 396), ("mIU/L", 440)]),
    ("NEGATIVE", [("NEGATIVE", 396)]),
])
def test_a_range_that_reads_cleanly_has_no_check(value, ref_words):
    page = quest_page([[("C-REACTIVE", 46), ("PROTEIN", 108), (value, 243), *ref_words]])
    [r] = read_page(page).results
    assert r.check is None


def test_mangled_value_on_a_known_test_is_kept_for_review():
    page = quest_page([[("AST", 57), ("a?", 243), ("10-40", 396), ("U/L", 429)]])
    [r] = read_page(page).results
    assert r.value == "a"
    assert r.check.startswith("the value isn't a number")


def test_prose_across_the_columns_is_not_a_row():
    page = quest_page([
        [("Desirable", 85), ("range", 142), ("<100", 177), ("mg/dL", 204), ("for", 238),
         ("patients", 260), ("with", 311), ("CHD", 339)],
        [("Glycemic", 57), ("control", 106), ("for", 245), ("adults", 268), ("<7.0", 400)],
        [("13112", 57), ("Evening", 90), ("Creek", 130), ("200", 260), ("CA", 400)],
    ])
    assert read_page(page).results == []


def test_footer_ends_the_page():
    page = quest_page([
        [("TSH", 47), ("1.84", 243), ("0.40-4.50", 396), ("mIU/L", 450)],
        [("TESTCASE,JANE", 35), ("Page", 395), ("1", 424), ("-", 436), ("Continued", 446)],
        [("SODIUM", 47), ("140", 243), ("135-146", 396), ("mmol/L", 440)],
    ])
    assert [r.test for r in read_page(page).results] == ["TSH"]


def test_row_with_no_value_in_any_pass_is_left_for_the_person():
    page = quest_page([[("SODIUM", 47), ("135-146", 396), ("mmol/L", 440)]])
    [r] = read_page(page).results
    assert r.value == ""
    assert "type it in" in r.check


def test_panels_from_indents():
    page = quest_page([
        [("LIPID", 46), ("PANEL", 80)],
        [("TRIGLYCERIDES", 58), ("78", 243), ("<150", 397), ("mg/dL", 424)],
        [("HEMOGLOBIN", 46), ("Aic", 108), ("5.5", 243), ("<5.7", 397), ("%", 424)],
    ])
    rows = read_page(page).results
    assert [(r.panel, r.test) for r in rows] == [
        ("LIPID PANEL", "TRIGLYCERIDES"), ("HEMOGLOBIN A1c", "HEMOGLOBIN A1c"),
    ]


@pytest.mark.parametrize("raw, ref", [
    ("4.0 - 10.5", "4.0-10.5"),
    ("0 ~- 415", "0-415"),
    ("Q.2-1.2 mg/dL", "0.2-1.2 mg/dL"),
    ("@.80 mg/dL", "0.80 mg/dL"),
    ("© - 55", "0-55"),
    ("Oo - 40", "0-40"),
    ("4 13 %", "4-13 %"),
    ("4.7 4 of total Hgb", "4.7 4 of total Hgb"),  # not a range: left for the checks
    ("38.5-50.0 4%", "38.5-50.0 %"),  # a 2010 fax's "%" read as "4%"
    ("<6.0%", "<6.0%"),
    ("27 .0-33.0 PG", "27.0-33.0 PG"),  # a 2006 fax: a gap before the decimal point
    ("20'- 32", "20-32"),
    ("", None),
])
def test_reference_text_cleanup(raw, ref):
    assert scan._clean_ref(raw) == ref


@pytest.mark.parametrize("raw, unit", [
    ("g/di", "g/dL"), ("mg/d", "mg/dL"), ("X10E3/uL", "x10E3/uL"), ("ulU/mL", "uIU/mL"),
    ("Pg", "pg"), ("furlongs", "furlongs"), ("", None),
])
def test_units_snap_to_known_units(raw, unit):
    assert scan._unit(raw) == unit


@pytest.mark.parametrize("raw, ref, unknown", [
    # Quest prints the unit after the range; a fax's OCR garbles it.
    ("7-25 mg/d", "7-25 mg/dL", None),
    ("8.5-10.4 MG/D", "8.5-10.4 MG/DL", None),
    ("98-110 mmol/l.", "98-110 mmol/L", None),
    ("98-110 mol/L", "98-110 mmol/L", None),  # not nmol/L: the first letter read is kept
    ("3.6-5.1 g/d.", "3.6-5.1 g/dL", None),
    ("> OR = 60 mLfmin1.73ma", "> OR = 60 mL/min/1.73m2", None),
    ("2.2-4.2 g/dL (cale)", "2.2-4.2 g/dL (calc)", None),
    ("0.8-2.0 (cale)", "0.8-2.0 (calc)", None),
    ("< OR = 5.0 fcalc)", "< OR = 5.0 (calc)", None),
    ("6-25 (CALC)", "6-25 (CALC)", None),
    # Printed as it is: left alone.
    ("<150 MG/DL", "<150 MG/DL", None),
    ("<5.7 % of total Hgb", "<5.7 % of total Hgb", None),
    # Its "%" read as a digit: the unit's words are right, and another pass may have read the "%".
    ("4 of total Hgb", "4 of total Hgb", None),
    ("4.7 4 of total Hgb", "4.7 4 of total Hgb", None),
    ("4.0-10.5", "4.0-10.5", None),
    ("NEGATIVE", "NEGATIVE", None),
    # Too garbled to know: kept, and said.
    ("<150 ma/db", "<150 ma/db", "ma/db"),
    ("<150 nga", "<150 nga", "nga"),
    # Read with another first letter, it could be mg/dL or g/dL, so it isn't taken as either.
    ("<150 ng/dl.", "<150 ng/dl.", "ng/dl."),
])
def test_a_ranges_unit_snaps_to_a_known_unit(raw, ref, unknown):
    assert scan._mend_unit(raw) == (ref, unknown)


@pytest.mark.parametrize("words, value, flag, marked", [
    (["231", "H"], "231", "H", False),
    (["157"], "157", "out", False),
    (["\\", "62", "_/"], "62", "out", True),
    (["po", "33°", ")"], "33", "out", True),
])
def test_value_and_flag_from_the_out_of_range_column(words, value, flag, marked):
    checks: list[str] = []
    cells = {"out": [word(t, 300) for t in words]}
    assert scan._value_and_flag(cells, "out", checks) == (value, flag)
    assert bool(checks) == marked


def test_labcorp_flag_column():
    checks: list[str] = []
    assert scan._flag("High", checks) == "H" and not checks
    assert scan._flag("_/ High", checks) == "H" and checks
    assert scan._flag("", []) is None


def test_name_fixes():
    assert scan._fix_name("HEMOGLOBIN Aic") == "HEMOGLOBIN A1c"
    assert scan._fix_name("Alkaline Phosphatase, 8") == "Alkaline Phosphatase, S"


def test_collected_date_beside_or_below_the_label():
    beside = ocr.OcrPage(1, 612, 792, passes=[[
        word("COLLECTED:", 35, 90), word("11/04/2010", 103, 90), word("08:09", 176, 90)]])
    found, label, word_ = scan._collected(beside)
    assert (str(found), label["text"], word_["text"]) == ("2010-11-04", "COLLECTED:", "11/04/2010")
    below = ocr.OcrPage(1, 612, 792, passes=[[
        word("Date", 70, 98), word("Collected", 120, 98), word("10/23/12", 74, 110)]])
    found, label, word_ = scan._collected(below)
    assert (str(found), label["text"], word_["text"]) == ("2012-10-23", "Collected", "10/23/12")
    assert scan._collected(ocr.OcrPage(1, 612, 792, passes=[[word("Hello", 10)]])) is None
    assert scan._parse_date("13/45/2010") is None


def test_collected_date_is_not_taken_from_a_word_like_collected():
    # A HeartLab header prints its status, "COMPLETE", over the date the
    # report was finished, left of the "Collection Date" box. OCR reads a
    # letter of the label wrong at times ("ollection").
    for label in ("Collection", "ollection", "gllection", "Coilected"):
        page = ocr.OcrPage(1, 612, 792, passes=[[
            word("COMPLETE", 20, 90), word("2/1/2006", 22, 102),
            word(label, 200, 90), word("Date", 260, 90), word("3/14/2006", 205, 102)]])
        found, found_label, _ = scan._collected(page)
        assert (str(found), found_label["text"]) == ("2006-03-14", label)


def test_collected_date_is_the_one_most_passes_read():
    # A 2007 fax prints its zeros slashed: OCR reads "@6" for 06, or "08".
    def collected(*dates):
        return ocr.OcrPage(1, 612, 792, passes=[
            [word("COLLECTED:", 35, 90), word(d, 103, 90), word("06:05", 176, 90)] for d in dates])
    assert scan._parse_date("@6/27/2007") == scan._parse_date("06/27/2007")
    found, _, word_ = scan._collected(collected("@6/27/2007", "08/27/2007", "@6/27/2007"))
    assert (str(found), word_["text"]) == ("2007-06-27", "@6/27/2007")
    found, _, word_ = scan._collected(collected("08/27/2007", "06/27/2007", "06/27/2007"))
    assert str(found) == "2007-06-27"
    # With no two passes agreeing, the first pass that read a date.
    found, _, _ = scan._collected(collected("not-a-date", "08/27/2007", "06/27/2007"))
    assert str(found) == "2007-08-27"


def test_lines_follow_tesseracts_line_split():
    # A tall pen mark spanning two printed lines doesn't merge them.
    mark = {**word(")", 310, 100, line=(1, 1, 1)), "bottom": 125.0}
    words = [word("AST", 73, 100, line=(1, 1, 1)), mark,
             word("ALT", 73, 112, line=(1, 1, 2)), word("62", 286, 112, line=(1, 1, 2))]
    assert [[w["text"] for w in line] for line in ocr.lines(words)] == [["AST", ")"], ["ALT", "62"]]


def test_cell_text_and_same_text():
    words = [word("0.8", 270, 100), word("ng/mL", 380, 100), word("9", 270, 140)]
    assert ocr.cell_text(words, 240, 300, 95, 115) == "0.8"
    assert ocr.same_text("0.2 -1.2", "0.2-1.2")


def test_no_tesseract_gives_a_clear_error(monkeypatch):
    monkeypatch.setattr(ocr.shutil, "which", lambda name: None)
    with pytest.raises(ocr.OcrUnavailable):
        ocr.read_pdf(object())


@needs_tesseract
def test_tesseract_words_are_in_points():
    import pdfplumber

    with pdfplumber.open(fx.HERE / "scan_labcorp.pdf") as pdf:
        [page] = ocr.read_pdf(pdf)
    assert len(page.passes) == len(ocr.PASSES)
    assert all(0 <= w["x0"] < w["x1"] <= 612 for w in page.words)
    assert any(re.fullmatch(r"TESTCASE,?", w["text"]) for w in page.words)


# --- Older Quest faxes: what OCR read from real 2006-2010 printouts -----------


def test_a_mangled_value_with_its_flag_keeps_the_row():
    # 2010 fax: "222 H" under Out of Range, read as "aaa H" by every pass.
    page = quest_page([[("TRIGLYCERIDES", 58), ("aaa", 311), ("H", 362), ("<150", 397), ("mg/dL", 424)]])
    [r] = read_page(page).results
    assert (r.test, r.value, r.lab_flag) == ("TRIGLYCERIDES", "aaa", "H")
    assert r.check.startswith("the value isn't a number")


def test_not_applicable_is_kept_as_a_note():
    page = quest_page([[("BUN/CREATININE", 58), ("RATIO", 150), ("NOT", 243), ("APPLICABLE", 265),
                        ("6-22", 396), ("(calc)", 424)]])
    report = read_page(page)
    assert report.results == []
    assert [(n.test, n.text) for n in report.not_reported] == [("BUN/CREATININE RATIO", "NOT APPLICABLE")]


def test_a_panel_heading_with_a_lab_code_runs_onto_a_second_line():
    page = quest_page([
        [("COMPREHENSIVE", 46), ("METABOLIC", 130), ("EN", 553)],
        [("PANEL", 57), ("W/EGFR", 90)],
        [("GLUCOSE", 57), ("97", 243), ("65-99", 396), ("mg/dL", 430)],
        [("CBC", 46), ("(INCLUDES", 70), ("DIFF/PLT)", 125), ("EN", 553)],
        [("WHITE", 57), ("BLOOD", 90), ("CELL", 125), ("COUNT", 150), ("5.8", 243),
         ("3.8-10.8", 396), ("Thousand/uL", 445)],
    ])
    rows = read_page(page).results
    assert [(r.panel, r.test) for r in rows] == [
        ("COMPREHENSIVE METABOLIC PANEL W/EGFR", "GLUCOSE"),
        ("CBC (INCLUDES DIFF/PLT)", "WHITE BLOOD CELL COUNT"),
    ]


def test_a_heading_line_further_down_is_a_new_heading_not_more_of_the_last():
    page = quest_page([
        [("LIPID", 46), ("PANEL", 80)],
        [],
        [("THYROID", 46), ("PANEL", 95)],
        [("TSH", 57), ("0.48", 243), ("0.40-4.50", 396), ("mIU/L", 450)],
    ])
    [r] = read_page(page).results
    assert r.panel == "THYROID PANEL"


def test_a_heading_long_enough_to_reach_the_value_columns_is_still_a_heading():
    # A heading whose last word runs into the In Range column.
    page = quest_page([
        [("LIPID", 46), ("PANEL", 83), ("WITH", 119), ("REFLEX", 150), ("TO", 192), ("DIRECT", 211),
         ("LDL", 253)],
        [("TRIGLYCERIDES", 59), ("212", 311), ("H", 362), ("<150", 396), ("MG/DL", 439)],
        # A text result is a row, not a heading, though it has no digits either.
        [("HEPATITIS", 46), ("B", 103), ("SURFACE", 113), ("ANTIGEN", 160), ("NON-REACTIVE", 243),
         ("NON-REACTIVE", 396)],
    ])
    rows = read_page(page).results
    assert [(r.panel, r.test, r.value) for r in rows] == [
        ("LIPID PANEL WITH REFLEX TO DIRECT LDL", "TRIGLYCERIDES", "212"),
        ("HEPATITIS B SURFACE ANTIGEN", "HEPATITIS B SURFACE ANTIGEN", "NON-REACTIVE"),
    ]


@pytest.mark.parametrize("after_page", [
    [("End", 436), ("of", 460), ("Report", 475)],
    [("~", 435), ("End", 445), ("of", 467), ("Report", 483)],  # a 2007 re-fax's stray mark
])
def test_end_of_report_footer_ends_the_page(after_page):
    # The footer starts with the patient's name: read as a row, it would save the name as a test.
    page = quest_page([
        [("ALT", 57), ("46", 243), ("9-60", 396), ("U/L", 424)],
        [("TESTCASE,JANE", 52), ("-", 139), ("XX000000A", 148), ("Page", 397), ("2", 424), *after_page],
    ])
    assert [r.test for r in read_page(page).results] == ["ALT"]


def test_a_later_page_with_only_test_name_and_lab_keeps_the_table_below_its_header():
    # Later pages of a 2010 fax head the table "Test Name ... Lab" only.
    header = words_line([("Test", 47), ("Name", 74), ("Lab", 553)], 190, 0)
    above = words_line([("REPORTED:", 35), ("06/10/2010", 95), ("07:14", 175), ("PT", 210)], 145, 1)
    page = ocr.OcrPage(2, 612, 792, passes=[above + header])
    assert scan._continued_start(page) == max(w["bottom"] for w in header)
    assert scan._continued_start(ocr.OcrPage(2, 612, 792, passes=[above])) is None


def test_a_value_only_another_pass_read_as_a_number_is_taken_and_marked():
    # 2010 fax: GLUCOSE 97 read as "oF", "o7" and "97" by the three passes.
    page = quest_page(
        [[("GLUCOSE", 57), ("oF", 243), ("65-99", 396), ("mg/dL", 430)]],
        other_passes=[[[("GLUCOSE", 57), ("o7", 243), ("65-99", 396), ("mg/dL", 430)]],
                      [[("GLUCOSE", 57), ("97", 243), ("65-99", 396), ("mg/dL", 430)]]],
    )
    [r] = read_page(page).results
    assert (r.value, r.value_num) == ("97", 97.0)
    assert "the first OCR pass read the value as 'oF'" in r.check
    assert "another OCR pass read the value as 'o7'" in r.check


def test_a_value_no_pass_read_as_a_number_is_left_for_the_person():
    page = quest_page(
        [[("CARBON", 57), ("DIOXIDE", 95), ("a", 243), ("21-33", 396), ("mmol/L", 430)]],
        other_passes=[[[("CARBON", 57), ("DIOXIDE", 95), ("a7", 243), ("21-33", 396), ("mmol/L", 430)]]],
    )
    [r] = read_page(page).results
    assert r.value == "a" and r.check.startswith("the value isn't a number")


def test_a_test_name_another_pass_read_as_a_known_test_is_taken():
    # Dec 2006 scan: SODIUM read as "sobpIUM" by the first pass.
    page = quest_page(
        [[("sobpIUM", 57), ("140", 243), ("135-146", 396), ("mmol/L", 440)]],
        other_passes=[[[("SODIUM", 57), ("140", 243), ("135-146", 396), ("mmol/L", 440)]]],
    )
    [r] = read_page(page).results
    assert (r.test, r.loinc) == ("SODIUM", "2951-2")
    assert "the first OCR pass read the name as 'sobpIUM'" in r.check


def test_an_unknown_name_no_pass_reads_as_a_known_test_stays_as_read():
    page = quest_page(
        [[("HCY", 57), ("89.8", 243), ("80.0-100.0", 396), ("FL", 450)]],
        other_passes=[[[("HCV", 57), ("89.8", 243), ("80.0-100.0", 396), ("FL", 450)]]],
    )
    [r] = read_page(page).results
    assert (r.test, r.loinc) == ("HCY", None)


def test_a_range_sign_another_pass_read_is_taken():
    # Jul 2006 fax: "<200 MG/DL" read as "200 MG/DL" by the first pass.
    page = quest_page(
        [[("CHOLESTEROL,", 57), ("TOTAL", 131), ("204", 311), ("H", 362), ("200", 397), ("MG/DL", 424)]],
        other_passes=[[[("CHOLESTEROL,", 57), ("TOTAL", 131), ("204", 311), ("H", 362), ("<200", 397),
                        ("MG/DL", 424)]]],
    )
    [r] = read_page(page).results
    assert r.ref_range == "<200 MG/DL"
    assert "the first OCR pass read the range as '200 MG/DL'" in r.check
    assert "single number" not in r.check


def test_a_range_another_pass_read_one_symbol_differently_is_taken():
    # 2010 fax: A1c's range column holds only "% of total Hgb"; the first pass read "%" as "4".
    page = quest_page(
        [[("HEMOGLOBIN", 46), ("A1c", 108), ("5.6", 243), ("4", 396), ("of", 405), ("total", 420), ("Hgb", 450)]],
        other_passes=[[[("HEMOGLOBIN", 46), ("A1c", 108), ("5.6", 243), ("%", 396), ("of", 405),
                        ("total", 420), ("Hgb", 450)]]],
    )
    [r] = read_page(page).results
    assert r.ref_range == "% of total Hgb"
    assert "the first OCR pass read the range as '4 of total Hgb'" in r.check


def test_a_range_with_digits_lost_is_not_swapped_for_one_without():
    page = quest_page(
        [[("C-REACTIVE", 46), ("PROTEIN", 108), ("0.14", 243), ("0.80", 397), ("mg/dL", 429)]],
        other_passes=[[[("C-REACTIVE", 46), ("PROTEIN", 108), ("0.14", 243), ("mg/dL", 429)]]],
    )
    [r] = read_page(page).results
    assert r.ref_range == "0.80 mg/dL" and "single number" in r.check


def test_a_range_one_other_pass_read_with_other_digits_is_not_taken():
    # Jul 2006 fax: "<5.0 (CALC)" read as "6.0 (CALC)", and as "<0.0 (CALC)" by one other pass.
    page = quest_page(
        [[("CHOL/HDLC", 57), ("RATIO", 115), ("3.6", 243), ("6.0", 397), ("(CALC)", 424)]],
        other_passes=[[[("CHOL/HDLC", 57), ("RATIO", 115), ("3.6", 243), ("<0.0", 397), ("(CALC)", 424)]],
                      [[("CHOL/HDLC", 57), ("RATIO", 115), ("3.6", 243), ("5.0)", 397), ("(CALC)", 424)]]],
    )
    [r] = read_page(page).results
    assert r.ref_range == "6.0 (CALC)" and "single number" in r.check


def test_a_range_both_other_passes_read_alike_is_taken():
    # 2010 fax: "6.2-8.3 g/dL" read as "6.42-8.3" by the first pass only.
    other = [("PROTEIN,", 57), ("TOTAL", 105), ("7.3", 243), ("6.2-8.3", 396), ("g/dL", 441)]
    page = quest_page(
        [[("PROTEIN,", 57), ("TOTAL", 105), ("7.3", 243), ("6.42-8.3", 396), ("g/dL", 441)]],
        other_passes=[[other], [other]],
    )
    [r] = read_page(page).results
    assert r.ref_range == "6.2-8.3 g/dL"
    assert "the first OCR pass read the range as '6.42-8.3 g/dL'" in r.check


def test_a_range_another_pass_read_with_its_unit_garbled_is_no_news():
    # A fax: CHLORIDE's "mmol/L" read as "mmol/l." and "mol/L".
    page = quest_page(
        [[("CHLORIDE", 57), ("102", 243), ("98-110", 396), ("mmol/l.", 430)]],
        other_passes=[[[("CHLORIDE", 57), ("102", 243), ("98-110", 396), ("mol/L", 430)]],
                      [[("CHLORIDE", 57), ("102", 243), ("96-110", 396), ("mmol/l.", 430)]]],
    )
    [r] = read_page(page).results
    assert (r.ref_range, r.unit) == ("98-110 mmol/L", "mmol/L")
    # The note gives what the pass read, not the range with its unit mended.
    assert r.check == "another OCR pass read the range as '96-110 mmol/l.'"


def test_a_range_taken_from_other_passes_says_what_the_first_read():
    other = [("CHLORIDE", 57), ("102", 243), ("98-110", 396), ("mmol/L", 430)]
    page = quest_page(
        [[("CHLORIDE", 57), ("102", 243), ("98-11", 396), ("mmol/l.", 430)]],
        other_passes=[[other], [other]],
    )
    [r] = read_page(page).results
    assert r.ref_range == "98-110 mmol/L"
    assert "the first OCR pass read the range as '98-11 mmol/l.'" in r.check


PLATELETS = [("PLATELET", 57), ("COUNT", 105)]


@pytest.mark.parametrize("first, others, value", [
    # Jul 2006 fax: PLATELET COUNT 275 read as "475" under In Range, where 475 can't be.
    ("475", ["275", "475"], "275"),
    # Only a reading with as many characters is taken: one that lost a digit is no better.
    ("475", ["27", "475"], "475"),
    # No other pass read one that fits: left for the person.
    ("475", ["475", "475"], "475"),
])
def test_a_value_that_doesnt_fit_its_column_gives_way_to_one_that_does(first, others, value):
    def row(v):
        return [*PLATELETS, (v, 243), ("140-400", 396), ("THOUS/MCL", 440)]

    page = quest_page([row(first)], other_passes=[[row(v)] for v in others])
    [r] = read_page(page).results
    assert r.value == value
    if value != first:
        assert "the first OCR pass read the value as '475', which doesn't fit its In Range column" in r.check
        assert "printed under" not in r.check
    else:
        assert "printed under In Range, which doesn't match the range" in r.check


def test_a_value_both_other_passes_read_alike_is_taken():
    # A value of 1572 read as "1672". Each pass's words over the
    # value as Tesseract read them, (text, x0, x1): the first pass read one word over
    # the "H" after it, and another read a mark and the "H" as "4" and "1".
    read = [
        [("1672,", 311.5, 377.8)],
        [("1572", 311.5, 332.7), ("4", 334.1, 360.9), ("1", 361.6, 377.8)],
        [("1572", 311.5, 377.7)],
    ]

    def row(words):
        return [("TRIGLYCERIDES", 59), *[(t, x0) for t, x0, _ in words],
                ("<150", 396), ("MG/DL", 439)]

    page = quest_page([row(read[0])], other_passes=[[row(words)] for words in read[1:]])
    for words, value_words in zip(page.passes, read, strict=True):
        ends = {(t, x0): x1 for t, x0, x1 in value_words}
        for w in words:
            w["x1"] = ends.get((w["text"], w["x0"]), w["x1"])
    [r] = read_page(page).results
    assert r.value == "1572"
    assert "the first OCR pass read the value as '1672'; the other passes read '1572'" in r.check


def test_a_value_the_other_passes_read_is_not_taken_where_it_doesnt_fit_its_column():
    def row(v):
        return [("PROTEIN,", 57), ("TOTAL", 105), (v, 243), ("6.0-8.3", 396), ("G/DL", 441)]

    page = quest_page([row("7.5")], other_passes=[[row("9.5")], [row("9.5")]])
    [r] = read_page(page).results
    assert r.value == "7.5" and "another OCR pass read the value as '9.5'" in r.check


def test_a_range_the_value_doesnt_fit_gives_way_to_one_it_does():
    # Jul 2006 fax: ALKALINE PHOSPHATASE's "20-125" read as "420-125"; the value is under In Range.
    def row(ref):
        return [("ALKALINE", 57), ("PHOSPHATASE", 105), ("49", 243), (ref, 396), ("U/L", 430)]

    page = quest_page([row("420-125")], other_passes=[[row("20-125")], [row("420-125")]])
    [r] = read_page(page).results
    assert r.ref_range == "20-125 U/L"
    assert "the first OCR pass read the range as '420-125 U/L'" in r.check
    assert "printed under" not in r.check


def test_one_symbol_differently_does_not_swap_one_digit_for_another():
    page = quest_page(
        [[("CHOL/HDLC", 57), ("RATIO", 115), ("3.6", 243), ("6.0", 397), ("(CALC)", 424)]],
        other_passes=[[[("CHOL/HDLC", 57), ("RATIO", 115), ("3.6", 243), ("5.0", 397), ("(CALC)", 424)]]],
    )
    [r] = read_page(page).results
    assert r.ref_range == "6.0 (CALC)"


def test_a_line_read_with_the_dashes_over_it_is_cut_from_its_own_print():
    from PIL import Image, ImageDraw

    k = 2
    image = Image.new("L", (612 * k, 792 * k), 255)
    draw = ImageDraw.Draw(image)
    draw.rectangle([50 * k, 100 * k, 300 * k, 101 * k], fill=0)  # the dashes
    for x in range(50, 300, 12):  # the line's letters, 7 points tall
        draw.rectangle([x * k, 107 * k, (x + 8) * k, 114 * k], fill=0)
    normal = [word("ABC", 50, 300), word("123", 100, 300)]  # 9 points tall
    page = ocr.OcrPage(1, 612, 792, passes=[normal], image=image)
    tall = {**word("JOHNSON", 50, 100), "bottom": 115.0}
    top, bottom = scan._band(page, [tall])
    assert 102 < top < 107 and bottom > 114  # below the dashes, which end at 102
    # A line of one height is cut from its words' top, as OCR placed them.
    assert scan._band(page, normal[:1]) == (300 - scan.STRIP_ABOVE * 9, 300 + scan.STRIP_BELOW * 9)


def test_other_passes_are_read_on_the_row_not_on_a_tall_word():
    # A speck above ALBUMIN makes its word reach up into the row above; the other
    # passes are still read on ALBUMIN's row, not on PROTEIN's too.
    protein = [("PROTEIN,", 61), ("TOTAL", 110), ("7.6", 245), ("6.0-8.3", 396), ("g/dL", 440)]
    albumin = [("ALBUMIN", 59), ("4.7", 245), ("3.7-5.1", 396), ("g/dL", 440)]
    page = quest_page([protein, albumin], other_passes=[[protein, albumin], [protein, albumin]])
    tall = next(w for w in page.passes[0] if w["text"] == "ALBUMIN")
    tall["top"] -= 6
    rows = {r.test: r for r in read_page(page).results}
    assert (rows["ALBUMIN"].ref_range, rows["ALBUMIN"].check) == ("3.7-5.1 g/dL", None)

