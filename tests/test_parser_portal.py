"""Quest results printed from a records portal (made-up fixture)."""

from datetime import date

import pytest

from labtracker.parser import parse_report


@pytest.fixture
def report(portal_printout):
    return parse_report(portal_printout)


def by_test(report):
    out = {}
    for r in report.results:
        assert r.test not in out, f"{r.test} read twice"
        out[r.test] = r
    return out


def test_layout_is_detected(report, sample_report):
    assert report.layout == "quest-portal"
    assert parse_report(sample_report).layout == "quest-patient"


def test_local_collection_date_wins_over_utc(report):
    # The printout says 03/18 01:30 UTC; the lab's own report says 03/17 18:30 PDT.
    assert report.collected == date(2025, 3, 17)


def test_reads_every_row_once(report):
    assert list(by_test(report)) == [
        "CHOLESTEROL, TOTAL", "LDL-CHOLESTEROL", "NON HDL CHOLESTEROL",
        "GLUCOSE", "EGFR", "ALT", "WBC", "BACTERIA", "INSULIN",
        "LIPOPROTEIN (a)", "ABO GROUP", "RH TYPE",
        "MAGNESIUM, RBC",  # only in the appended report
    ]


def test_wrapped_names_and_ranges(report):
    rows = by_test(report)
    assert rows["CHOLESTEROL, TOTAL"].panel == "LIPID PANEL, STANDARD"
    assert rows["NON HDL CHOLESTEROL"].ref_range == "<130 mg/dL (calc)"
    assert rows["LDL-CHOLESTEROL"].ref_range == "<100 mg/dL (calc)"
    assert rows["EGFR"].ref_range == "> OR = 60 mL/min/1.73m2"
    assert rows["EGFR"].unit == "mL/min/1.73m2"


def test_out_of_range_column_is_the_lab_flag(report):
    rows = by_test(report)
    assert (rows["ALT"].value, rows["ALT"].lab_flag) == ("58", "H")
    assert rows["GLUCOSE"].lab_flag is None
    # The previous result printed on the row is not read as this one.
    assert rows["GLUCOSE"].value == "90"


def test_panel_carries_over_a_page_break(report):
    assert by_test(report)["INSULIN"].panel == "INSULIN"
    assert by_test(report)["INSULIN"].page == 2


def test_range_in_the_comment(report):
    insulin = by_test(report)["INSULIN"]
    assert (insulin.unit, insulin.ref_range, insulin.lab_flag) == ("uIU/mL", "< or = 18.4", "H")


def test_unit_only_and_text_ranges(report):
    rows = by_test(report)
    assert (rows["LIPOPROTEIN (a)"].unit, rows["LIPOPROTEIN (a)"].ref_range) == ("nmol/L", None)
    assert rows["LIPOPROTEIN (a)"].value_cmp == "<"
    assert rows["BACTERIA"].ref_range == "NONE SEEN /HPF"
    assert rows["WBC"].unit == "/HPF"


def test_value_that_starts_left_of_its_column(report):
    assert by_test(report)["RH TYPE"].value == "RH(D) POSITIVE"


def test_notes_and_legends_are_not_rows(report):
    assert [(n.test, n.text) for n in report.not_reported] == [("BUN/CREATININE RATIO", "SEE NOTE:")]
    assert not any("Legend" in r.test or "Fasting" in r.test for r in report.results)
