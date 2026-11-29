"""Quest patient report rows beyond the basic layout (made-up fixture)."""

from datetime import date

import pytest

from labtracker.parser import parse_report
from labtracker.ranges import parse_range


@pytest.fixture
def report(patient_edge_cases):
    return parse_report(patient_edge_cases)


def find(report, test, panel=None):
    rows = [r for r in report.results if r.test == test and (panel is None or r.panel == panel)]
    assert len(rows) == 1, rows
    return rows[0]


def test_layout_and_date(report):
    assert report.layout == "quest-patient"
    assert report.collected == date(2025, 6, 2)
    assert report.skipped == []


def test_range_on_the_line_below(report):
    ldl = find(report, "LDL-CHOLESTEROL")
    assert (ldl.value, ldl.lab_flag, ldl.unit, ldl.ref_range) == ("138", "H", "mg/dL", "<100")
    assert ldl.out_of_range


def test_range_in_the_comment_below(report):
    apob = find(report, "APOLIPOPROTEIN B")
    assert (apob.value, apob.lab_flag, apob.unit, apob.ref_range) == ("121", "H", "mg/dL", "<90")


def test_risk_table_is_not_read_as_a_range(report):
    crp = find(report, "HS CRP")
    assert (crp.value, crp.unit, crp.ref_range) == ("0.7", "mg/L", None)


def test_not_applicable_is_a_note(report):
    assert [(n.test, n.text) for n in report.not_reported] == [
        ("BUN/CREATININE RATIO", "NOT APPLICABLE"),
        # A note on the whole panel, printed as a row.
        ("INTERPRETATION", "SEE NOTE"),
        # A test still running when the report was issued.
        ("ZINC", "IN PROGRESS"),
    ]
    assert "BUN/CREATININE RATIO" not in {r.test for r in report.results}


def test_a_test_in_progress_is_not_a_result(report):
    """A partial report prints IN PROGRESS where the value will be: nothing was measured yet."""
    assert "ZINC" not in {r.test for r in report.results}
    assert report.skipped == []


def test_wrapped_name_is_joined(report):
    b1 = find(report, "VITAMIN B1 (THIAMINE), SERUM/PLASMA, LC/MS/MS")
    assert (b1.value, b1.lab_flag, b1.ref_range) == ("6", "L", "8-30 nmol/L")


def test_index_row_is_named_after_its_test(report):
    index = find(report, "HEPATITIS C ANTIBODY INDEX")
    assert (index.value, index.ref_range) == ("0.02", "<1.00")
    assert "INDEX" not in {r.test for r in report.results}


def test_interpretation_table_under_a_row_gives_its_range(report):
    ttg = find(report, "TISSUE TRANSGLUTAMINASE AB, IGA")
    assert (ttg.value, ttg.value_cmp, ttg.unit, ttg.ref_range) == ("<1.0", "<", "U/mL", "<15.0")
    assert ttg.zones == [
        {"label": "Antibody not detected", "level": "in", "range": "<15.0"},
        {"label": "Antibody detected", "level": "out", "range": "> or = 15.0"},
    ]
    assert ttg.zone == "Antibody not detected" and not ttg.out_of_range
    assert find(report, "IMMUNOGLOBULIN A").ref_range == "47-310 mg/dL"


def test_censored_values(report):
    lpa = find(report, "LIPOPROTEIN (a)")
    assert (lpa.value, lpa.value_cmp, lpa.value_num) == ("<10", "<", 10.0)
    assert lpa.ref_range == "<75" and not lpa.out_of_range

    urine = find(report, "ALBUMIN, URINE")
    assert (urine.value_cmp, urine.value_num, urine.unit, urine.ref_range) == ("<", 0.2, "mg/dL", None)


def test_text_value_with_unit(report):
    copper = find(report, "COPPER - FREE, SERUM/PLASMA")
    assert (copper.value, copper.value_num, copper.unit) == ("None Detected", None, "mcg/L")


def test_panel_name_left_at_the_bottom_of_a_page(report):
    lpa = find(report, "LIPOPROTEIN (a)")
    assert lpa.panel == "LIPOPROTEIN (a)"
    assert lpa.page == report.pages - 1  # the name is on the page before


def test_table_goes_on_under_a_repeated_header(report):
    repeat = find(report, "LIPOPROTEIN (a) REPEAT")
    assert (repeat.panel, repeat.page) == ("LIPOPROTEIN (a)", report.pages)


def test_same_test_in_two_panels_keeps_both(report):
    cmp = find(report, "ALBUMIN", "COMPREHENSIVE METABOLIC PANEL")
    spe = find(report, "ALBUMIN", "PROTEIN ELECTROPHORESIS")
    assert (cmp.value, spe.value) == ("4.6", "5.0")


@pytest.mark.parametrize(("rng", "value", "cmp", "inside"), [
    ("<15.0", 1.0, "<", True),
    ("<15.0", 20.0, "<", False),  # "<20" may be 16
    ("<15.0", 15.0, "<=", False),
    ("> or = 15.0", 15.0, None, True),
    ("> or = 15.0", 20.0, ">", True),
    ("> or = 15.0", 10.0, ">", False),
    ("0.10-0.34", 0.2, "<", False),
])
def test_a_censored_value_is_in_a_zone_only_for_sure(rng, value, cmp, inside):
    assert parse_range(rng).surely_contains(value, cmp) is inside
