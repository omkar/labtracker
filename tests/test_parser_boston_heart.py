"""Boston Heart layout: results graded in tiers (made-up fixture)."""

from datetime import date

import pytest

from labtracker.parser import parse_report


@pytest.fixture
def report(boston_heart_report):
    return parse_report(boston_heart_report)


MARKERS = ["Lathosterol", "Desmosterol", "Beta-sitosterol", "Campesterol"]
UNIT = "µmol x 100/mmol of Total Cholesterol"


def by_test(report):
    return {r.test: r for r in report.results}


def test_layout_and_date(report):
    assert report.layout == "boston-heart"
    assert report.collected == date(2025, 1, 2)


def test_reads_both_tables_on_the_page(report):
    assert sorted(by_test(report)) == sorted([
        "Total Cholesterol", "HDL-C", "Lp(a)", "ApoB", "Alkaline Phosphatase",
        "Sodium", "CO2", "Omega-6 FA Index", "Homocysteine",
        *MARKERS, *[f"{m}, Absolute Value" for m in MARKERS],
        "Cholesterol Balance Score (Production/Absorption)",
    ])
    rows = by_test(report)
    assert rows["Total Cholesterol"].panel == "Lipids and Apolipoproteins"
    assert rows["Sodium"].panel == "Chemistry Tests"


def test_tiers_are_kept_as_zones(report):
    tc = by_test(report)["Total Cholesterol"]
    assert tc.zones == [
        {"label": "Optimal", "level": "in", "range": "<200"},
        {"label": "Borderline", "level": "borderline", "range": "200-240"},
        {"label": "Increased", "level": "out", "range": ">240"},
    ]
    assert tc.zone == "Borderline"
    assert tc.lab_flag is None  # borderline is not a lab flag
    assert (tc.unit, tc.ref_range) == ("mg/dL", "<200 mg/dL")


def test_increased_risk_below_the_optimum_is_low(report):
    hdl = by_test(report)["HDL-C"]
    assert (hdl.zone, hdl.lab_flag) == ("Increased", "L")


def test_low_normal_high(report):
    na = by_test(report)["Sodium"]
    assert (na.zone, na.ref_range, na.lab_flag) == ("Normal", "135-146 mmol/L", None)
    assert [z["level"] for z in na.zones] == ["out", "in", "out"]


def test_population_thirds_have_no_levels(report):
    omega = by_test(report)["Omega-6 FA Index"]
    assert omega.zone == "High"
    assert omega.lab_flag is None and omega.ref_range is None
    assert all(z["level"] is None for z in omega.zones)


def test_tiers_can_change_partway_down(report):
    hcy = by_test(report)["Homocysteine"]
    assert [z["label"] for z in hcy.zones] == ["Optimal", "Borderline", "Increased"]
    assert hcy.zone == "Optimal"


def test_names_wrapped_and_subscripted(report):
    rows = by_test(report)
    assert rows["Alkaline Phosphatase"].value == "61"
    assert rows["Omega-6 FA Index"].value == "44.1"
    assert rows["CO2"].value == "24"


def test_footnote_marks_are_not_values(report):
    assert by_test(report)["Total Cholesterol"].value == "232"


def test_censored_value(report):
    lpa = by_test(report)["Lp(a)"]
    assert (lpa.value_cmp, lpa.value_num, lpa.zone) == ("<", 10.0, "Optimal")


def test_cholesterol_balance_markers_are_read_with_their_bars(report):
    # Each marker has a bar in three parts, split at two printed numbers, with the
    # part its value is in filled: red, yellow or green.
    rows = by_test(report)
    lath = rows["Lathosterol"]
    assert lath.panel == "Cholesterol Balance Test"
    assert (lath.value, lath.unit) == ("176", UNIT)
    assert lath.zones == [
        {"label": "Optimal", "level": "in", "range": "<85"},
        {"label": "Borderline", "level": "borderline", "range": "85-125"},
        {"label": "High", "level": "out", "range": ">125"},
    ]
    assert (lath.zone, lath.lab_flag, lath.ref_range) == ("High", "H", f"<85 {UNIT}")
    assert [(rows[m].value, rows[m].zone, rows[m].lab_flag) for m in MARKERS[1:]] == [
        ("71", "Borderline", None), ("132", "Borderline", None), ("151", "Optimal", None),
    ]
    assert rows["Campesterol"].zones[1]["range"] == "170-230"


def test_a_markers_absolute_value_is_a_result_of_its_own(report):
    absolute = by_test(report)["Lathosterol, Absolute Value"]
    assert (absolute.value, absolute.unit, absolute.ref_range) == ("4.3", "mg/L", None)
    assert absolute.zones is None and absolute.lab_flag is None


def test_the_cholesterol_balance_score_has_no_range(report):
    score = by_test(report)["Cholesterol Balance Score (Production/Absorption)"]
    # The numbers under its scale mark the scale, from Over Absorber to Over Producer.
    assert (score.value, score.unit, score.ref_range, score.zones) == ("1.3", None, None, None)


def test_an_unknown_two_value_table_is_skipped_and_summary_not_read(report):
    assert [(t.heading, t.page) for t in report.skipped] == [("Chemistry Tests", 1)]
    assert len(report.results) == 18  # the summary page repeats values; not read again
